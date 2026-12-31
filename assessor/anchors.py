"""成績錨點：老師標出來的作品，代表「完成度像這樣就是這個分數」。可以有很多份；同分的每一份都是那個分數的標準。"""
from __future__ import annotations

import re

from . import rubric, store
from .common import AssessorError, now, read_json, work_dir, write_json

_CLASS = re.compile(r"\s*[（(][^（）()]*[）)]\s*$")


def set_anchor(batch: str, code: str, on: bool) -> None:
    """標成錨點或取消。不影響分數，也不取消已確認。"""
    if on and store.work_state(batch, code)["final"] is None:
        raise AssessorError("還沒有分數，先給分再設成錨點")
    with store.work_lock(batch, code) as d:
        t = store._teacher(d)
        t["anchor"] = {"at": now()} if on else None
        t["history"].append({"at": now(), "anchor": bool(on)})
        write_json(d / "teacher.json", t)


def _family(batch: str) -> list[str]:
    """同一份作業的各班（名稱去掉最後的班級後相同、用同一份標準）；自己排第一。"""
    me = store.get_batch(batch)
    name = _CLASS.sub("", me.get("title") or "")
    return [batch] + [b["id"] for b in store.batches() if b["id"] != batch and name
                      and _CLASS.sub("", b.get("title") or "") == name and b.get("rubric") == me.get("rubric")]


def find(batch: str) -> list[dict]:
    """[{batch, code, score}]，分數高的在前；同一份作業的其他班也算。"""
    out = []
    for b in _family(batch):
        for code in store.codes(b):
            if read_json(work_dir(b, code) / "teacher.json", {}).get("anchor"):
                score = store.work_state(b, code)["final"]
                if score is not None:
                    out.append({"batch": b, "code": code, "score": score})
    return sorted(out, key=lambda a: -a["score"])  # 穩定排序：同分時自己班的在前


def by_rubric(batch: str, code: str) -> int | None:
    """這份錨點照目前的標準逐項算會是幾分；沒有逐項判斷就是 None。"""
    st = store.work_state(batch, code)
    if not st["judged"] or st["pending"]:
        return None
    return rubric.final_score(store.applicable(store.batch_rubric(batch), store.load_package(batch, code))[0], st["total"])


def settle(batch: str, code: str, judgement: dict) -> dict | None:
    """把 similar_to／better_than／worse_than 換成分數範圍 {"lo","hi","like"}；都沒寫回傳 None。"""
    asked = {k: judgement.get(k) for k in ("similar_to", "better_than", "worse_than") if judgement.get(k)}
    if not asked:
        return None
    known = {a["code"]: a["score"] for a in find(batch) if (a["batch"], a["code"]) != (batch, code)}
    for value in asked.values():
        if value not in known:
            raise AssessorError("similar_to、better_than、worse_than 只能填錨點的代號：" + ("、".join(known) or "目前沒有錨點"))
    top = rubric.final_max(store.batch_rubric(batch))
    if "similar_to" in asked:
        score = known[asked["similar_to"]]
        return {"lo": score, "hi": score, "like": asked["similar_to"]}
    lo = min(known[asked["better_than"]] + 1, top) if "better_than" in asked else None
    hi = max(known[asked["worse_than"]] - 1, 0) if "worse_than" in asked else None
    if lo is not None and hi is not None and lo > hi:
        raise AssessorError("better_than 的錨點分數要低於 worse_than 的，中間也要有空間；差不多就用 similar_to")
    return {"lo": lo, "hi": hi, "like": None}
