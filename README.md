# 作品評量機器人

讀學生作品（影片、文字報告），依規準產生分數與回饋，老師確認後匯出。以 MCP 伺服器提供，任何支援 MCP 的 Agent 都能當評審。行為以 `規格.md` 為準。

## 安裝（Windows）

1. 安裝 Python 3.15（本專案以 3.15.2 測試），雙擊 `安裝.bat`（在專案內建 `.venv`，不動全域環境）。
2. ffmpeg：預設 `C:\Users\Roki\tools\ffmpeg\bin\ffmpeg.exe`，別處請設環境變數 `ASSESSOR_FFMPEG`。
3. 畫面姓名塗抹（選配但建議）：預設用 `D:\自動化教案生成工作流\評分平台\ocr-runtime\python.exe`（唯讀使用），別處請設 `ASSESSOR_OCR_PYTHON`。沒有 OCR 時，影片會標「畫面姓名未檢查」，老師放行前 Agent 拿不到畫面。

其他環境變數：`ASSESSOR_DATA`（資料夾，預設 `data/`）、`ASSESSOR_RUBRICS`（預設 `rubrics/`）。

## 接 Claude Code

抓檔與評分**分開接**，不要同一個對話同時接兩個。

```
claude mcp add assessor-grade -e PYTHONPATH="D:\claude 工作區\作品評量機器人" -- "D:\claude 工作區\作品評量機器人\.venv\Scripts\python.exe" -X utf8 -m assessor.mcp_server --role grade
claude mcp add assessor-fetch -e PYTHONPATH="D:\claude 工作區\作品評量機器人" -- "D:\claude 工作區\作品評量機器人\.venv\Scripts\python.exe" -X utf8 -m assessor.mcp_server --role fetch
```

操作說明給 Agent：`skills/作品評量/SKILL.md`。

## 接其他 MCP Agent

用 stdio，設定範例見 `mcp設定範例.json`（把路徑改成自己的；要抓檔就把 `grade` 改成 `fetch`）。

## 老師端介面

建批次、匯入名單與作品、批改、確認、匯出由本機頁面呼叫 `assessor/api.py`（頁面與匯出另行開發）。抓檔下載的影片要經 `api.process_pending(批次)` 塗抹姓名後，評分角色才看得到。

## 去識別與殘餘風險

做法：隨機代號；代號對照表用 Windows DPAPI 加密（只有同一個 Windows 帳號解得開，換電腦或重灌就打不開）；文字在匯入時遮掉名單姓名；影格用本機 OCR 塗抹；影片去中繼資料；聲音不外送。

**仍可能認出學生的情況**：

- 作品裡的臉、身影、背景環境。
- 聲音線索透過逐字稿（自我介紹、綽號、同學的稱呼）。
- 暱稱、綽號、英文名、錯字姓名、名單上沒有的人（家人、老師、他班同學）不會被遮。
- OCR 漏掉的手寫字、藝術字、很小或轉向的字；抽樣影格之間一閃而過的畫面（Agent 看不到，但原始影片在本機仍有）。
- 文字報告裡的圖片目前不讀，只記張數。
- 寫作內容本身的個人經歷。
- 本機 `data/` 裡的原始影片與未塗抹影格是沒有加密的，請保護這台電腦，不要把 `data/` 放到雲端同步資料夾。

## 測試

```
.venv\Scripts\python.exe -m pytest tests
```

made by 資訊老師黃博胤
