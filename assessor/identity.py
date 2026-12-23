"""作品代號：完全隨機（secrets），與班級座號無關，批次間不重用。
對照表的加密寫入在 identity_write.py、解密讀取在 identity_read.py；MCP 程序不可 import 後者。"""
import secrets

from .common import data_root, locked, read_json, write_json

ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
MAP_NAME = "對照.bin"


def _random(prefix: str) -> str:
    return prefix + "".join(secrets.choice(ALPHABET) for _ in range(6))


def _issue(prefix: str) -> str:
    reg = data_root() / "codes.json"
    with locked(data_root() / ".codes.lock"):
        used = set(read_json(reg, []))
        code = _random(prefix)
        while code in used:
            code = _random(prefix)
        used.add(code)
        write_json(reg, sorted(used))
    return code


def new_work_code() -> str:
    return _issue("W-")


def new_batch_id() -> str:
    return _issue("B-")
