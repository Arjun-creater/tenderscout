# TenderScout MCP servers

Two MCP servers sit between the AI agents and the data. Agents never touch
Postgres directly. Every tool call is typed, documented, limited on the
server side, and recorded in `audit_log`.

| Server | Tools | Writes? |
|---|---|---|
| `tender-mcp` | `search_tenders`, `get_tender`, `get_tender_chunks`, `get_corrigenda` | no (all `readOnlyHint`) |
| `company-mcp` | `get_profile`, `list_documents`, `get_past_projects`, `flag_missing_document` | only `flag_missing_document` (idempotent) |

Built on the official MCP Python SDK v2 (`mcp.server.mcpserver.MCPServer`).
In SDK 2.x, `FastMCP` was renamed `MCPServer`. It's the same decorator API,
plus structured output from Pydantic return types.

## Before you start

```bash
make up && make migrate   # Postgres, embedder, MinIO, MCP services
make seed                 # demo company + 3 tenders, prints their ids
```

`make seed` prints something like:

```
company                41613f53-c136-484f-afa5-cd17552885a7
DEMO-DESKTOPS-2026     bba3cde3-08e7-4e13-b6f1-828744ddce98
DEMO-WARRANTY-2026     b2e860a2-f49a-4fc1-9396-0b15416e8684
GEM/2026/B/7654399     15aade15-0033-43f1-bdd7-eabb4fe4be8c
```

## stdio vs Streamable HTTP, and which we use

**stdio:** the client (Claude Desktop, the Inspector) *starts the server as
a child process* and they exchange JSON-RPC messages over the process's
stdin/stdout.
- One server process per client session, and it exits with the client.
- Nothing listens on a port, so the only way in is to be able to run the
  process: security comes from the operating system.
- Logging must go to stderr, because stdout *is* the protocol channel. Our
  CLI sets that up.

**Streamable HTTP:** the server is a normal long-running web service at
`http://host:port/mcp`.
- Clients send each JSON-RPC message as an HTTP POST, and the server can
  reply with plain JSON or stream several messages back (SSE) on the same
  response. A session id header ties requests together.
- Many clients share one process, so you can run it in Docker, scale it and
  monitor it like any service.
- Because it's on the network, it needs protection. We keep MCP's
  DNS-rebinding check on: only allowed `Host` headers are accepted, and
  anything else gets HTTP 421. We also publish the ports on 127.0.0.1 only.
  Real auth (OAuth or tokens) is required before exposing it further.
- The older "HTTP+SSE" transport (two endpoints) is deprecated, and we don't
  use it.

**We use both, from one codebase** (`--transport stdio|streamable-http`):

| Client | Transport | Why |
|---|---|---|
| Claude Desktop, MCP Inspector (local) | **stdio** | Simplest. No port, no auth to configure; the client manages the process |
| LangGraph agents in the worker (Phase 4) | **Streamable HTTP** (`tender-mcp:8101`, `company-mcp:8102`) | One shared, always-on service per server; agents reconnect cheaply; scales separately from the worker |

## Claude Desktop (stdio)

1. Make sure the stack is up (`make up`). The servers connect to Postgres on
   `localhost:5433` and the embedder on `localhost:8080`, using your `.env`.
2. Open Claude Desktop → Settings → Developer → **Edit Config**. That opens
   `~/Library/Application Support/Claude/claude_desktop_config.json`.
3. Add these two entries inside `"mcpServers"`. Keep any servers already
   there, and use absolute paths, because Claude Desktop doesn't use your
   shell's PATH:

```json
{
  "mcpServers": {
    "tenderscout-tenders": {
      "command": "/Users/pc/.local/bin/uv",
      "args": ["run", "--directory", "/Users/pc/Desktop/TenderScout",
               "python", "-m", "mcp_servers.tender_mcp"]
    },
    "tenderscout-company": {
      "command": "/Users/pc/.local/bin/uv",
      "args": ["run", "--directory", "/Users/pc/Desktop/TenderScout",
               "python", "-m", "mcp_servers.company_mcp"]
    }
  }
}
```

