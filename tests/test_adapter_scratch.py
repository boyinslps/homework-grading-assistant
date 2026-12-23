"""Scratch 轉接器。專案檔全部現場造，角色與內容都是虛構的。"""
import hashlib
import io
import json
import zipfile

import pytest
from PIL import Image as PILImage, ImageDraw

from assessor import adapters
from assessor.adapters import scratch


# ---------- 造 .sb3 ----------

class B:
    """積木：B("motion_movesteps", STEPS=10)、B("control_repeat", TIMES=4, SUBSTACK=[...])。
    大寫關鍵字是 inputs；fields={...}；menu=(輸入名, 選單 opcode, 欄位名, 值)。"""

    def __init__(self, op, fields=None, menu=None, mutation=None, **inputs):
        self.op, self.fields, self.menu, self.mutation, self.inputs = op, fields or {}, menu, mutation, inputs


class Builder:
    def __init__(self):
        self.blocks, self.n = {}, 0

    def new(self, block, parent=None, shadow=False, top=False):
        self.n += 1
        bid = "b%d" % self.n
        node = {"opcode": block.op, "next": None, "parent": parent, "inputs": {},
                "fields": {k: [v, None] for k, v in block.fields.items()}, "shadow": shadow, "topLevel": top}
        if top:
            node.update(x=0, y=self.n * 10)
        if block.mutation:
            node["mutation"] = block.mutation
        self.blocks[bid] = node
        for key, value in block.inputs.items():
            if isinstance(value, list):
                node["inputs"][key] = [2, self.chain(value, bid)]
            elif isinstance(value, B):
                node["inputs"][key] = [3, self.new(value, bid), [10, ""]]
            elif isinstance(value, tuple):
                node["inputs"][key] = [1, list(value)]
            elif isinstance(value, str):
                node["inputs"][key] = [1, [10, value]]
            else:
                node["inputs"][key] = [1, [4, str(value)]]
        if block.menu:
            key, op, field, value = block.menu
            node["inputs"][key] = [1, self.new(B(op, fields={field: value}), bid, shadow=True)]
        return bid

    def chain(self, seq, parent=None, top=False):
        ids = []
        for i, block in enumerate(seq):
            ids.append(self.new(block, ids[-1] if ids else parent, top=top and i == 0))
        for a, b in zip(ids, ids[1:]):
            self.blocks[a]["next"] = b
        return ids[0] if ids else None

    def build(self, scripts):
        for s in scripts:
            self.chain(s, top=True)
        return self.blocks


def svg(body, w=100, h=100):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">%s</svg>'
            % (w, h, w, h, body)).encode("utf-8")


def cat_svg(color):
    return svg('<circle cx="50" cy="55" r="38" fill="%s"/><path d="M18 30 L25 2 L45 22 Z" fill="%s"/>'
               '<path d="M82 30 L75 2 L55 22 Z" fill="%s"/><circle cx="36" cy="48" r="6" fill="#1e293b"/>'
               '<circle cx="64" cy="48" r="6" fill="#1e293b"/>' % (color, color, color))


def png(color, size=(200, 120)):
    im = PILImage.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle([10, 10, size[0] - 10, size[1] - 10], fill=color)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def make_sb3(path, targets, extra_assets=()):
    """targets=[{name, isStage, scripts, costumes:[(名, 副檔名, bytes, cx, cy)], ...}]"""
    assets, out = {}, []
    for order, t in enumerate(targets):
        costumes = []
        for name, ext, data, cx, cy in t.get("costumes", []):
            md5 = hashlib.md5(data).hexdigest()
            assets["%s.%s" % (md5, ext)] = data
            costumes.append({"name": name, "assetId": md5, "md5ext": "%s.%s" % (md5, ext), "dataFormat": ext,
                             "rotationCenterX": cx, "rotationCenterY": cy,
                             "bitmapResolution": 2 if ext == "png" else 1})
        d = {"isStage": bool(t.get("isStage")), "name": "Stage" if t.get("isStage") else t["name"],
             "variables": {"v%d" % i: [v, 0] for i, v in enumerate(t.get("variables", []))}, "lists": {},
             "broadcasts": {}, "comments": t.get("comments", {}), "currentCostume": 0, "costumes": costumes,
             "sounds": [], "layerOrder": order, "blocks": Builder().build(t.get("scripts", []))}
        if not t.get("isStage"):
            d.update(visible=t.get("visible", True), x=t.get("x", 0), y=t.get("y", 0), size=t.get("size", 100),
                     direction=t.get("direction", 90), rotationStyle="all around")
        out.append(d)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("project.json", json.dumps({"targets": out, "monitors": [], "extensions": [],
                                               "meta": {"semver": "3.0.0"}}, ensure_ascii=False))
        for name, data in list(assets.items()) + list(extra_assets):
            z.writestr(name, data)
    return path


