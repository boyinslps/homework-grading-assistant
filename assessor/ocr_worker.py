"""在 OCR 執行環境（RapidOCR）裡跑的子程序：stdin 收 {names, images:[[原圖,輸出]]}，把含姓名的文字框塗掉。
只能用那個環境有的套件，不可 import 本專案。"""
import json
import logging
import re
import sys

logging.disable(logging.CRITICAL)
CLASS_RE = re.compile(r"[0-9一二三四五六七八九十]+年[0-9一二三四五六七八九十]+班|[0-9]+班[0-9]+號|座號")


def norm(s):
    return re.sub(r"[\s·•‧・.,:：、_\-]+", "", s).lower()


def hit(text, names):
    t = norm(text)
    if CLASS_RE.search(t):
        return True
    for n in (norm(x) for x in names):
        if n and n in t:
            return True
        # 三個字以上容許 OCR 認錯一個字（寧可多塗）
        if len(n) >= 3:
            for i in range(len(t) - len(n) + 1):
                if sum(a != b for a, b in zip(t[i:i + len(n)], n)) <= 1:
                    return True
    return False


def main():
    import cv2
    import numpy as np
    from rapidocr import RapidOCR

    job = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    engine = RapidOCR()
    total = 0
    for src, dst in job["images"]:
        img = cv2.imdecode(np.fromfile(src, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return {"ok": False}
        r = engine(img, use_det=True, use_cls=False, use_rec=True)
        boxes = list(r.boxes) if r.boxes is not None else []
        txts = list(r.txts or [])
        rects = []
        for box in boxes:
            pts = np.array(box)
            x0, y0 = pts.min(axis=0)
            x1, y1 = pts.max(axis=0)
            rects.append((int(x0), int(y0), int(x1), int(y1)))
        bad = {i for i, t in enumerate(txts) if hit(t, job["names"])}
        # 姓名被切成左右兩框：同一行相鄰兩框接起來再比一次
        for i, a in enumerate(rects):
            for j, b in enumerate(rects):
                same_line = abs((a[1] + a[3]) - (b[1] + b[3])) < (a[3] - a[1])
                if i != j and same_line and 0 <= b[0] - a[2] < 2 * (a[3] - a[1]) and hit(txts[i] + txts[j], job["names"]) \
                        and not hit(txts[i], job["names"]) and not hit(txts[j], job["names"]):
                    bad |= {i, j}
        for i in bad:
            x0, y0, x1, y1 = rects[i]
            pad = max(3, (y1 - y0) // 6)
            cv2.rectangle(img, (x0 - pad, y0 - pad), (x1 + pad, y1 + pad), (40, 40, 40), -1)
        total += len(bad)
        ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
        if not ok:
            return {"ok": False}
        enc.tofile(dst)
    return {"ok": True, "hits": total}


if __name__ == "__main__":
    try:
        out = main()
    except Exception:  # noqa: BLE001  錯誤內容可能含路徑或姓名，不輸出
        out = {"ok": False}
    print(json.dumps(out))
