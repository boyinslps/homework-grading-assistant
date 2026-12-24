"""用真的 MCP 用戶端走一句話流程：收件匣資料夾 → 找作業 → 讀進 → 擬標準 → 評分 → 狀態 → 頁面。"""
import asyncio
import json
import os
import shutil
import socket
import sys

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from assessor import api, store
from assessor.common import ROOT, data_root

NAMES = ["王測明", "林虛擬花", "陳示範安", "張假想樂", "李模擬星", "吳樣本晴", "黃虛構宇", "周測試恩", "許假名涵", "鄭範例翔"]
TOOLS = ["draft_rubric", "fetch_class_works", "fetch_list", "fetch_report_problem", "fetch_submit_url", "find_homework",
         "get_frames", "grading_status", "next_works", "open_teacher_page", "prepare_grading", "send_to_platform",
         "submit_judgements"]


def inbox(tmp_path, title, count=10):
    folder = tmp_path / "inbox" / title / "620"
    folder.mkdir(parents=True)
    for seat, name in enumerate(NAMES[:count], 30):
        (folder / ("%d%s.txt" % (seat, name))).write_text(
            "我是%s，我最喜歡書裡的小狗。\n牠很勇敢，所以我也想勇敢。" % name, "utf-8")
    return dict(os.environ, PYTHONPATH=str(ROOT), ASSESSOR_INBOX=str(tmp_path / "inbox"),
                ASSESSOR_CONFIG=str(tmp_path / "config.json"), ASSESSOR_NO_BROWSER="1")


def drive(env, script):
    """script(call) 走流程；回傳 [(工具, 回傳文字)]。"""
    log = []

    async def run():
        params = StdioServerParameters(command=sys.executable, args=["-X", "utf8", "-m", "assessor.mcp_server"],
                                       env=env, cwd=str(ROOT))
        async with Client(stdio_client(params)) as client:
            assert sorted(t.name for t in (await client.list_tools()).tools) == TOOLS

            async def call(name, **args):
                r = await client.call_tool(name, args)
                text = "\n".join(c.text for c in r.content if c.type == "text")
                log.append((name, text))
                assert not r.is_error, (name, text)
                images = [c for c in r.content if c.type == "image"]
                assert len(images) <= 6
                return json.loads(r.content[0].text)

            await script(call)

    asyncio.run(asyncio.wait_for(run(), 55))
    return log


def assert_clean(log):
    blob = "\n".join(t for _, t in log)
    for needle in (*NAMES, ".txt", str(data_root()), "inbox", "\\\\"):
        assert needle not in blob, needle


def judge(entry, rubric_items):
    segment = entry["作品內容"]["text"][-1]["segment"]
    items = [{"id": i["id"], "checks": [{"id": c["id"], "result": "yes", "evidence": [{"segment": segment}]}
                                        for c in i["checks"]]} for i in rubric_items if i["mode"] == "checklist"]
    return {"code": entry["code"], "items": items, "feedback": {"praise": "你寫出喜歡的角色。", "suggestion": "多舉一個例子。"}}


