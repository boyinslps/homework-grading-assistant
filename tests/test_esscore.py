"""用虛構資料的假表格測 esscore 讀取與填入（需要 Windows 桌面）。made by 資訊老師黃博胤"""
import subprocess
import sys
import time

import pytest

from assessor import esscore
from assessor.common import AssessorError

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="只在 Windows")

FAKE = r"""
Add-Type -AssemblyName System.Windows.Forms
$f = New-Object Windows.Forms.Form; $f.Width = 700; $f.Height = 400
$g = New-Object Windows.Forms.DataGridView; $g.Dock = 'Fill'; $g.AllowUserToAddRows = $false
$single = $env:FAKE_SINGLE -eq '1'
$names = if ($single) { @('座號','姓名','單一成績','學期成績') } else { @('座號','姓名','階段','平常','定期','學期成績') }
foreach ($h in $names) { [void]$g.Columns.Add($h, $h) }
if (-not $single) { $g.Columns['平常'].ValueType = [double] }
foreach ($i in 1..4) { [void]$g.Rows.Add("$i", "假名$i") }
if (-not $single) { $g.Rows[1].Cells['平常'].Value = [double]55 }
$g.Columns['學期成績'].ReadOnly = $true
$g.add_CellValueChanged({ param($s, $e) Add-Content -LiteralPath $env:FAKE_LOG -Value $e.RowIndex })
$f.Controls.Add($g)
$q = New-Object Windows.Forms.CheckBox; $q.Text = '記錄平常成績'; $q.Dock = 'Bottom'; $q.Checked = ($env:FAKE_QUIZ -eq '1'); $f.Controls.Add($q)
if ($env:FAKE_AUTO -ne 'none') {
    $a = New-Object Windows.Forms.CheckBox; $a.Text = '3分鐘自動存檔'; $a.Dock = 'Bottom'; $a.Checked = $true
    if ($env:FAKE_AUTO -eq 'stuck') { $a.add_CheckedChanged({ param($s, $e) $s.Checked = $true }) }
    $f.Controls.Add($a)
}
foreach ($items in @(@('請選擇階段別','第一次','第二次'), @('請選擇班級科目','901:電腦','902:電腦'))) {
    $c = New-Object Windows.Forms.ComboBox; $c.Dock = 'Top'; $c.DropDownStyle = 'DropDownList'
    [void]$c.Items.AddRange([object[]]$items); $c.SelectedIndex = 0
    $c.add_SelectedIndexChanged({ param($s, $e)
        Add-Content -LiteralPath "$env:FAKE_LOG.sel" -Value $s.SelectedItem
        if ($s.SelectedItem -eq '902:電腦') { $g.Rows.Clear(); [void]$g.Rows.Add('7', '假名7', '1') }
    })
    $f.Controls.Add($c)
}
$t = New-Object Windows.Forms.Timer; $t.Interval = 120000; $t.add_Tick({ $f.Close() }); $t.Start()
[void]$f.ShowDialog()
"""


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script, log = tmp_path / "fake.ps1", tmp_path / "changed.txt"
    script.write_text(FAKE, "utf-8-sig")
    monkeypatch.setenv("FAKE_LOG", str(log))
    proc = subprocess.Popen(["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", str(script)])
    try:
        for _ in range(20):
            time.sleep(1)
            try:
                if esscore.read(pid=proc.pid)["rows"]:
                    break
            except AssessorError:
                pass
        yield proc.pid, log
    finally:
        proc.kill()


@pytest.fixture
def single(monkeypatch):
    monkeypatch.setenv("FAKE_SINGLE", "1")


def test_single_score(single, fake):
    pid, _ = fake
    data = esscore.read(pid=pid)
    assert "單一成績" in data["columns"] and "平常" not in data["columns"]
    assert esscore.fill({"1": 88}, "單一成績", data["context"], pid=pid)["filled"] == ["1"]
    assert esscore.read(pid=pid)["rows"][0]["單一成績"] == "88"
    with pytest.raises(AssessorError, match="沒有「平常」欄"):
        esscore.fill({"1": 80}, "平常", data["context"], pid=pid)


