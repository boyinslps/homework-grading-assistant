"""姓名遮蔽（文字）與影格 OCR 塗抹介面。只接收呼叫者給的名單，本身不讀對照表。"""
import json
import os
import re
import subprocess
from pathlib import Path

NAME_MARK = "〔姓名〕"
COMPOUND = ("歐陽", "司馬", "上官", "諸葛", "司徒", "皇甫", "張簡", "范姜", "端木", "公孫", "夏侯", "令狐")
DEFAULT_OCR_PYTHON = r"D:\自動化教案生成工作流\評分平台\ocr-runtime\python.exe"
_GAP = r"[\s　​·•‧・]*"
_NUM = r"[0-9０-９一二三四五六七八九十]{1,3}"
_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "〔信箱〕"),
    (re.compile(r"(https?://)?(docs|drive|sites)\.google\.com/\S+|(https?://)?(www\.)?canva\.(com|link)/\S+", re.I), "〔雲端連結〕"),
    (re.compile(rf"[一二三四五六1-6１-６]\s*年\s*{_NUM}\s*班(\s*{_NUM}\s*號)?"), "〔班級〕"),
    (re.compile(rf"{_NUM}\s*班\s*{_NUM}\s*號"), "〔班級〕"),
    (re.compile(rf"座號\s*[:：]?\s*{_NUM}(\s*號)?"), "〔座號〕"),
    (re.compile(r"(?<=姓名[:：])[ \t　]*[㐀-鿿]{2,4}"), "〔姓名〕"),
]


def name_tokens(names) -> list[str]:
    """全名加上去姓的名（兩個字以上才換）；長的排前面。"""
    out = set()
    for raw in names:
        name = re.sub(r"\s+", " ", str(raw or "")).strip()
        if len(name) < 2:
            continue
        out.add(name)
        if re.fullmatch(r"[㐀-鿿豈-﫿\U00020000-\U0003ffff]+", name):
            given = name[2:] if len(name) >= 4 and name.startswith(COMPOUND) else name[1:]
            if len(given) >= 2:
                out.add(given)
        elif " " in name:
            out.update(p for p in name.split(" ") if len(p) >= 2)
    return sorted(out, key=len, reverse=True)


def mask(text: str, names, extra=()) -> str:
    """extra：其他要遮的字串（例如班級-座號）。重複套用結果相同。"""
    if not text:
        return text
    text = str(text)
    for pat, mark in _PATTERNS:
        text = pat.sub(mark, text)
    for token in sorted({e for e in extra if e and len(e) >= 3}, key=len, reverse=True):
        text = re.sub(re.escape(token), "〔班級〕", text)
    for token in name_tokens(names):
        chars = [re.escape(c) for c in token if not c.isspace()]
        pat = _GAP.join(chars)
        if token.isascii():
            pat = rf"(?<![A-Za-z]){pat}(?![A-Za-z])"
        text = re.sub(pat, NAME_MARK, text, flags=re.I)
    return text


def ocr_python() -> Path:
    return Path(os.environ.get("ASSESSOR_OCR_PYTHON") or DEFAULT_OCR_PYTHON)


def ocr_available() -> bool:
    py = ocr_python()
    models = py.parent / "Lib" / "site-packages" / "rapidocr" / "models"
    # 模型不齊時 RapidOCR 會下載到那個資料夾；我們只唯讀使用，所以直接當作不可用。
    return py.is_file() and any(models.glob("*det*.onnx")) and any(models.glob("*rec*.onnx"))


def redact_images(pairs, names, timeout: int = 600):
    """pairs=[(原圖, 輸出圖)]。成功回傳塗掉的區塊數；OCR 不可用或任一張失敗回傳 None。
    名單經 stdin 傳給子程序，不出現在命令列，子程序的錯誤輸出一律丟掉。"""
    tokens = name_tokens(names)
    if not tokens or not ocr_available():
        return None
    job = {"names": tokens, "images": [[str(a), str(b)] for a, b in pairs]}
    worker = Path(__file__).with_name("ocr_worker.py")
    try:
        p = subprocess.run(
            [str(ocr_python()), "-B", str(worker)], input=json.dumps(job).encode("utf-8"),
            capture_output=True, timeout=timeout,
        )
        res = json.loads(p.stdout.decode("utf-8").strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    if not res.get("ok") or not all(Path(b).is_file() for _, b in pairs):
        return None
    return int(res.get("hits", 0))
