"""作業表：每個年級有哪些作業、用哪份評分標準。老師在網頁設定一次，Claude 照表抓作品和評分。
只放作業名稱和評分標準代號，不含任何學生資料，所以 MCP 可以讀。 made by 資訊老師黃博胤"""
from . import rubric
from .common import AssessorError, data_root, read_json, write_json

GRADES = "123456"


def _path():
    return data_root() / "作業表.json"


def rows(grade: str = "") -> list[dict]:
    data = read_json(_path(), {}) or {}
    return [r for r in data.get("rows", []) if not grade or r["grade"] == grade]


def save(grade: str, title: str, rubric_id: str = "", remove: bool = False) -> None:
    title = str(title).strip()
    if grade not in GRADES or len(grade) != 1:
        raise AssessorError("年級不對")
    if not title or len(title) > 80:
        raise AssessorError("作業名稱要 1～80 個字")
    if rubric_id and not remove:
        rubric.load(rubric_id)
    kept = [r for r in rows() if (r["grade"], r["title"]) != (grade, title)]
    if not remove:
        kept.append({"grade": grade, "title": title, "rubric_id": rubric_id})
    data_root().mkdir(parents=True, exist_ok=True)
    write_json(_path(), {"rows": sorted(kept, key=lambda r: (r["grade"], r["title"]))})
