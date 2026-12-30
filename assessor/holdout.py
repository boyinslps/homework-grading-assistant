"""暫時移出座號：從學生名單和各作業的缺交列拿掉，資料加密另存，隨時放得回來。

    python -m assessor.holdout hold 501:26,27 502:24
    python -m assessor.holdout restore            # 全部放回；也可接 501:26

只移「任何一份作業都沒有作品、成績冊也沒有分數」的座號。只輸出班級座號。MCP 程序不可 import。

made by 資訊老師黃博胤
"""
import sys

from . import api, gradebook, roster, store
from .common import data_root
from .identity_read import read_map
from .identity_write import write_map


def _path():
    return data_root() / "暫時移出.bin"


def _read() -> dict:
    data = read_map(_path())
    data.setdefault("seats", {})
    return data


def held() -> set[tuple[str, int]]:
    return {(c, int(s)) for c, seats in _read()["seats"].items() for s in seats}


def _parse(args) -> list[tuple[str, str]]:
    return [(cls, str(int(s))) for cls, _, seats in (a.partition(":") for a in args) for s in seats.split(",") if s]


def _busy(cls: str, seat: str) -> bool:
    """有任何作品或手打分數就不移。"""
    for info in store.batches():
        have = set(store.codes(info["id"]))
        for code, p in api._mapping(info["id"])["people"].items():
            if code in have and p["class_name"] == cls and p["seat"] == seat:
                return True
    mine = gradebook._load()["classes"].get(cls) or {}
    return any(seat in box for box in (mine.get("scores") or {}).values()) or seat in (mine.get("single") or {})


def hold(args) -> None:
    data = _read()
    for cls, seat in _parse(args):
        if _busy(cls, seat):
            print(cls, seat, "有作品或分數，沒有移")
            continue
        entry = data["seats"].setdefault(cls, {}).setdefault(seat, {"name": None, "batches": {}})
        entry["name"] = (roster.load().get(cls) or {}).get(seat) or entry["name"]
        for info in store.batches():
            batch = info["id"]
            with store.batch_lock(batch):
                mapping = api._mapping(batch)
                for code, p in list(mapping["people"].items()):
                    if p["class_name"] == cls and p["seat"] == seat:
                        entry["batches"].setdefault(batch, {})[code] = p
        write_map(_path(), data)  # 先存好備份，才動原本的資料
        for batch, people in entry["batches"].items():
            with store.batch_lock(batch):
                mapping = api._mapping(batch)
                old = set(api._names(mapping))
                for code in people:
                    mapping["people"].pop(code, None)
                api._save_mapping(batch, mapping, old)
        if (roster.load().get(cls) or {}).get(seat):
            roster.edit(cls, seat, "", old_seat=seat)
        print(cls, seat, "已移出")


def restore(args=()) -> None:
    data = _read()
    for cls, seat in _parse(args) or [(c, s) for c, seats in data["seats"].items() for s in seats]:
        entry = (data["seats"].get(cls) or {}).pop(seat, None)
        if not entry:
            continue
        if entry["name"]:
            roster.edit(cls, seat, entry["name"])
        for batch, people in entry["batches"].items():
            with store.batch_lock(batch):
                mapping = api._mapping(batch)
                old = set(api._names(mapping))
                if not any(p["class_name"] == cls and p["seat"] == seat for p in mapping["people"].values()):
                    mapping["people"].update(people)
                    api._save_mapping(batch, mapping, old)
        write_map(_path(), data)
        print(cls, seat, "已放回")


if __name__ == "__main__":
    action, rest = (sys.argv[1:2] or [""])[0], sys.argv[2:]
    if action == "hold" and rest:
        hold(rest)
    elif action == "restore":
        restore(rest)
    else:
        print(__doc__)
