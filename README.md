# 作品評量機器人

跟 Claude 說一聲，它幫你把學生作品評好（文件、簡報、圖片、影片、Canva、程式與 3D 作品等），你確認就好。

## 三步驟

1. **放作品**：放進「收件匣」資料夾的 `作業名稱\班級\` 裡，檔名寫班級座號或座號姓名（例如 `50712`、`12王小明`）。有接 Google Classroom、評分平台或學習單資料庫的，這步可以省略。
2. **跟 Claude 說**：「幫我評 502 班的查證報告」。沒有評分標準時它直接擬一份或用通用標準評完，告訴你這次看哪幾項，要改再說。
3. **在打開的頁面確認**：看分數和給學生的兩句話，要改就改，按「確認」。需要的話匯出 Excel 成績表和 Word 回饋單。

學生交在學習單裡的 Canva 影片和手冊，說「幫我評 501 的行動影片」就會自動下載再評。

**授權只要做一次**：雙擊 `啟動老師介面.bat`，到「設定」把要用的接好。「連接 Canva」會打開一個專用的 Edge 視窗，登入後自己關掉；過期時頁面會寫「登入過期」，再按一次就好。若視窗裡的 Google 按鈕登不進去，改用電子郵件登入。

評分從寬：有寫、意思對就給分，分數落在 80～100；沒交、讀不到、完全沒內容的不給分。學生的姓名和座號不會交給 AI，它只看到代號。

第一次使用要先安裝，並把它接到 Claude（見下面）。

---

## 技術說明

行為以 `規格.md` 為準。以 MCP 伺服器提供，任何支援 MCP 的 Agent 都能當評審。

### 安裝（Windows）

1. 安裝 Python 3.15（本專案以 3.15.2 測試），雙擊 `安裝.bat`（在專案內建 `.venv`，不動全域環境）。抓 Canva 作品用電腦內建的 Edge，不用另外裝瀏覽器或 Node。
2. ffmpeg：預設 `C:\Users\Roki\tools\ffmpeg\bin\ffmpeg.exe`，別處請設環境變數 `ASSESSOR_FFMPEG`。
3. 畫面姓名塗抹（選配但建議）：預設用 `D:\自動化教案生成工作流\評分平台\ocr-runtime\python.exe`（唯讀使用），別處請設 `ASSESSOR_OCR_PYTHON`。沒有 OCR 時，影片會標「畫面姓名未檢查」，老師放行前 Agent 拿不到畫面。

其他環境變數：`ASSESSOR_DATA`（資料夾，預設 `data/`）、`ASSESSOR_RUBRICS`（預設 `rubrics/`）。

### 接 Claude

```
claude mcp add assessor -e PYTHONPATH="D:\claude 工作區\作品評量機器人" -- "D:\claude 工作區\作品評量機器人\.venv\Scripts\python.exe" -X utf8 -m assessor.mcp_server
```

再把 `skills\作品評量\` 整個資料夾複製到 `%USERPROFILE%\.claude\skills\`。其他 Agent 用 stdio，設定範例見 `mcp設定範例.json`。

預設角色 `assistant` 一個就做完整個流程。想分開權限時可用 `--role fetch`（只抓檔）或 `--role grade`（只評分）。

### Google Classroom 授權

在 Google Cloud Console 建 OAuth 用戶端（網頁應用程式，重新導向 URI 填 `http://127.0.0.1:8795/oauth/callback`），啟用 Classroom API 與 Drive API，把用戶端編號與密鑰填進設定頁。

同意畫面一定要這樣設，否則每 7 天就要重新連接一次（[Google 文件](https://developers.google.com/identity/protocols/oauth2#expiration)：使用者類型「外部」且發布狀態「測試中」的專案，更新權杖 7 天到期）：

- 學校 Google Workspace 帳號：使用者類型選「內部」。
- 個人帳號：使用者類型「外部」，發布狀態改成「實際運作中」（沒送審時授權畫面會警告未驗證，自己用可以繼續）。

撤銷授權、超過六個月沒用、或學校管理員的限制，也會讓授權失效。

### 授權存在哪

都在專案資料夾的 `config.json` 與 `data/`（不進版本控制），重開機、換收件匣、重跑 `安裝.bat`、更新程式都沿用。換電腦或重灌要重新授權。

### 老師端頁面

Claude 評完會自動打開（127.0.0.1:8795），只在這台電腦看得到。

### 去識別與殘餘風險

做法：隨機代號；代號對照表用 Windows DPAPI 加密（只有同一個 Windows 帳號解得開，換電腦或重灌就打不開）；文字在匯入時遮掉名單姓名；影格用本機 OCR 塗抹；影片去中繼資料；聲音不外送。

**仍可能認出學生的情況**：

- 作品裡的臉、身影、背景環境。
- 聲音線索透過逐字稿（自我介紹、綽號、同學的稱呼）。
- 暱稱、綽號、英文名、錯字姓名、名單上沒有的人（家人、老師、他班同學）不會被遮。
- OCR 漏掉的手寫字、藝術字、很小或轉向的字；抽樣影格之間一閃而過的畫面（Agent 看不到，但原始影片在本機仍有）。
- 寫作內容本身的個人經歷。
- 本機 `data/` 裡的原始影片與未塗抹影格是沒有加密的，請保護這台電腦，不要把 `data/` 放到雲端同步資料夾。

### 測試

```
.venv\Scripts\python.exe -m pytest tests
```

made by 資訊老師黃博胤