`uv run --directory` switches into the repo, so `.env` is picked up. There
are no secrets in this file.

4. Quit Claude Desktop completely (⌘Q) and reopen it. The tools appear under
   the 🔨 / connectors icon. If something fails, check the logs in
   `~/Library/Logs/Claude/mcp-server-tenderscout-*.log`.

Prompts to try (replace the ids with the ones `make seed` printed):

- *"Find open tenders for IT hardware like desktops and laptops."*
- *"For tender bba3cde3-…, what is the turnover requirement? Check the
  corrigenda too and cite pages."* The corrigendum lowers it from ₹50 lakh to ₹40 lakh.
- *"Is company 41613f53-… eligible on turnover and certificates for that
  tender? Judge documents as of the bid deadline."* Its ISO 9001 certificate
  has expired.
- *"Flag the missing ISO certificate for that tender."* Run it twice: the
  second call returns `already_open`.

## MCP Inspector

The Inspector is the official debugging UI. It lists tools with their
schemas, lets you call them with a form, and shows raw JSON-RPC traffic.
It needs Node.js (not installed on this Mac yet):

```bash
brew install node
```

**stdio** (the Inspector starts the server, just like Claude Desktop):

```bash
npx @modelcontextprotocol/inspector \
  /Users/pc/.local/bin/uv run --directory /Users/pc/Desktop/TenderScout \
  python -m mcp_servers.tender_mcp
```

**Streamable HTTP** (connects to the Docker service):

```bash
npx @modelcontextprotocol/inspector
```

Then in the UI choose Transport **Streamable HTTP** with URL
`http://localhost:8101/mcp`, or `:8102` for company-mcp, and click Connect.

What to look at:
- **Tools tab:** each tool's input schema (note `top_k` maximum 20), its
  output schema and its annotations.
- Call `get_tender_chunks` with no query and no pages to see a *tool error*,
  as opposed to a protocol error.
- `audit_log` gets a row for every call:
  `docker compose exec postgres psql -U tenderscout -c "select tool, latency_ms, output_summary from audit_log order by id desc limit 5"`

## Design notes

- **Pydantic outputs mean typed results.** Every tool returns a Pydantic
  model, which the SDK publishes as `outputSchema` and validates. Money is
  `Decimal`, so it serialises as a string like `"5300000.00"`, never a lossy
  float.
- **Limits are in the schema, not the prompt.** `top_k ≤ 20` and
  `limit ≤ 50` appear in the input schema the LLM sees, and the SDK rejects
  violations. `get_tender_chunks` also refuses calls with neither a `query`
  nor `pages`, which enforces "never send the whole PDF".
- **Errors are written for the LLM.** A missing id becomes a tool error with
  a recovery hint ("Use search_tenders to find valid ids"), so the model can
  fix its own call.
- **Audit context travels in `_meta`.** Agents put `run_id`, `node` and
  `analysis_id` in the MCP request's `_meta`, so tool signatures stay clean
  and humans calling the same tools simply have no ids. A decorator writes
  the row. The SDK's middleware hook is marked provisional in 2.x, so it
  isn't used for a hard requirement. An audit failure is logged and never
  breaks the tool.
- **Hybrid search uses RRF.** Semantic similarity (over chunk embeddings) and
  full-text rank (over listing titles) are on different scales.
  Reciprocal Rank Fusion merges them by position, so an exact title match
  isn't buried under fuzzy semantic hits.
- **`flag_missing_document` is idempotent in the database.** A partial
  unique index on open flags (`NULLS NOT DISTINCT`) plus
  `INSERT … ON CONFLICT DO NOTHING` means two agents flagging at once still
  produce one row.
- **Tests go through the protocol.** They use the SDK's in-memory `Client`,
  so every test call passes through MCP framing and schema validation, with
  the test DB and a fake embedder.
