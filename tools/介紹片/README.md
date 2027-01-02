# 介紹片（docs/media/intro.mp4）怎麼重做

畫面全部是虛構資料。不要在專案資料夾裡直接跑，先整包複製到一個暫存資料夾：

1. 把本資料夾的檔案複製到暫存資料夾，再把 `assessor/`、`skills/`、`tools/` 複製到它底下的 `app/`。
2. `app/data/表件格式/<表件名>/` 放兩份示範用的空白檔名（影片的「表件格式」那一段要用）。
3. 用 `.venv` 的 python：先跑 `demo.py`（開示範頁面，8765 埠；要重拍先刪 `demo/`），另開一個視窗跑 `shoot.py`（拍操作畫面到 `shots/`，先建好資料夾）。
4. 改字幕在 `beats.py`；每段停留時間照字數算，沒有旁白。
5. `render.py check` 看每段樣張（`peek/`），`render.py` 出片到 `out/intro.mp4`。需要 ffmpeg 與 Edge。

made by 資訊老師黃博胤
