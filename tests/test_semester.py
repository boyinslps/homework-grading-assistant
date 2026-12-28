"""學期成績：全部虛構資料、假的 Firestore 回應，不連任何服務。"""
import json
import math
import shutil
import subprocess
import threading

import openpyxl
import pytest

from assessor import api, semester, sources, store, web
from assessor.common import AssessorError, write_json

from conftest import judgement, report_item
from test_web import Client

CLASSES = ["601", "602"]
PEOPLE = {"601": [("1", "甲測試"), ("2", "乙測試"), ("3", "=1+1"), ("4", "丁測試")], "602": [("1", "戊測試")]}
ANSWER = [{"qid": "q1", "prompt": "題目", "answer": "章魚有三顆心臟。"}]


def column(cid, weight=1, include=True, batches=None, worksheet=None, calc=False):
    return {"id": cid, "title": "作業" + cid, "weight": weight, "include": include, "batches": batches or {},
            "worksheet": worksheet, "calc": calc}


def config(columns, mode="skip", score=0, cap=100):
    semester.save_config({"groups": [{"id": "g6", "title": "六年級", "classes": CLASSES, "columns": columns}],
                          "missing": {"mode": mode, "score": score}, "cap": cap})


def snapshot(scores, roster=PEOPLE):
    write_json(semester.folder() / "快照.json", {
        "read_at": "2026-12-01T00:00:00", "scores": scores,
        "roster": {c: [{"seat": s, "name": n} for s, n in people] for c, people in roster.items()}})


def platform(**seats):
    return {k.lstrip("s"): {"score": v, "origin": "platform"} for k, v in seats.items()}


def row(view, seat):
    return next(r for r in view["rows"] if r["seat"] == seat)


def cell(view, seat, col="a"):
    return row(view, seat)["cells"][col]