def test_one_sentence_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSESSOR_RUBRICS", str(shutil.copytree(ROOT / "rubrics", tmp_path / "shipped")))
    env = inbox(tmp_path, "閱讀心得")
    with socket.socket() as page:  # 假裝老師頁面已經開著，測試不另起程序
        page.bind(("127.0.0.1", 0))
        page.listen()
        env["ASSESSOR_WEB_PORT"] = str(page.getsockname()[1])
        seen = {}

        async def script(call):
            found = await call("find_homework", query="620 閱讀心得")
            key = found["assignments"][0]["key"]
            made = await call("prepare_grading", key=key, class_name=found["assignments"][0]["classes"][0])
            assert made["works"] == 10 and made["rubric"]["id"] == "general" and "next_works" in made["下一步"]
            assert "remaining" not in made and "done" not in made
            batch = seen["batch"] = made["batch"]
            drafted = await call("draft_rubric", title="閱讀心得", batch=batch,
                                 items=[{"name": "內容", "points": 10, "look": ["寫出喜歡的地方", "有說理由"]},
                                        {"name": "字數夠", "points": 5, "auto": {"metric": "chars", "min": 10}}])
            assert drafted["會看"] == ["內容", "字數夠"] and "不會自動套用" in drafted["範圍"]
            rules = None
            for _ in range(2):
                got = await call("next_works", batch=batch)
                rules = got.get("規準", {}).get("items") or rules
                assert len(got["works"]) == 5 and ("規準" in got) == (got["還沒評"] == 10)
                sent = await call("submit_judgements", batch=batch, judgements=[judge(w, rules) for w in got["works"]])
                assert sent["saved"] == 5 and not sent["problems"] and {x["分數"] for x in sent["scores"]} == {100}
            assert "全部評完" in sent["下一步"]
            status = await call("grading_status", batch=batch)
            assert (status["評好"], status["還沒評"], status["沒交"]) == (10, 0, 0)
            assert status["給老師的話"] == "評好 10 份。這次看：內容、字數夠。要改跟我說。"
            assert len(status["分數"]) == 10 and "sources" not in found
            await call("open_teacher_page", batch=batch)

            absent = await call("find_homework", query="502 閱讀心得")
            assert absent["沒有這個班"].startswith("沒有 502，有 620 的")

            changed = await call("draft_rubric", batch=batch, remove=["字數夠"],
                                 add=[{"name": "有沒有心得", "look": ["有寫心得"]}])
            assert changed["會看"] == ["內容", "有沒有心得"] and "補評" in changed["注意"]
            got = await call("next_works", batch=batch)
            only = got["works"][0]["只需判斷"]
            assert len(only) == 1 and [i["id"] for i in got["規準"]["items"] if i["mode"] != "feedback"] == only
            again = await call("next_works", batch=batch)
            assert "還沒交" in again["提醒"]
            sent = await call("submit_judgements", batch=batch, judgements=[judge(w, got["規準"]["items"])
                                                                            for w in got["works"]])
            assert not sent["problems"] and {x["分數"] for x in sent["scores"]} == {100}
            status = await call("grading_status", batch=batch)
            assert (status["評好"], status["還沒評"]) == (5, 5) and "內容幾乎一樣" not in status["給老師的話"]

        log = drive(env, script)
    assert [n for n, _ in log].index("open_teacher_page") == 8  # 一句話流程 9 次呼叫
    assert_clean(log)
    finals = [r["final"] for r in api.list_works_with_identity(seen["batch"])]
    assert finals.count(100) == 5 and finals.count(None) == 5  # 改標準後只補評了一批


def test_report_title_picks_rubric_and_rerun_updates(tmp_path, monkeypatch):
    rubrics = tmp_path / "shipped"
    shutil.copytree(ROOT / "rubrics", rubrics)
    monkeypatch.setenv("ASSESSOR_RUBRICS", str(rubrics))
    env = inbox(tmp_path, "查證報告", 2)
    seen = []

    async def script(call):
        found = await call("find_homework", query="查證報告")
        for _ in range(2):
            made = await call("prepare_grading", key=found["assignments"][0]["key"])
            seen.append((made["batch"], made["rubric"]["id"], made["works"]))
        got = await call("next_works", batch=made["batch"])
        assert got["規準"]["title"] == "五上 L05 查證報告（週五版）第 4 版" and len(got["works"]) == 2

    assert_clean(drive(env, script))
    assert seen[0] == seen[1] == (seen[0][0], "g5-l05-fri-v4", 2)
    assert len(store.batches()) == 1


