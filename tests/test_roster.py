"""學生主名單與校準：全部虛構資料。"""
import openpyxl

from assessor import api, roster, store

from conftest import CLASS, NAME, OTHER


def test_reads_many_shapes(env, tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "五年2班"
    for row in (["座號", "姓名"], [1, "王測明"], [2, "林虛擬"]):
        sheet.append(row)
    other = book.create_sheet("六年級")
    for row in (["年級", "班級", "座號", "姓名"], ["六", 3, 5, "陳假名"]):
        other.append(row)
    book.save(tmp_path / "a.xlsx")
    assert roster.import_file(tmp_path / "a.xlsx") == {"classes": 2, "students": 3, "skipped": 0}
    assert roster.load() == {"502": {"1": "王測明", "2": "林虛擬"}, "603": {"5": "陳假名"}}

    (tmp_path / "b.csv").write_bytes("班級座號,姓名\r\n50407,張虛構\r\n".encode("cp950"))
    (tmp_path / "c.txt").write_text("505 3 李測試\n", "utf-8")
    roster.import_file(tmp_path / "b.csv")
    roster.import_file(tmp_path / "c.txt")
    assert roster.load()["504"] == {"7": "張虛構"} and roster.load()["505"] == {"3": "李測試"}
    assert "502" in roster.load()  # 沒出現在新檔的班級保留
    assert "王測明".encode("utf-8") not in roster._path().read_bytes()


def test_calibrate_merges_stray_account(env, tmp_path, report_batch):
    stray = api.import_items(report_batch, [{"class_name": CLASS, "seat": "無ab12", "name": "陳假名", "source": "file",
                                             "answers": [{"qid": "q", "prompt": "", "answer": "虛構答案"}]}])[0]["code"]
    (tmp_path / "r.csv").write_text(f"班級,座號,姓名\n{CLASS},40,{NAME}\n{CLASS},41,{OTHER}\n{CLASS},7,陳假名\n{CLASS},8,李測試\n",
                                    "utf-8-sig")
    roster.import_file(tmp_path / "r.csv")
    preview = api.calibrate()
    assert preview["merged"] == 1 and preview["added"] == 1
    assert {w["seat"] for w in api.list_works_with_identity(report_batch)} == {"40", "41", "無ab12"}  # 預覽不寫入
    api.calibrate(apply=True)
    works = {w["seat"]: w for w in api.list_works_with_identity(report_batch)}
    assert set(works) == {"7", "8", "40", "41"} and works["7"]["code"] == stray and works["7"]["has_work"]
    assert store.codes(report_batch) == [stray]
    assert api.calibrate()["merged"] == 0