@pytest.fixture(autouse=True)
def out(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSESSOR_EXPORT", str(tmp_path / "out"))


def make_batch(judged=(), confirmed=(), pending=(), blank=()):
    batch = api.create_batch("虛構批次", "t-report")
    api.import_roster(batch, [{"class_name": "601", "seat": s, "name": n} for s, n in PEOPLE["601"]])
    codes = {}
    for seat, name in PEOPLE["601"]:
        if seat not in (*judged, *confirmed, *pending, *blank):
            continue
        answers = [{"qid": "q1", "prompt": "題目", "answer": ""}] if seat in blank else ANSWER
        item = dict(report_item(answers, seat, name), class_name="601", source_id="虛構-" + seat)
        codes[seat] = api.import_items(batch, [item])[0]["code"]
        if seat in blank:
            continue
        verdict = judgement({"segment": "s01"})
        if seat in pending:
            verdict["items"][0]["checks"][0]["result"] = "unsure"
        store.submit_judgement(batch, codes[seat], verdict)
        if seat in confirmed:
            api.confirm_work(batch, codes[seat])
    return batch, codes


def test_no_config():
    view = semester.table(None)
    assert view["groups"] == [] and view["rows"] == [] and view["missing"] == {"mode": "skip", "score": 0}
    assert semester.load_config()["cap"] == 100


def test_broken_config_is_not_overwritten():
    semester.folder().mkdir(parents=True)
    (semester.folder() / "設定.json").write_text("{壞掉", "utf-8")
    with pytest.raises(AssessorError):
        semester.update_column("g6", "a", 3)
    assert (semester.folder() / "設定.json").read_text("utf-8") == "{壞掉"


def test_config_with_bom_is_readable():
    semester.folder().mkdir(parents=True)
    (semester.folder() / "設定.json").write_text(json.dumps({"groups": [{"id": "g", "classes": ["601"]}]}), "utf-8-sig")
    assert semester.table(None)["class_name"] == "601"


def test_source_order_and_states():
    batch, codes = make_batch(judged=("2",), confirmed=("1",), pending=("3",), blank=("4",))
    config([column("a", batches={"601": batch}, worksheet="w-a", calc=True)])
    snapshot({"w-a": {"601": {"1": {"score": 55, "origin": "platform"}, "2": {"score": 56, "origin": "calc"}}}})
    view = semester.table("601")
    works = {w["seat"]: w for w in api.list_works_with_identity(batch)}
    assert cell(view, "1")["origin"] == "confirmed" and cell(view, "1")["score"] == works["1"]["final"]
    assert cell(view, "2")["origin"] == "assistant" and cell(view, "2")["score"] == works["2"]["final"]  # 助手蓋過換算
    assert cell(view, "3")["state"] == "review" and cell(view, "3")["code"] == codes["3"]
    assert cell(view, "3")["score"] is None and row(view, "3")["missing"] == 0 and row(view, "3")["total"] is None
    assert cell(view, "4")["state"] == "missing" and cell(view, "4")["score"] is None  # 空白作品不給分

    snapshot({"w-a": {"601": platform(s1=55, s2=66, s3=77, s4=130)}})
    view = semester.table("601")
    assert cell(view, "1")["origin"] == "confirmed"
    assert cell(view, "2") == {"score": 66, "origin": "platform", "state": "ok"}
    assert cell(view, "3")["score"] == 77
    assert cell(view, "4")["score"] == 100  # cap

    semester.set_score("601", "1", "a", 12)
    assert cell(semester.table("601"), "1") == {"score": 12, "origin": "teacher", "state": "ok"}
    semester.set_score("601", "01", "a", None)
    assert cell(semester.table("601"), "1")["origin"] == "confirmed"
    for bad in (-1, 101, "x", float("nan"), True):
        with pytest.raises(AssessorError):
            semester.set_score("601", "1", "a", bad)
    with pytest.raises(AssessorError):
        semester.set_score("601", "1", "nope", 1)


def test_zero_raw_score_is_missing_not_80():
    batch = api.create_batch("虛構批次", "t-report")
    api.import_roster(batch, [{"class_name": "601", "seat": s, "name": n} for s, n in PEOPLE["601"]])
    path = semester.data_root().parent / "rubrics" / "report.json"
    rules = json.loads(path.read_text("utf-8"))
    rules["scale"] = {"min": 80, "max": 100}
    rules["items"][0]["rule"]["min"] = 1000  # 字數項目也拿不到分
    path.write_text(json.dumps(rules, ensure_ascii=False), "utf-8")
    nothing = judgement({"segment": "s01"})
    nothing["items"][0]["checks"][0]["result"] = "no"
    nothing["items"][1]["level"] = 0
    codes = {}
    for seat, name in PEOPLE["601"][:2]:
        item = dict(report_item(ANSWER, seat, name), class_name="601", source_id="虛構-" + seat)
        codes[seat] = api.import_items(batch, [item])[0]["code"]
        store.submit_judgement(batch, codes[seat], nothing)
    api.confirm_work(batch, codes["2"])
    works = {w["seat"]: w for w in api.list_works_with_identity(batch)}
    assert works["1"]["total"] == 0 and works["1"]["final"] == 80 and not works["1"]["pending"]
    config([column("a", batches={"601": batch}, worksheet="w-a", calc=True)])
    snapshot({"w-a": {"601": {"1": {"score": 90, "origin": "calc"}}}})
    view = semester.table("601")
    assert cell(view, "1") == {"score": None, "origin": "none", "state": "missing"}
    assert cell(view, "2") == {"score": 80, "origin": "confirmed", "state": "ok"}  # 老師確認的照舊
    semester.set_score("601", "1", "a", 85)
    assert cell(semester.table("601"), "1")["score"] == 85


def test_calc_used_only_without_other_sources():
    config([column("a", worksheet="w-a", calc=True), column("b", worksheet="w-b")])
    mark = {"score": 88, "origin": "calc"}
    snapshot({"w-a": {"601": {"1": mark}}, "w-b": {"601": {"1": mark}}})
    view = semester.table("601")
    assert cell(view, "1") == {"score": 88, "origin": "calc", "state": "ok"}
    assert cell(view, "1", "b")["origin"] == "none"  # 這欄沒開換算


def test_missing_modes_absent_column_and_zero_weight():
    cols = [column("a", 2, worksheet="w-a"), column("b", 1, worksheet="w-b"), column("z", 0, worksheet="w-z"),
            column("x", 5, False, worksheet="w-x")]
    config(cols)
    scores = {"w-a": {"601": platform(s1=90, s2=80), "602": platform(s1=70)}, "w-b": {"601": platform(s1=60)},
              "w-z": {"601": platform(s1=1)}, "w-x": {"601": platform(s1=1)}}
    snapshot(scores)
    view = semester.table("601")
    assert row(view, "1")["total"] == 80 and row(view, "2")["total"] == 80 and row(view, "2")["missing"] == 1
    assert row(view, "4")["total"] is None and row(view, "4")["missing"] == 2
    assert view["average"] == 80 and view["averages"]["a"] == 85

    config(cols, "score", 50)
    view = semester.table("601")
    assert row(view, "2")["total"] == 70 and row(view, "4")["total"] == 50 and view["average"] == 62.5
    # 602 整班沒有 b：不當成沒交
    other = semester.table("602")
    assert row(other, "1")["total"] == 70 and row(other, "1")["missing"] == 0
    assert [c["present"] for c in other["columns"]] == [True, False, False, False]

    for weight in ("a", "b"):
        semester.update_column("g6", weight, weight=0)
    assert row(semester.table("601"), "1")["total"] is None


def test_rounding_half_up():
    assert semester.round1(80.25) == 80.3 and semester.round1(80.35) == 80.4 and semester.round1(2 / 3) == 0.7


def test_settings_actions():
    config([column("a")])
    semester.update_column("g6", "a", weight=2.5, include=False)
    semester.set_missing("score", 60)
    cfg = semester.load_config()
    assert cfg["groups"][0]["columns"][0]["weight"] == 2.5 and cfg["groups"][0]["columns"][0]["include"] is False
    assert cfg["missing"] == {"mode": "score", "score": 60}
    for bad in (lambda: semester.update_column("g6", "a", weight=-1), lambda: semester.set_missing("?"),
                lambda: semester.set_missing("score", 200), lambda: semester.update_column("g4", "a", 1)):
        with pytest.raises(AssessorError):
            bad()


# ---------- 讀評分平台（假的回應） ----------

def fv(v):
    if v is None:
        return {"nullValue": None}
    if isinstance(v, bool):
        return {"booleanValue": v}
    if isinstance(v, int):
        return {"integerValue": str(v)}
    if isinstance(v, dict):
        return {"mapValue": {"fields": {k: fv(x) for k, x in v.items()}}}
    if isinstance(v, list):
        return {"arrayValue": {"values": [fv(x) for x in v]}}
    return {"stringValue": v}


def doc(path, data):
    return {"name": "p/documents/" + path, "fields": {k: fv(v) for k, v in data.items()}}


def sub(seat, total=None, cls=1, right=(True, True), when="2026-12-01T00:00:00Z", **extra):
    answers = {q: {"given": "A", "isCorrect": ok, "correct": "A"} for q, ok in zip(("q1", "q2"), right)}
    base = {"worksheetId": "w-a", "grade": 6, "className": cls, "studentId": int(seat), "totalScore": total,
            "scoreAnswers": answers, "experienceAnswers": {"e1": {"given": "", "isCorrect": False, "correct": "x"}},
            "qtypes": {"q1": "score", "q2": "score", "e1": "experience"}, "submittedAt": when}
    base.update(extra)
    return doc("submissions/w__%s-%s" % (cls, seat), base)


class Store:
    """假的 Firestore：只認得名單、worksheets 清單與 submissions 查詢。"""

    def __init__(self, subs, scoring=None, fail=None):
        self.subs, self.scoring, self.fail, self.calls = subs, scoring or {"deduction": 5}, fail, []

    def request(self, token, method, url, payload=None):
        self.calls.append((method, url))
        if self.fail and self.fail in url:
            raise AssessorError("Firebase 讀取失敗（狀態 500）")
        if url.endswith(":runQuery"):
            assert method == "POST"
            return [{"document": d} for d in self.subs]
        assert method == "GET"
        if "/students" in url:
            cls = url.split("courses/g6-c")[1].split("/")[0]
            return {"documents": [doc("x", {"seatNo": int(s), "name": n}) for s, n in PEOPLE["60" + cls]]}
        return {"documents": [doc("worksheets/w-a", {"scoring": self.scoring})]}


@pytest.fixture
def firestore(monkeypatch):
    monkeypatch.setattr(sources, "_token", lambda: "假權杖")

    def use(subs, **kw):
        fake = Store(subs, **kw)
        monkeypatch.setattr(sources, "_request", fake.request)
        return fake
    return use


def test_refresh_platform_and_calc(firestore):
    config([column("a", worksheet="w-a", calc=True)])
    blank = sub(4, scoreAnswers={}, experienceAnswers={})
    fake = firestore([sub(1, total=93), sub(2, right=(True, False)), sub(3, right=(False, False),
                      bonusQids=["b1"], bonusScore=2), blank, sub(1, cls=2, total=40)])
    semester.refresh_snapshot()
    found = json.loads((semester.folder() / "快照.json").read_text("utf-8"))
    assert found["scores"]["w-a"]["601"] == {"1": {"score": 93, "origin": "platform"},
                                             "2": {"score": 95, "origin": "calc"},
                                             "3": {"score": 92, "origin": "calc"}}
    assert found["scores"]["w-a"]["602"] == {"1": {"score": 40, "origin": "platform"}}
    assert [p["name"] for p in found["roster"]["602"]] == ["戊測試"]
    assert all(m == "GET" or u.endswith(":runQuery") for m, u in fake.calls)  # 只讀
    view = semester.table("601")
    assert view["read_at"] and cell(view, "2") == {"score": 95, "origin": "calc", "state": "ok"}


def test_refresh_failure_keeps_old_snapshot(firestore):
    config([column("a", worksheet="w-a", calc=True)])
    snapshot({"w-a": {"601": platform(s1=77)}})
    before = (semester.folder() / "快照.json").read_bytes()
    for where in ("students", "worksheets", ":runQuery"):
        firestore([], fail=where)
        with pytest.raises(AssessorError):
            semester.refresh_snapshot()
        assert (semester.folder() / "快照.json").read_bytes() == before


def test_calc_rules():
    def of(data, scoring=None, qtypes=None, bonus=(), questions=None):
        return semester.calc_score(data, scoring, qtypes or {}, set(bonus), questions)

    rec = lambda ok: {"given": "A", "isCorrect": ok, "correct": "A"}
    base = {"scoreAnswers": {"q1": rec(True), "q2": rec(False), "q3": rec(False)}}
    assert of(base) == 98  # 預設每題扣 1
    assert of(base, {"base": 90, "deduction": 10, "itemPoints": {"q3": 4}}) == 76
    assert of(base, {"deduction": 0}) == 100
    assert of({"scoreAnswers": {"q1": rec(True)}}, {"deduction": 7}, {"q9": "score"}) == 93  # 整題沒交
    assert of(base, bonus=["q2", "q3"]) == 100  # 加分題不扣
    assert of({"experienceAnswers": {"e": rec(False)}}) == 100
    assert of({**base, "openAnswers": {"o": "字"}}) is None
    assert of(base, qtypes={"o": "open"}) is None
    assert of(base, questions=[{"qid": "o"}]) is None
    assert of({}) is None


# ---------- 匯出 ----------

def excel_total(ws, r, last):
    """照公式的意思重算：SUMPRODUCT ÷ SUMIF（非空白）。"""
    pairs = [(ws.cell(2, c).value, ws.cell(r, c).value) for c in range(3, last + 1)]
    bottom = sum(w for w, v in pairs if v is not None)
    return math.floor(sum(w * v for w, v in pairs if v is not None) / bottom * 10 + 0.5 + 1e-9) / 10 if bottom else ""


def export_world(mode):
    config([column("a", 2, worksheet="w-a"), column("b", 1.5, worksheet="w-b"), column("x", 9, False, worksheet="w-a")],
           mode, 55)
    snapshot({"w-a": {"601": platform(s1=90, s2=81, s3=73), "602": platform(s1=70)},
              "w-b": {"601": platform(s1=67, s3=100)}})
    semester.set_score("601", "4", "a", 84)


@pytest.mark.parametrize("mode", ["skip", "score"])
def test_export_formula_matches_page(mode):
    export_world(mode)
    path = semester.export_semester(CLASSES)
    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == CLASSES and path.name.startswith("學期成績_六年級_")
    for name in CLASSES:
        ws, view = wb[name], semester.table(name)
        assert [c.value for c in ws[3]] == ["座號", "姓名", "作業a", "作業b", "缺交", "學期成績"]
        assert [ws["C2"].value, ws["D2"].value] == [2, 1.5] and ws["A2"].value == "權重"
        for i, r in enumerate(view["rows"]):
            n = 4 + i
            assert ws.cell(n, 6).value == '=IFERROR(ROUND(SUMPRODUCT($C$2:$D$2,C%d:D%d)/SUMIF(C%d:D%d,"<>",$C$2:$D$2),1),"")' % (n, n, n, n)
            assert excel_total(ws, n, 4) == (r["total"] if r["total"] is not None else "")
            assert ws.cell(n, 5).value == r["missing"]
        assert ws.cell(5 + len(view["rows"]), 1).value == "made by 資訊老師黃博胤"
    ws = wb["601"]
    name = ws["B6"]
    assert name.value == "=1+1" and name.data_type == "s" and name.quotePrefix
    assert ws["D5"].value == (55 if mode == "score" else None)


def test_export_one_class_name():
    export_world("skip")
    assert semester.export_semester(["602"]).name.startswith("學期成績_602_")
    with pytest.raises(AssessorError):
        semester.export_semester([])


def test_excel_really_computes_the_same(tmp_path):
    """有裝 Excel 才跑：讓 Excel 自己算公式。"""
    export_world("skip")
    path = semester.export_semester(["601"])
    script = tmp_path / "calc.ps1"
    script.write_text(
        "param($p)\n$ErrorActionPreference='Stop'\ntry { $x = New-Object -ComObject Excel.Application } catch { 'NOEXCEL'; exit }\n"
        "try { $x.DisplayAlerts=$false; $w=$x.Workbooks.Open($p, 0, $true); $s=$w.Worksheets.Item(1)\n"
        "foreach($r in 4..7){ [string]::Format([cultureinfo]::InvariantCulture,'{0}',$s.Cells.Item($r,6).Value2) }\n"
        "$w.Close($false) } finally { $x.Quit() }\n", "utf-8-sig")
    if not shutil.which("powershell"):
        pytest.skip("沒有 PowerShell")
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), str(path)],
                          capture_output=True, text=True, timeout=90)
    if "NOEXCEL" in done.stdout:
        pytest.skip("沒有 Excel")
    assert done.returncode == 0, done.stderr
    got = [float(x) if x.strip() else None for x in done.stdout.splitlines()]
    assert got == [r["total"] for r in semester.table("601")["rows"]]