SKY = svg('<rect width="480" height="360" fill="#bfe3ff"/><rect y="270" width="480" height="90" fill="#8fce72"/>'
          '<text x="20" y="40" font-family="Sans Serif" font-size="28" fill="#1e293b">海邊散步</text>', 480, 360)


def backdrop(name="藍天", data=SKY):
    return (name, "svg", data, 240, 180)


FLAG = B("event_whenflagclicked")


def var(name):
    return (12, name, "v0")


def animation(path):
    return make_sb3(path, [
        {"isStage": True, "costumes": [backdrop()]},
        {"name": "小貓", "x": -120, "y": -60, "costumes": [("走1", "svg", cat_svg("#f59e42"), 50, 50),
                                                         ("走2", "svg", cat_svg("#e0762a"), 50, 50)],
         "scripts": [[FLAG, B("motion_gotoxy", X=-120, Y=-60),
                      B("control_repeat", TIMES=10, SUBSTACK=[
                          B("motion_movesteps", STEPS=15), B("looks_nextcostume"), B("control_wait", DURATION=0.2)]),
                      B("looks_sayforsecs", MESSAGE="到海邊了！", SECS=2)],
                     [B("motion_turnright", DEGREES=15)]]},
        {"name": "球", "x": 130, "y": -90, "size": 60, "costumes": [("紅球", "png", png((220, 60, 60, 255), (160, 160)), 80, 80)]},
    ])


def ox_game(path):
    def question(text, answer):
        return [B("sensing_askandwait", QUESTION=text),
                B("control_if_else", CONDITION=B("operator_equals", OPERAND1=B("sensing_answer"), OPERAND2=answer),
                  SUBSTACK=[B("data_changevariableby", fields={"VARIABLE": "分數"}, VALUE=10),
                            B("looks_sayforsecs", MESSAGE="答對了", SECS=1)],
                  SUBSTACK2=[B("looks_sayforsecs", MESSAGE="再想想", SECS=1)])]
    return make_sb3(path, [
        {"isStage": True, "variables": ["分數"], "costumes": [backdrop()]},
        {"name": "出題老師", "x": 0, "y": -20, "costumes": [("站著", "svg", cat_svg("#7c6fd6"), 50, 50)],
         "scripts": [[FLAG, B("data_setvariableto", fields={"VARIABLE": "分數"}, VALUE="0"),
                      *question("章魚有三顆心臟，對嗎？(O/X)", "O"),
                      *question("鯨魚是魚類，對嗎？(O/X)", "X"),
                      B("looks_say", MESSAGE=B("operator_join", STRING1="你的分數是 ", STRING2=B("data_variable", fields={"VARIABLE": "分數"})))],
                     [B("event_whenkeypressed", fields={"KEY_OPTION": "space"}),
                      B("control_if", CONDITION=B("operator_gt", OPERAND1=var("分數"), OPERAND2="10"),
                        SUBSTACK=[B("sound_play", menu=("SOUND_MENU", "sound_sounds_menu", "SOUND_MENU", "歡呼"))])]]},
    ])


def scenes(path):
    night = svg('<rect width="480" height="360" fill="#2b2f63"/><circle cx="380" cy="80" r="40" fill="#ffe8a0"/>', 480, 360)
    return make_sb3(path, [
        {"isStage": True, "costumes": [backdrop(), backdrop("晚上", night)],
         "scripts": [[B("event_whenbroadcastreceived", fields={"BROADCAST_OPTION": "天黑了"}),
                      B("looks_switchbackdropto", menu=("BACKDROP", "looks_backdrops", "BACKDROP", "晚上"))]]},
        {"name": "旁白", "x": 80, "y": 40, "costumes": [("a", "svg", cat_svg("#3aa57a"), 50, 50)],
         "scripts": [[FLAG, B("looks_say", MESSAGE="太陽要下山了"), B("control_wait", DURATION=2),
                      B("event_broadcastandwait", BROADCAST_INPUT=(11, "天黑了", "m1")),
                      B("control_stop", fields={"STOP_OPTION": "other scripts in sprite"})],
                     [B("event_whenbackdropswitchesto", fields={"BACKDROP": "晚上"}),
                      B("motion_glideto", SECS=1, menu=("TO", "motion_glideto_menu", "TO", "_random_"))]]},
    ])