@pytest.fixture
def quiz(monkeypatch):
    monkeypatch.setenv("FAKE_QUIZ", "1")


def test_quiz_mode_blocks_usual(quiz, fake):
    pid, log = fake
    data = esscore.read(pid=pid)
    assert data["quizMode"] is True
    with pytest.raises(AssessorError, match="記錄平常成績"):
        esscore.fill({"1": 80}, "平常", data["context"], pid=pid)
    assert not log.exists()
    assert esscore.fill({"1": 80}, "定期", data["context"], pid=pid)["filled"] == ["1"]


def test_fill_turns_off_autosave(fake):
    pid, _ = fake
    data = esscore.read(pid=pid)
    assert data["autoSave"] is True
    assert esscore.fill({"1": 90}, "平常", data["context"], dry_run=True, pid=pid)["autoSaveWasOn"] is True
    assert esscore.read(pid=pid)["autoSave"] is True  # 預覽不動
    done = esscore.fill({"1": 90}, "平常", data["context"], pid=pid)
    assert done["autoSaveWasOn"] is True and "換班級" in done["reminder"]
    assert esscore.read(pid=pid)["autoSave"] is False  # 填完保持關閉
    assert esscore.fill({"3": 70}, "平常", data["context"], pid=pid)["autoSaveWasOn"] is False


@pytest.fixture(params=["none", "stuck"])
def bad_autosave(request, monkeypatch):
    monkeypatch.setenv("FAKE_AUTO", request.param)


def test_refuses_when_autosave_cannot_be_turned_off(bad_autosave, fake):
    pid, log = fake
    data = esscore.read(pid=pid)
    with pytest.raises(AssessorError, match="自動存檔"):
        esscore.fill({"1": 90}, "平常", data["context"], pid=pid)
    assert not log.exists()


def test_select(fake):
    pid, log = fake
    assert any("902:電腦" in items for items in esscore.options(pid=pid))
    data = esscore.select("902", "第二次", pid=pid)
    assert [r["seat"] for r in data["rows"]] == ["7"] and "902:電腦" in data["context"]
    esscore.select("902", "第二次", pid=pid)  # 已選好就不重選
    sel = log.with_name(log.name + ".sel").read_text("mbcs").split()
    assert sel == ["902:電腦", "第二次"]
    with pytest.raises(AssessorError):
        esscore.select("電腦", pid=pid)  # 對到兩個


def test_read_and_fill(fake):
    pid, log = fake
    data = esscore.read(pid=pid)
    assert [r["seat"] for r in data["rows"]] == ["1", "2", "3", "4"]
    assert "name" not in data["rows"][0] and data["rows"][1]["平常"] == "55"
    assert esscore.read(include_names=True, pid=pid)["rows"][0]["name"] == "假名1"

    scores = {"1": 90, "2": 80, "3": 72.5, "9": 60}
    preview = esscore.fill(scores, "平常", data["context"], dry_run=True, pid=pid)
    assert preview["filled"] == ["1", "3"] and not log.exists()

    done = esscore.fill(scores, "平常", data["context"], pid=pid)
    assert done["filled"] == ["1", "3"] and done["conflict"] == ["2"]
    assert done["noScore"] == ["4"] and done["notInGrid"] == ["9"] and done["failed"] == []
    after = esscore.read(pid=pid)["rows"]
    assert [r["平常"] for r in after] == ["90", "55", "72.5", ""]
    assert log.read_text().split() == ["0", "2"]  # 系統收得到「已修改」事件

    assert esscore.fill(scores, "平常", data["context"], overwrite=True, pid=pid)["filled"] == ["2"]
    with pytest.raises(AssessorError):
        esscore.fill(scores, "平常", "別的班", pid=pid)
    with pytest.raises(AssessorError):
        esscore.fill({"1": 101}, "平常", data["context"], pid=pid)
    with pytest.raises(AssessorError):
        esscore.fill(scores, "學期成績", data["context"], pid=pid)
