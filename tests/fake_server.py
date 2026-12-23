"""測試專用：以真正的 stdio MCP 啟動伺服器，但下載改讀本機假檔案（正式程式沒有這個開關）。"""
import io
import os
import sys

from assessor import fetch, mcp_server


class Resp:
    status = 200

    def __init__(self):
        with open(os.environ["FAKE_VIDEO"], "rb") as f:
            self.body = io.BytesIO(f.read())

    def getheader(self, name, default=None):
        return default

    def read(self, n=-1):
        return self.body.read(n)


fetch.resolve = lambda host: ["8.8.8.8"]
fetch.open_https = lambda host, ip, path: Resp()
mcp_server.main(sys.argv[1:])