# ---------- 網頁路由 ----------

def test_routes():
    config([column("a", worksheet="w-a")])
    snapshot({"w-a": {"601": platform(s1=90)}})
    server = web.Server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        client = Client(server)
        get = lambda: json.loads(client.get("/api/semester?class=601")[2])
        assert client.get("/api/semester", token=False)[0] == 403
        assert get()["class_name"] == "601"
        client.ok("/api/semester_column", {"group": "g6", "column": "a", "weight": 3, "include": True})
        client.ok("/api/semester_missing", {"mode": "score", "score": 10})
        client.ok("/api/semester_score", {"class_name": "601", "seat": "2", "column": "a", "score": 0})
        view = get()
        assert view["columns"][0]["weight"] == 3 and row(view, "2")["total"] == 0 and row(view, "3")["total"] == 10
        client.ok("/api/semester_score", {"class_name": "601", "seat": "2", "column": "a", "score": None})
        assert cell(get(), "2")["state"] == "missing"
        out = client.ok("/api/semester_export", {"classes": ["601"]})
        assert client.get("/download?id=" + out["files"][0]["id"])[2][:2] == b"PK"
        assert client.post("/api/semester_export", {"classes": "601"})[0] == 400
    finally:
        server.shutdown()
        server.server_close()


def person(name, work=True):
    return {"name": name, "has_work": work}