def test_images_and_pages_go_through_next_works(tmp_path, monkeypatch):
    """圖片與多頁作品：next_works 給圖片（最多 6 張）、看法、中文數據；超過就分批。"""
    from PIL import Image, ImageDraw
    from docx import Document

    from assessor import mcp_server, redact

    monkeypatch.setattr(redact, "redact_images", lambda pairs, names, timeout=600: [
        shutil.copyfile(a, b) for a, b in pairs] and 0)  # 假裝 OCR 有跑
    folder = tmp_path / "inbox" / "海報"
    folder.mkdir(parents=True)
    for seat in range(1, 8):
        im = Image.new("RGB", (400, 300), "white")
        ImageDraw.Draw(im).rectangle((seat * 10, 10, 200, 200), fill="blue")
        im.save(folder / ("620%02d.png" % seat))
    doc = Document()
    doc.add_paragraph("保護海洋，從少用吸管開始。")
    doc.add_picture(str(folder / "62001.png"))
    doc.save(str(folder / "62008.docx"))
    monkeypatch.setenv("ASSESSOR_INBOX", str(tmp_path / "inbox"))
    monkeypatch.setenv("ASSESSOR_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.delenv("ASSESSOR_RUBRICS")
    monkeypatch.setenv("ASSESSOR_RUBRICS", str(shutil.copytree(ROOT / "rubrics", tmp_path / "shipped")))

    from assessor import finder
    key = finder.assignments("海報")[0]["key"]
    made = finder.prepare(key, None, "general")
    batch = made["batch"]
    first = mcp_server.next_works(batch, limit=10)
    head = json.loads(first[0])
    pictures = [x for x in first if not isinstance(x, str)]
    assert 1 <= len(pictures) <= 6 and head["還沒評"] == 8 and head["這次給"] < 8
    assert head["看法"] and all(w["圖片清單"] for w in head["works"])
    assert_clean([("next_works", first[0])])
    code, fid = head["works"][0]["code"], head["works"][0]["圖片清單"][0]["id"]
    assert len(mcp_server.get_frames(batch, code, [fid])) == 3
    rules = head["規準"]["items"]
    sent = json.loads(mcp_server.submit_judgements(batch, [
        {"code": code, "items": [{"id": i["id"], "checks": [
            {"id": c["id"], "result": "yes", "evidence": [{"frame": fid}]} for c in i["checks"]]}
            for i in rules if i["mode"] == "checklist"] + [
            {"id": i["id"], "level": 4, "evidence": [{"frame": fid}]} for i in rules if i["mode"] == "levels"]},
        {"code": "W-AAAAAA", "items": []}]))
    assert sent["saved"] == 1 and sent["problems"][0]["code"] == "W-AAAAAA" and sent["還沒評"] == 7


def test_twins_and_long_criteria(tmp_path):
    from assessor import mcp_server, rubric_store

    same = "海洋裡的塑膠垃圾越來越多，海龜會把塑膠袋當成水母吃下去。我決定以後自己帶水壺和購物袋，也會提醒家人。"
    texts = [same, same.replace("家人", "同學"), "鯨魚是很大的哺乳類動物，牠們用肺呼吸，每隔一段時間要浮上水面換氣，聲音可以傳很遠。",
             "", ""]
    template = "我的主題：\n我查到的事：\n我的想法："
    b = store.create_batch("示範")
    codes = [w["code"] for w in api.import_items(b, [
        {"class_name": "620", "seat": str(30 + n), "name": NAMES[n], "source": "file",
         "answers": [{"qid": "q1", "answer": template + "\n" + t}]} for n, t in enumerate(texts)])]
    assert [sorted(p) for p in mcp_server._twins(b)] == [sorted(codes[:2])]
    rid = rubric_store.draft("示範", "any", [{"name": n, "points": 5, "look": [n]} for n in "甲乙丙丁戊己"])["id"]
    rubric_store.assign(b, rid)
    ev = [{"segment": "q1"}]
    store.submit_judgement(b, codes[0], {"items": [
        {"id": i["id"], "checks": [{"id": c["id"], "result": "no", "evidence": ev} for c in i["checks"]]}
        for i in store.batch_rubric(b)["items"] if i["mode"] == "checklist"]})
    out = json.loads(mcp_server.grading_status(b))
    assert "這次看：甲、乙、丙 等 6 項。" in out["給老師的話"]
    assert "有兩份內容幾乎一樣，請你看一下（表格裡名字旁有標示）" in out["給老師的話"]
    assert not any(x in json.dumps(out, ensure_ascii=False) for x in NAMES)


def test_booklets_pick_slides_rubric_and_decide_counts_are_included(tmp_path, monkeypatch):
    from assessor import mcp_server

    monkeypatch.setenv("ASSESSOR_RUBRICS", str(shutil.copytree(ROOT / "rubrics", tmp_path / "shipped")))
    b = store.create_batch("示範手冊", kind="pages")
    codes = [w["code"] for w in api.import_items(b, [
        {"class_name": "620", "seat": str(30 + n), "name": NAMES[n], "source": "file",
         "answers": [{"qid": "q1", "answer": "要節約用水，刷牙時關水龍頭。"}]} for n in range(2)])]
    assert mcp_server._generic_rubrics(b)[0]["rubric_id"] == "general"  # 沒有分頁圖
    for code in codes:
        pkg = store.load_package(b, code)
        pkg["kind"] = "pages"
        pkg["metrics"].update(page_count=3, images=3)
        store.save_package(b, code, pkg)
    assert mcp_server._generic_rubrics(b)[0]["rubric_id"] == "general-slides"
    mcp_server._default_rubric(b)
    ev = [{"quote": "節約用水"}]
    items = [{"id": "topic", "checks": [{"id": "a", "result": "no", "evidence": ev}]},
             {"id": "clear", "level": 4, "evidence": [{"quote": "節約用水"}]}]
    items += [{"id": x, "level": 4, "evidence": ev} for x in ("content", "idea")]
    items += [{"id": "layout", "checks": [{"id": c, "result": "yes", "evidence": ev} for c in "ab"]}]
    store.submit_judgement(b, codes[0], {"items": items})
    state = store.work_state(b, codes[0])
    assert state["ask"] and state["total"] == 48
    line = json.loads(mcp_server.grading_status(b))["給老師的話"]
    assert line.startswith("評好 1 份，其中 1 份要你決定")
