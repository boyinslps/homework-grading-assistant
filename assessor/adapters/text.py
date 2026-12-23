"""純文字檔。"""
from . import Adapter, Content, Section


def plain(path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp950"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise ValueError("encoding")


def read(paths, ctx) -> Content:
    content = Content()
    for path in paths:
        try:
            content.sections += [Section(text=line.strip()) for line in plain(path).splitlines() if line.strip()]
        except (OSError, ValueError):
            content.problems.append("文字檔壞掉了或看不懂編碼，請學生重交")
    return content


ADAPTER = Adapter(id="text", name="文字", extensions=(".txt", ".md"), view="text", read=read,
                  guide="段落是檔案裡的每一行。")
