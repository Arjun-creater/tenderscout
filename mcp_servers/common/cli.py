"""Shared entry point: `python -m mcp_servers.<name> [--transport ...] [--port ...]`.

stdio (default): the client (Claude Desktop, MCP Inspector) starts this
process and speaks JSON-RPC over stdin/stdout. Nothing listens on a port.

streamable-http: a long-running service at http://<host>:<port>/mcp, used by
the agents in docker-compose. DNS-rebinding protection stays on; the Host
headers we accept come from MCP_ALLOWED_HOSTS.
"""

import argparse
import logging
import os
import sys
from collections.abc import Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from core.tracing import setup_tracing
from mcp_servers.common.deps import ServerDeps, default_deps


def main(create_server: Callable[[ServerDeps], MCPServer], default_port: int) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=default_port)
    args = parser.parse_args()

    # stdout is the protocol channel in stdio mode: logs must go to stderr only.
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    server = create_server(default_deps())
    setup_tracing(server.name)

    if args.transport == "stdio":
        server.run("stdio")
        return

    allowed = os.environ.get("MCP_ALLOWED_HOSTS", "localhost:*,127.0.0.1:*").split(",")
    server.run(
        "streamable-http",
        host=args.host,
        port=args.port,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=[h.strip() for h in allowed]
        ),
    )
