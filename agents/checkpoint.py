"""Postgres checkpointing: how a paused analysis survives for days.

LangGraph concept, checkpointer: after every step, LangGraph serialises the
whole graph state and saves it under the run's `thread_id`. With the
in-memory saver that dies with the process; with AsyncPostgresSaver it is a
row in Postgres, so the run paused at human_decision can be resumed by any
worker, after any number of restarts, by invoking the graph again with the
same thread_id. (Runtime context, i.e. clients and sessions, is never saved:
each resume builds a fresh one.)

Two choices worth knowing:
- Own schema (`langgraph`): the saver creates and migrates its own tables
  (`setup()`), so they live outside Alembic's schema and the two never
  conflict. Alembic's autogenerate only inspects the default schema.
- Strict deserialisation: by default LangGraph will import and construct
  *any* class named in a checkpoint. Someone able to write to the checkpoint
  table could abuse that, so we pass an explicit allowlist: our state models
  and enums, plus LangGraph's own safe defaults. A test round-trips a full
  state through Postgres to prove the list is complete.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg import AsyncConnection, sql
from psycopg.rows import DictRow, dict_row

from agents import state as st
from core.llm import Usage
from db.models import enums
from mcp_servers.tender_mcp import schemas as tender_schemas

STATE_TYPES: list[type] = [
    st.Requirement,
    st.CheckResult,
    st.Evidence,
    st.Risk,
    st.MissingDocument,
    st.Assessment,
    st.HumanInput,
    st.Decision,
    st.QACitation,
    st.QAItem,
    st.ChecklistItem,
    st.DraftDocument,
    st.RequirementCategory,
    st.CheckStatus,
    st.Severity,
    st.ChecklistStatus,
    Usage,
    tender_schemas.TenderDetail,
    tender_schemas.TenderDocumentInfo,
    enums.CompanyDocType,
    enums.MsmeCategory,
    enums.Recommendation,
    enums.HumanDecision,
    enums.TenderSource,
    enums.TenderStatus,
    enums.TenderDocKind,
    enums.ParseStatus,
]


def make_serializer() -> JsonPlusSerializer:
    # allowed_msgpack_modules=None means "LangGraph's safe built-ins only";
    # with_msgpack_allowlist adds our types to that list.
    return JsonPlusSerializer(allowed_msgpack_modules=None).with_msgpack_allowlist(STATE_TYPES)


_ready: set[tuple[str, str]] = set()


@asynccontextmanager
async def postgres_checkpointer(
    url: str, schema: str = "langgraph"
) -> AsyncIterator[AsyncPostgresSaver]:
    """A saver on its own connection, with the checkpoint tables in `schema`.

    `url` is a libpq URL (see core.config.checkpoint_db_url). One connection
    per use (a worker task, a CLI run): runs are minutes long and few, so a
    pool would only add moving parts.
    """
    # autocommit + dict_row are what AsyncPostgresSaver expects;
    # prepare_threshold=0 keeps it working behind pgbouncer-style poolers.
    conn: AsyncConnection[DictRow] = await AsyncConnection.connect(
        url,
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
        options=f"-c search_path={schema}",
    )
    try:
        saver = AsyncPostgresSaver(conn, serde=make_serializer())
        if (url, schema) not in _ready:
            await conn.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema))
            )
            await saver.setup()  # idempotent: applies only the saver's missing migrations
            _ready.add((url, schema))
        yield saver
    finally:
        await conn.close()
