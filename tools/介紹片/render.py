"""排時間軸、合成配樂、逐格算圖。render.py check＝只抽樣張；render.py＝出片。 made by 資訊老師黃博胤"""
import json, subprocess, sys, wave
from pathlib import Path
import numpy as np
from playwright.sync_api import sync_playwright
from beats import BEATS

S = Path(__file__).resolve().parent
FFMPEG = str(Path.home() / "tools/ffmpeg/bin/ffmpeg.exe")
FPS, SR = 30, 48000
meta = json.load(open(S / "shots/meta.json"))
MIN = {"@title": 5.5, "@ask": 5.0, "@mask": 5.5, "@check": 6.5, "@end": 7.0}


beats, t = [], 0.0
for chapter, shot, text, click in BEATS:
    dur = max(len(text) * .19 + 1.0, MIN.get(shot, 2.6 if click else 2.2))  # 照字幕閱讀速度
    dur = round(dur * FPS) / FPS
    m = meta.get(shot, {})
    beats.append({"chapter": chapter, "shot": shot, "text": text, "click": bool(click and "click" in m),
                  "xy": m.get("click"), "rect": m.get("rect"), "start": t, "dur": dur})
    if click and "click" not in m:
        sys.exit("沒有點擊位置：" + shot)
    t += dur
total = t
print("秒數", round(total, 1))


def soundtrack():
    n = int(total * SR)
    music = np.zeros(n, np.float32)
    bar = 60 / 84 * 4
    chords = [(48, 55, 64, 71), (45, 52, 60, 67), (41, 48, 57, 64), (43, 50, 59, 62)]
    hz = lambda m: 440 * 2 ** ((m - 69) / 12)

    def add(at, sig):
        a = int(at * SR)
        if a < n:
            music[a:a + len(sig)] += sig[: n - a]

    for k in range(int(total / bar) + 1):
        ch = chords[k % 4]
        x = np.arange(int((bar + .6) * SR)) / SR
        env = np.minimum(1, x / .6) * np.minimum(1, (bar + .6 - x) / .6)
        add(k * bar, sum(np.sin(2 * np.pi * hz(m) * x) for m in ch).astype(np.float32) * env.astype(np.float32) * .05)
        for j, m in enumerate((ch[1], ch[2], ch[3], ch[2], ch[1], ch[3], ch[2], ch[3])):
            y = np.arange(int(.5 * SR)) / SR
            add(k * bar + j * bar / 8, (np.sin(2 * np.pi * hz(m + 12) * y) * np.exp(-y * 9) * np.minimum(1, y / .005) * .07).astype(np.float32))
    x = np.arange(n) / SR
    music *= np.minimum(1, np.minimum(x / 1.0, (total - x) / 2.5)).astype(np.float32)
    mix = music * (.5 / np.abs(music).max())
    with wave.open(str(S / "out/audio.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((mix * 32767).astype(np.int16).tobytes())


with sync_playwright() as p:
    br = p.chromium.launch(channel="msedge", args=["--allow-file-access-from-files"])
    pg = br.new_page(viewport={"width": 1920, "height": 1080})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto((S / "film.html").as_uri())
    pg.evaluate("b => load(b)", beats)
    pg.evaluate("document.fonts.ready")

    def frame(at, **kw):
        pg.evaluate("t => { seek(t); return Promise.all([...document.images].filter(i => i.src).map(i => i.decode())) }", at)
        return pg.screenshot(**kw)

    if "check" in sys.argv:
        from io import BytesIO
        from PIL import Image
        sheet = Image.new("RGB", (2400, 270 * ((len(beats) + 4) // 5)))
        for i, b in enumerate(beats):
            im = Image.open(BytesIO(frame(b["start"] + b["dur"] - .25))).resize((480, 270))
            sheet.paste(im, ((i % 5) * 480, (i // 5) * 270))
        sheet.save(S / "peek/film.png")
    else:
        soundtrack()
        enc = subprocess.Popen([FFMPEG, "-v", "error", "-y", "-f", "image2pipe", "-framerate", str(FPS), "-i", "-",
                                "-i", str(S / "out/audio.wav"), "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                                "-shortest", str(S / "out/intro.mp4")], stdin=subprocess.PIPE)
        for f in range(int(total * FPS)):
            enc.stdin.write(frame(f / FPS, type="jpeg", quality=93))
            if f % 600 == 0:
                print(f, flush=True)
        enc.stdin.close()
        enc.wait()
        (S / "out/beats.json").write_text(json.dumps(beats, ensure_ascii=False), "utf-8")
    print("errors", errs)
