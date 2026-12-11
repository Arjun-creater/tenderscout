"""`python -m mcp_servers.tender_mcp [--transport stdio|streamable-http] [--port 8101]`"""

from mcp_servers.common.cli import main
from mcp_servers.tender_mcp.server import create_server

if __name__ == "__main__":
    main(create_server, default_port=8101)
