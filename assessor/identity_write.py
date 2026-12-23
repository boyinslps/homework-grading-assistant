"""對照表加密寫入。"""
import json
from pathlib import Path

from .common import write_bytes
from .dpapi import crypt


def protect(data: bytes) -> bytes:
    return crypt(data, "CryptProtectData")


def write_map(path: Path, mapping: dict):
    write_bytes(path, protect(json.dumps(mapping, ensure_ascii=False).encode("utf-8")))
