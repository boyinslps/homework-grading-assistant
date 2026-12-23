"""檢查轉接器：python -m assessor.adapters.check <檔案...>；不給檔案就列出已登記的轉接器。
只用暫存資料夾，不讀名單、不寫批次。圖片會留在印出的資料夾給你看。"""
import io
import sys
import tempfile
from pathlib import Path

from PIL import Image as Pil

from . import broken, declared_metrics, for_path, registry
from ._build import format_problem, read_all


def main(argv=None) -> int:
    files = [Path(a) for a in (sys.argv[1:] if argv is None else argv)]
    if not files:
        for a in registry().values():
            print("%-8s %s  副檔名 %s  數據 %s" % (a.id, a.name, " ".join(a.extensions) or "（只收連結）",
                                                " ".join(a.metrics) or "（共用的）"))
    for b in broken():
        print("壞掉的轉接器 %s：%s" % (b["module"], b["error"]))
    if not files:
        return 1 if broken() else 0
    failed = []
    missing = [f for f in files if not f.is_file()]
    if missing:
        print("找不到檔案：%s" % "、".join(str(f) for f in missing))
        return 1
    for f in files:
        print("%s → %s" % (f.name, for_path(f).id if for_path(f) else format_problem(f)))
    out = Path(tempfile.mkdtemp(prefix="adapter-check-"))
    content, used = read_all(files, out)
    print("用到的轉接器：%s" % "、".join(used))
    print("段落 %d：" % len(content.sections))
    for i, s in enumerate(content.sections[:30], 1):
        if not isinstance(s.text, str):
            failed.append("Section.text 要是文字")
        print("  s%02d%s%s %s" % (i, " [%s]" % s.at if s.at else "", " p%s" % s.page if s.page else "",
                                  str(s.text)[:80].replace("\n", " / ")))
    shots = out / "圖片"
    shots.mkdir()
    print("圖片 %d，存在 %s" % (len(content.images), shots))
    for i, image in enumerate(content.images, 1):
        try:
            with Pil.open(io.BytesIO(image.path) if isinstance(image.path, bytes) else image.path) as im:
                im.convert("RGB").save(shots / ("f%02d.jpg" % i))
                print("  f%02d %dx%d %s%s%s" % (i, *im.size, image.label,
                                                " p%s" % image.page if image.page else "",
                                                " %.1f秒" % image.time if image.time is not None else ""))
        except Exception:  # noqa: BLE001
            failed.append("第 %d 張圖打不開" % i)
    declared = {}
    for key in used:
        declared.update(declared_metrics(key))
    print("數據：%s" % content.metrics)
    for key, value in content.metrics.items():
        if key not in declared:
            failed.append("數據 %s 沒有在 Adapter.metrics 宣告" % key)
        if value is not None and not isinstance(value, (bool, int, float, str)):
            failed.append("數據 %s 的值要是數字、是非或文字" % key)
    print("問題：%s" % (content.problems or "無"))
    if not content.sections and not content.images:
        failed.append("沒有任何段落或圖片")
    for f in failed:
        print("不合格：" + f)
    print("不通過" if failed else "通過")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