def clones(path):
    proto = {"tagName": "mutation", "proccode": "下雨 %s 次 %b", "argumentids": '["a1","a2"]',
             "argumentnames": '["次數","要閃電嗎"]', "warp": "false"}
    b = Builder()
    scripts = [
        [FLAG, B("looks_hide"),
         B("procedures_call", mutation=proto, a1=20, a2=B("sensing_mousedown"))],
        [B("control_start_as_clone"), B("looks_show"),
         B("motion_gotoxy", X=B("operator_random", FROM=-230, TO=230), Y=170),
         B("control_repeat_until", CONDITION=B("sensing_touchingobject", menu=(
             "TOUCHINGOBJECTMENU", "sensing_touchingobjectmenu", "TOUCHINGOBJECTMENU", "_edge_")),
           SUBSTACK=[B("motion_changeyby", DY=-10)]),
         B("control_delete_this_clone")],
        [B("event_whenthisspriteclicked"), B("control_forever"), ],
        [B("boost_motorOnFor", DURATION=1)],
    ]
    path = make_sb3(path, [
        {"isStage": True, "costumes": [backdrop()]},
        {"name": "雨滴", "x": 0, "y": 100, "size": 40, "direction": 180,
         "costumes": [("滴", "svg", svg('<path d="M50 5 C80 55 90 70 50 95 C10 70 20 55 50 5 Z" fill="#3b82f6"/>'), 50, 50)]},
    ])
    # 自訂積木定義要有 shadow 原型，另外組
    blocks = b.build(scripts)
    define = b.new(B("procedures_definition"), top=True)
    pid = b.new(B("procedures_prototype", mutation=proto), define, shadow=True)
    blocks[define]["inputs"]["custom_block"] = [1, pid]
    body = b.chain([B("control_repeat", TIMES=B("argument_reporter_string_number", fields={"VALUE": "次數"}), SUBSTACK=[
        B("control_create_clone_of", menu=("CLONE_OPTION", "control_create_clone_of_menu", "CLONE_OPTION", "_myself_"))])],
        define)
    blocks[define]["next"] = body
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    data = json.loads(files["project.json"])
    data["targets"][1]["blocks"] = blocks
    files["project.json"] = json.dumps(data, ensure_ascii=False).encode("utf-8")
    with zipfile.ZipFile(path, "w") as z:
        for name, content in files.items():
            z.writestr(name, content)
    return path


def broken(path):
    path.write_bytes(b"PK\x03\x04 this is not a project")
    return path


SAMPLES = {"animation": animation, "ox_game": ox_game, "scenes": scenes, "clones": clones, "broken": broken}


# ---------- 測試 ----------

def run(tmp_path, *paths):
    return scratch.read(list(paths), adapters.Context(tmp_path / "out", 30))


def text_of(content):
    return "\n".join(s.text for s in content.sections)


def test_animation(tmp_path):
    c = run(tmp_path, animation(tmp_path / "a.sb3"))
    t = text_of(c)
    assert "當綠旗被點擊\n定位到 x:(-120) y:(-60)\n重複 (10) 次\n    移動 (15) 點\n    造型換成下一個" in t
    assert "說出 「到海邊了！」 持續 (2) 秒" in t
    assert "【沒有接上事件，不會執行】\n右轉 ↻ (15) 度" in t
    assert c.metrics["sprites"] == 2 and c.metrics["scripts"] == 1 and c.metrics["unattached"] == 1
    assert c.metrics["uses_loop"] is True and c.metrics["uses_variable"] is False
    assert len(c.images) == 3 and all(i.path.is_file() for i in c.images)
    assert any("沒有實際執行" in p for p in c.problems)
    # 開始畫面：小貓在左下、球在右下
    im = PILImage.open(c.images[0].path).convert("RGB")
    assert im.size == (960, 720)
    assert im.getpixel(((240 - 120) * 2, (180 + 60) * 2 + 30))[0] > 200
    assert im.getpixel(((240 + 130) * 2, (180 + 90) * 2)) == (220, 60, 60)


def test_ox_game(tmp_path):
    c = run(tmp_path, ox_game(tmp_path / "ox.sb3"))
    t = text_of(c)
    assert "詢問 「章魚有三顆心臟，對嗎？(O/X)」 並等待\n如果 <(詢問的答案) = 「O」> 那麼\n    變數 [分數] 改變 (10)" in t
    assert "否則\n    說出 「再想想」 持續 (1) 秒\n結束" in t
    assert "說出 (字串組合 「你的分數是」 (分數))" in t
    assert "當 [空白] 鍵被按下\n如果 <(分數) > 「10」> 那麼\n    播放音效 [歡呼]" in t
    assert "全部角色共用的變數：分數" in t
    assert c.metrics["variables"] == 1 and c.metrics["conditions"] == 3 and c.metrics["events"] == 2


