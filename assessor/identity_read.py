"""對照表解密讀取。只有本機頁面與匯出（經 api.py）可以 import；MCP 程序禁止 import。"""
import json
from pathlib import Path

from .dpapi import crypt


def unprotect(data: bytes) -> bytes:
    return crypt(data, "CryptUnprotectData")


def read_map(path: Path) -> dict:
    """回傳 {"people": {代號: {class_name, seat, name, ...}}}；沒有檔案時是空表。"""
    if not path.is_file():
        return {"people": {}}
    return json.loads(unprotect(path.read_bytes()).decode("utf-8"))
