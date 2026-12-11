"""`python -m mcp_servers.company_mcp [--transport stdio|streamable-http] [--port 8102]`"""

from mcp_servers.common.cli import main
from mcp_servers.company_mcp.server import create_server

if __name__ == "__main__":
    main(create_server, default_port=8102)
