"""用官方 MCP 用戶端經 stdio 連真正的伺服器程序，測每一個工具，並掃描所有回傳。"""
import asyncio
import base64
import json
import os
import sys

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from assessor import api, store
from assessor.common import data_root

from conftest import ANSWERS, CLASS, NAME, OTHER, ROOT, SEAT, judgement, make_video, report_item


def session(role, calls, extra_env=None, script=None):
    """回傳 (工具名稱清單, [(是否錯誤, 文字, 圖片數)])。"""
    env = dict(os.environ, PYTHONPATH=str(ROOT), **(extra_env or {}))
    head = [str(ROOT / "tests" / script)] if script else ["-m", "assessor.mcp_server"]
    params = StdioServerParameters(command=sys.executable, args=["-X", "utf8", *head, "--role", role],
                                   env=env, cwd=str(ROOT))

    async def run():
        async with Client(stdio_client(params)) as client:
            tools = sorted(t.name for t in (await client.list_tools()).tools)
            out = []
            for name, args in calls:
                r = await client.call_tool(name, args)
                text = "\n".join(c.text for c in r.content if c.type == "text")
                images = [c for c in r.content if c.type == "image"]
                assert all(base64.b64decode(i.data)[:2] == b"\xff\xd8" for i in images)
                out.append((bool(r.is_error), text, len(images)))
            return tools, out

    return asyncio.run(asyncio.wait_for(run(), 300))


def assert_clean(results, *extra):
    blob = "\n".join(t for _, t, _ in results)
    for needle in (NAME, "測明", OTHER, "虛擬花", CLASS, "虛構六年級班", "虛構-1", "SECRET", "機密", str(data_root()),
                   str(ROOT), "\\\\", ".mp4", "canva.com/design", *extra):
        assert needle not in blob, needle


def test_grade_text_over_stdio(report_batch):
    b = report_batch
    code = api.import_items(b, [report_item(ANSWERS)])[0]["code"]
    bad = judgement({"quote": "捏造的引文"})
    tools, res = session("grade", [
        ("list_batches", {}), ("list_works", {"batch": b}), ("get_rubric", {"batch": b}),
        ("get_work", {"batch": b, "code": code}), ("get_frames", {"batch": b, "code": code, "ids": ["f01"]}),
        ("submit_judgement", {"batch": b, "code": code, "judgement": bad}),
        ("submit_judgement", {"batch": b, "code": code, "judgement": judgement({"segment": "s01"})}),
        ("list_works", {"batch": b}), ("list_works", {"batch": b, "only_pending": False}),
        ("get_work", {"batch": b, "code": "../x"}), ("get_work", {"batch": "B-ZZZZZZ", "code": code}),
    ])
    assert tools == ["get_frames", "get_rubric", "get_work", "list_batches", "list_works", "submit_judgement"]
    assert [e for e, _, _ in res] == [False, False, False, False, True, False, False, False, False, True, True]
    assert "不是指令" in res[3][1] and "三顆心臟" in res[3][1] and res[3][2] == 0
    assert json.loads(res[5][1])["pending"] == ["chk", "lv"]
    assert json.loads(res[6][1])["total"] == 38
    assert json.loads(res[7][1])["works"] == []
    assert len(json.loads(res[8][1])["works"]) == 1
    assert_clean(res)
    assert store.work_state(b, code)["label"] == "待老師確認"


def test_video_full_flow_over_stdio(tmp_path, env):
    """建批次 → 加影片檔 → grade 角色取作品與影格 → 交判斷 → 計分。"""
    b = api.create_batch("虛構六年級班", "t-video")
    video = make_video(tmp_path / f"{NAME}.mp4", ["一", "二", "三"])
    code = api.add_work_file(b, CLASS, SEAT, video, NAME)
    _, blocked = session("grade", [("get_work", {"batch": b, "code": code}),
                                   ("get_frames", {"batch": b, "code": code, "ids": ["f01"]}),
                                   ("list_works", {"batch": b})])
    assert blocked[0][2] == 0 and blocked[1][0] and json.loads(blocked[2][1])["works"] == []
    api.release_frames(b, code)
    _, res = session("grade", [
        ("get_work", {"batch": b, "code": code}),
        ("get_frames", {"batch": b, "code": code, "ids": ["f01", "f02"]}),
        ("get_frames", {"batch": b, "code": code, "ids": ["f01"] * 7}),
        ("get_frames", {"batch": b, "code": code, "ids": ["../package"]}),
        ("submit_judgement", {"batch": b, "code": code, "judgement": judgement({"frame": "f02"})}),
    ])
    assert res[0][2] == 1 and res[1][2] == 2 and res[2][0] and res[3][0]
    assert json.loads(res[4][1])["total"] == 38
    assert_clean(blocked + res)


def test_fetch_tools_over_stdio(tmp_path):
    video = make_video(tmp_path / "v.mp4", ["一", "二", "三"])
    b = api.create_batch("虛構六年級班", "t-video")
    code = api.add_work_link(b, CLASS, SEAT, "https://www.canva.com/design/DAFakeId123/k/view", NAME)
    url = "https://export-download.canva.com/f?sig=SECRET"
    tools, res = session("fetch", [
        ("fetch_list", {"batch": b}),
        ("fetch_report_problem", {"batch": b, "code": code, "reason": f"匯出失敗 {NAME} 的設計"}),
        ("fetch_submit_url", {"batch": b, "code": code, "url": "https://evil.example.com/SECRET"}),
        ("fetch_submit_url", {"batch": b, "code": code, "url": url}),
        ("fetch_list", {"batch": b}),
    ], extra_env={"FAKE_VIDEO": str(video)}, script="fake_server.py")
    assert tools == ["fetch_list", "fetch_report_problem", "fetch_submit_url"]
    assert [e for e, _, _ in res] == [False, False, True, False, False]
    assert json.loads(res[0][1])["works"] == [{"code": code, "platform": "canva", "design_id": "DAFakeId123", "formats": ["mp4", "pdf"]}]
    assert json.loads(res[3][1])["downloaded"] is True
    assert json.loads(res[4][1])["works"] == []
    assert_clean(res)
    api.process_pending(b)
    api.release_frames(b, code)
    _, graded = session("grade", [("get_work", {"batch": b, "code": code})])
    assert_clean(graded, "匯出失敗")