def test_broadcast_scenes(tmp_path):
    c = run(tmp_path, scenes(tmp_path / "s.sb3"))
    t = text_of(c)
    assert "廣播訊息 [天黑了] 並等待" in t and "當收到訊息 [天黑了]\n背景換成 [晚上]" in t
    assert "停止 [這個物件的其它程式]" in t and "滑行 (1) 秒到 [隨機] 位置" in t
    assert c.metrics["broadcasts"] == 1 and c.metrics["backdrops"] == 2 and c.metrics["uses_broadcast"]


def test_clones_and_custom_block(tmp_path):
    c = run(tmp_path, clones(tmp_path / "c.sb3"))
    t = text_of(c)
    assert "定義 下雨 (次數) 次 <要閃電嗎>\n重複 (參數 次數) 次\n    建立 [自己] 的分身\n結束" in t
    assert "執行自訂積木 下雨 (20) 次 <滑鼠鍵被按下？>" in t
    assert "重複直到 <碰到 [邊緣]？>" in t and "重複無限次\n    （裡面是空的）\n結束" in t
    assert "其他積木 boost_motorOnFor DURATION=(1)" in t
    assert c.metrics["clones"] == 3 and c.metrics["custom_blocks"] == 1
    assert any("boost_motorOnFor" in p for p in c.problems)


@pytest.mark.parametrize("name,content,word", [
    ("x.sb3", b"not a zip", "打不開"), ("x.sb2", b"PK\x03\x04", "Scratch 2"), ("x.sb3", b"ScratchV02....", "1.4")])
def test_unreadable(tmp_path, name, content, word):
    (tmp_path / name).write_bytes(content)
    c = run(tmp_path, tmp_path / name)
    assert not c.sections and not c.images and any(word in p for p in c.problems)
    assert str(tmp_path) not in "".join(c.problems)


def test_zip_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(scratch, "MAX_ENTRIES", 2)
    c = run(tmp_path, animation(tmp_path / "a.sb3"))
    assert not c.sections and "太大" in c.problems[0]


def test_svg_cannot_read_local_files(tmp_path):
    secret = tmp_path / "secret.png"
    secret.write_bytes(png((255, 0, 0, 255), (100, 100)))
    bad = svg('<image href="%s" width="100" height="100"/><rect width="10" height="10" fill="#000"/>' % secret.as_posix())
    im = scratch._svg(bad, 1)[0]
    assert im.getpixel((50, 50))[3] == 0


def test_scoring_evidence(tmp_path):
    """轉出的內容接內附通用標準，引文查得到。"""
    from pathlib import Path
    from assessor import rubric, scoring
    r = rubric.validate(json.loads((Path(__file__).parent.parent / "rubrics" / "通用_Scratch.json").read_text("utf-8")))
    c = run(tmp_path, ox_game(tmp_path / "ox.sb3"))
    package = {"metrics": c.metrics, "frames_state": "redacted",
               "text": [{"at": "s%02d" % i, "text": s.text} for i, s in enumerate(c.sections, 1)],
               "frames": [{"id": "f%02d" % i} for i, _ in enumerate(c.images, 1)]}
    j = {"items": []}
    for it in r["items"]:
        assert it["mode"] != "auto" or it["rule"]["metric"] in scratch.ADAPTER_METRICS
        if it["mode"] == "checklist":
            j["items"].append({"id": it["id"], "checks": [
                {"id": k["id"], "result": "yes", "evidence": [{"quote": "變數 [分數] 改變 (10)"}, {"frame": "f01"}]}
                for k in it["checks"]]})
        elif it["mode"] == "levels":
            j["items"].append({"id": it["id"], "level": 4, "evidence": [{"segment": "s02"}]})
    result = scoring.score(r, package, j)
    assert not result["pending"] and result["total"] == result["max"]
    assert rubric.final_score(r, result["total"]) == 100


def test_adapter_declared():
    a = scratch.ADAPTER
    assert a.id == "scratch" and ".sb3" in a.extensions and a.view == "gallery"
    assert set(a.metrics) == set(scratch.ADAPTER_METRICS)
    assert adapters.get("scratch") is a and not [b for b in adapters.broken() if b["module"] == "scratch"]