def test_account_without_seat_goes_back_to_roster_seat():
    roster = {"1": "甲測試", "2": "乙小明", "3": "丙小華", "4": "丁小華"}
    people = {"1": person("甲測試"), "無a": person("乙小名"), "無b": person("戊小華"), "無c": person("甲測試")}
    got = semester._settle(people, roster)
    assert got["2"]["name"] == "乙小名"            # 只差一字、座號空著
    assert "3" not in got and "4" not in got        # 有兩種可能就不猜
    assert got["1"] is people["1"] and "無c" in got  # 座號已經有作品就不蓋掉
    assert "無b" in got


def test_two_accounts_claiming_one_seat_are_not_guessed():
    got = semester._settle({"無a": person("乙小名"), "無b": person("乙小朋")}, {"2": "乙小明"})
    assert set(got) == {"無a", "無b"}


def test_unlisted_rows(monkeypatch):
    batch, _ = make_batch(judged=("1", "2"))
    config([column("a", batches={"601": batch})])
    snapshot({}, {"601": [("1", "甲測試")], "602": []})
    view = semester.table("601")
    assert [(r["seat"], r["unlisted"]) for r in view["rows"]] == [("1", False), ("2", True)]  # 沒東西的名單外帳號不列


def test_regrade_and_steps():
    batch, _ = make_batch(judged=("1",))
    a = dict(column("a", batches={"601": batch}, worksheet="w-a"), regrade=True, steps=[[80, 80], [94, 90], [104, 100]])
    config([a])
    snapshot({"w-a": {"601": platform(s1=99, s2=104, s3=94, s4=99)}})
    view = semester.table("601")
    assert cell(view, "1")["origin"] == "assistant"  # 統一用助手的分數
    assert [cell(view, s)["score"] for s in "234"] == [100, 90, 95]
    config([dict(a, regrade=False)])
    assert cell(semester.table("601"), "1") == {"score": 95, "origin": "platform", "state": "ok"}


def test_marked_work_keeps_score_and_dot():
    batch, codes = make_batch(judged=("1", "2"), confirmed=("4",))
    config([column("a", batches={"601": batch})])
    snapshot({})
    plain = cell(semester.table("601"), "1")["score"]
    write_json(semester.folder() / "標記.json", {batch: {codes["1"]: "疑似互抄", codes["4"]: "看過了"}})
    view = semester.table("601")
    assert cell(view, "1") == {"score": plain, "origin": "assistant", "state": "review", "batch": batch,
                               "code": codes["1"], "reason": "疑似互抄"}
    assert row(view, "1")["total"] == plain and cell(view, "2")["state"] == "ok" and cell(view, "4")["state"] == "ok"
    semester.set_score("601", "1", "a", 90)
    assert cell(semester.table("601"), "1")["state"] == "ok"
