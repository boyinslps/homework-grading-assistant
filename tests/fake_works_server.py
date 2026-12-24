"""測試專用：真的 MCP 伺服器，下載程式換成 tests/fake_works.py。"""
import sys
from pathlib import Path

from assessor import mcp_server

mcp_server.WORKS_SCRIPT = str(Path(__file__).with_name("fake_works.py"))
mcp_server.main(sys.argv[1:])
