"""在 OCR 執行環境（RapidOCR）裡跑的常駐子程序：模型只載入一次，stdin 每行一件 {names, images:[[原圖,輸出]]}，
stdout 每件回一行，把含姓名的文字框塗掉。只能用那個環境有的套件，不可 import 本專案。

為了快，只辨識「有東西的範圍」（裁掉單色空白邊），文字的放大倍率和整張辨識時一樣，所以辨識力不變。"""
import json
import logging
import re
import sys

logging.disable(logging.CRITICAL)
CLASS_RE = re.compile(r"[0-9一二三四五六七八九十]+年[0-9一二三四五六七八九十]+班|[0-9]+班[0-9]+號|座號")


def norm(s):
    return re.sub(r"[\s·•‧・.,:：、_\-]+", "", s).lower()


def hit(text, names, classes=True):
    t = norm(text)
    if classes and CLASS_RE.search(t):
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


MIN_SIDE = 736   # RapidOCR 預設：短邊不足這個長度就放大
PAD = 32


def content_box(img, np):
    """回傳有內容的範圍 (x0, y0, x1, y1)；整張同一色回傳 None。"""
    h, w = img.shape[:2]
    border = np.concatenate([img[0], img[-1], img[:, 0], img[:, -1]])
    background = np.median(border, axis=0)
    mask = np.abs(img.astype(np.int16) - background).max(axis=2) > 10
    rows, cols = np.flatnonzero(mask.any(axis=1)), np.flatnonzero(mask.any(axis=0))
    if not len(rows):
        return None
    x0, x1 = max(0, cols[0] - PAD), min(w, cols[-1] + 1 + PAD)
    y0, y1 = max(0, rows[0] - PAD), min(h, rows[-1] + 1 + PAD)
    # 太扁或太小的範圍，RapidOCR 會跳過偵測，補高一點
    need_h = min(h, max(160, (x1 - x0) // 4))
    if y1 - y0 < need_h:
        y0 = max(0, min(y0 - (need_h - (y1 - y0)) // 2, h - need_h))
        y1 = y0 + need_h
    if x1 - x0 < 160:
        x0 = max(0, min(x0 - 80, w - 160))
        x1 = min(w, x0 + 160)
    return int(x0), int(y0), int(x1), int(y1)


def read_boxes(engine, img, cv2, np):
    """回傳 ([(x0,y0,x1,y1)], [文字])，座標是原圖的。"""
    box = content_box(img, np)
    if box is None:
        return [], []
    x0, y0, x1, y1 = box
    crop = img[y0:y1, x0:x1]
    scale = max(1.0, MIN_SIDE / min(img.shape[:2]))  # 依整張圖決定，和不裁切時一樣
    if scale > 1:
        crop = cv2.resize(crop, None, fx=scale, fy=scale)
    r = engine(crop, use_det=True, use_cls=False, use_rec=True)
    boxes = list(r.boxes) if r.boxes is not None else []
    rects = []
    for b in boxes:
        pts = np.array(b) / scale
        a0, b0 = pts.min(axis=0)
        a1, b1 = pts.max(axis=0)
        rects.append((int(a0) + x0, int(b0) + y0, int(a1) + x0, int(b1) + y0))
    return rects, list(r.txts or [])


def redact(engine, job, cv2, np):
    total, found = 0, []
    for src, dst in job["images"]:
        img = cv2.imdecode(np.fromfile(src, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return {"ok": False}
        rects, txts = read_boxes(engine, img, cv2, np)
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
        h, w = img.shape[:2]
        found.append([[rects[i][0] / w, rects[i][1] / h, rects[i][2] / w, rects[i][3] / h]
                      for i in sorted(bad) if hit(txts[i], job["names"], False) or not CLASS_RE.search(norm(txts[i]))])
        ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
        if not ok:
            return {"ok": False}
        enc.tofile(dst)
    return {"ok": True, "hits": total, "boxes": found}


def main():
    import cv2
    import numpy as np
    from rapidocr import RapidOCR

    threads = int(sys.argv[1]) if len(sys.argv) > 1 else -1
    out = sys.stdout
    sys.stdout = sys.stderr  # 套件自己印的東西不可混進回覆
    engine = RapidOCR(params={"Det.limit_type": "max", "Det.limit_side_len": 4000,
                              "EngineConfig.onnxruntime.intra_op_num_threads": threads})
    for line in sys.stdin.buffer:
        try:
            reply = redact(engine, json.loads(line.decode("utf-8")), cv2, np)
        except Exception:  # noqa: BLE001  錯誤內容可能含路徑或姓名，不輸出
            reply = {"ok": False}
        out.write(json.dumps(reply) + "\n")
        out.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        sys.exit(1)