def test_svg_viewbox_offset(tmp_path):
    """viewBox 不從 0 開始的背景也要蓋滿舞台。"""
    data = (b'<svg xmlns="http://www.w3.org/2000/svg" width="500" height="380" viewBox="-10 -10 500 380">'
            b'<rect x="-10" y="-10" width="500" height="380" fill="#123456"/></svg>')
    c = run(tmp_path, make_sb3(tmp_path / "v.sb3", [{"isStage": True, "costumes": [("v", "svg", data, 240, 180)]}]))
    im = PILImage.open(c.images[0].path).convert("RGB")
    assert {im.getpixel(p) for p in ((2, 2), (957, 717), (2, 717), (957, 2))} == {(0x12, 0x34, 0x56)}


def test_rows_match_text(tmp_path):
    for name in ("animation", "ox_game", "clones"):
        for s in run(tmp_path / name, SAMPLES[name](tmp_path / (name + ".sb3"))).sections:
            if s.rows:
                assert [r["text"] for r in s.rows] == [x.strip() for x in s.text.split("\n")]
    c = run(tmp_path, animation(tmp_path / "a.sb3"))
    main, loose = c.sections[1], c.sections[2]
    assert [(r["group"], r["indent"]) for r in main.rows][:5] == [("", 0), ("events", 0), ("motion", 0), ("control", 0), ("motion", 1)]
    assert not main.inactive and loose.inactive


def test_rows_in_package(tmp_path, monkeypatch):
    from assessor import api, ingest, mcp_server, store
    from assessor.adapters import _build
    path = make_sb3(tmp_path / "n.sb3", [{"name": "貓", "scripts": [
        [FLAG, B("looks_say", MESSAGE="我是王虛構")]]}])
    batch = api.create_batch("虛構班", "t-report")
    pkg = _build.build(batch, "W-AAAAA2", [path], names=["王虛構"])
    got = _build.rows(pkg)["s02"]["rows"]
    assert got[2] == {"indent": 0, "group": "looks", "text": "說出 「我是〔姓名〕」"}
    assert len(got) == len(pkg["text"][1]["text"].split("\n")) and "王虛構" not in json.dumps(pkg, ensure_ascii=False)
    assert "indent" not in json.dumps(mcp_server._work_entry("W-AAAAA2", pkg), ensure_ascii=False)
    # 建立時沒有名單、之後才遮：版面的文字跟著 text 一起遮好
    _build.build(batch, "W-AAAAA3", [path], names=None)
    ingest.redact_frames(batch, "W-AAAAA3", ["王虛構"])
    later = _build.rows(store.load_package(batch, "W-AAAAA3"))
    assert "王虛構" not in json.dumps(later, ensure_ascii=False) and later["s02"]["rows"][2]["group"] == "looks"
    # 舊作品包沒有 rows
    pkg.pop("rows")
    assert _build.rows(pkg) == {}


def test_long_script_is_split(tmp_path):
    path = make_sb3(tmp_path / "long.sb3", [{"name": "長", "scripts": [
        [FLAG] + [B("looks_say", MESSAGE="第%d句很長很長很長很長很長很長很長很長很長很長" % i) for i in range(150)]]}])
    c = run(tmp_path, path)
    assert all(len(s.text) <= 2000 for s in c.sections) and "第149句" in text_of(c)
    assert all(len(s.rows) == len(s.text.split("\n")) for s in c.sections if s.rows)


def test_fetch_link(tmp_path):
    """假的下載：不連網路。"""
    source = animation(tmp_path / "a.sb3")
    with zipfile.ZipFile(source) as z:
        files = {n: z.read(n) for n in z.namelist()}

    class Fake(adapters.Context):
        def download(self, url, dest):
            if "api.scratch" in url:
                dest.write_bytes(b'{"project_token": "t"}')
            elif "projects.scratch" in url:
                dest.write_bytes(files["project.json"])
            else:
                dest.write_bytes(files[url.split("/asset/")[1].split("/")[0]])

    got = scratch.fetch("https://scratch.mit.edu/projects/123/", Fake(tmp_path / "dl"))
    again = scratch.fetch("https://scratch.mit.edu/projects/123/", Fake(tmp_path / "dl2"))
    assert got[0].read_bytes() == again[0].read_bytes()
    assert run(tmp_path, got[0]).metrics["sprites"] == 2
    assert adapters.match_link("https://scratch.mit.edu/projects/123")[2] == "123"


def test_not_shared(tmp_path):
    from assessor.common import AssessorError

    class Fake(adapters.Context):
        def download(self, url, dest):
            raise AssessorError("下載失敗（HTTP 404），網址可能過期")

    with pytest.raises(AssessorError, match="還沒分享"):
        scratch.fetch("https://scratch.mit.edu/projects/9", Fake(tmp_path / "dl"))


def test_check_command(tmp_path, capsys):
    from assessor.adapters import check
    assert check.main([str(ox_game(tmp_path / "ox.sb3"))]) == 0
