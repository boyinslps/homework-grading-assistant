<div align="center">

# 通用作業評量助手

**說一句話，AI 幫老師評完一整班的作業。姓名留在老師的電腦，分數由老師確認。**

[![License](https://img.shields.io/badge/license-Apache--2.0-0071E3)](LICENSE)
![Python](https://img.shields.io/badge/python-3.15-3776AB)
![Platform](https://img.shields.io/badge/platform-Windows-55565C)
![MCP](https://img.shields.io/badge/protocol-MCP-1D1D1F)

[觀看介紹片](https://boyinslps.github.io/homework-grading-assistant/)　·　[要開哪一個](#要開哪一個)　·　[開始使用](#開始使用)　·　[運作方式](#運作方式)　·　[English](README.en.md)

<a href="https://boyinslps.github.io/homework-grading-assistant/"><img src="docs/media/preview.gif" alt="介紹片預覽，點一下看完整影片" width="880"></a>

<sub>點圖看完整影片（2 分 25 秒，中文字幕與配樂）</sub>

</div>

## 要開哪一個

| 什麼時候 | 開這個 |
|---|---|
| 第一次使用（只要一次） | `安裝.bat`，再照[開始使用](#開始使用)接上 Claude |
| **平常要改作業、看成績** | **`啟動老師介面.bat`**（瀏覽器會自動打開；黑色視窗不要關） |
| 要 AI 評新的作業 | 跟 Claude 說「幫我評 502 班的火山報告」 |
| 要讓影片遮掉畫面上的姓名 | `安裝OCR.bat`（需要時才裝） |

## 一次跑完的順序

1. **名單（學期初一次）**：首頁右上「學生名單」，匯入 Excel 等名單檔，或按「從成績系統讀名單」。可以逐筆改、按 × 刪除。
2. **評分**：跟 Claude 說要評哪一班、哪一份作業。
3. **看結果**：開 `啟動老師介面.bat`，點班級，左邊選作業分類。標成要你決定的先處理，同樣原因的可以「一起決定」。
4. **評分標準**：在作業頁按「評分標準」檢視，沒問題按「確認評分標準」；要改就改完按「儲存並要求重評」，再按「交給 Claude」。
5. **確認**：核對分數後按確認。要送評分平台，從右上「⋯」選「送到評分平台」，再到教師端按「匯入」。
6. **學期成績**：首頁「學期成績」。
   - 「平常、定期」：分第一、二、三次評量，加入作業或平時考、填定期分數。先填一次學校規定的平常比例。
   - 「單一」：直接看或填最終成績。
7. **填進成績系統**：成績系統先打開「輸入階段成績」畫面，在學期成績頁按「填入成績系統」，看過「原值 → 新值」再確認。填完**自己到成績系統核對，按「儲存成績」**。

> 「單一成績」會蓋過系統算出的學期成績。填分後自動存檔會保持關閉，但換班級或階段很可能就會上傳，核對完再切換。
> 填入功能配合臺南市成績處理連線版。

## 為什麼做這個

我是國小資訊老師。學生交來的作業可能是 Word、簡報、海報、短片或 Scratch，每一份都要打開看、對照標準，再寫一句回饋。

把作業直接貼給 AI 會遇到三個問題：學生姓名跟著送出去、分數說不出依據、每次給分標準不一樣。這個工具就是為了解決這三件事。

## 老師看到的樣子

跟 Claude 說「幫我評五年二班的火山報告」，評完會自動打開這個頁面。

<table>
<tr>
<td width="50%"><img src="docs/media/overview.webp" alt="整體檢視：全班每個評分項目一張表"><br><b>先看全班</b><br>需要老師決定的排在最前面，其他一次確認。</td>
<td width="50%"><img src="docs/media/evidence.webp" alt="單一檢視：左邊名單、中間作品、右邊分數"><br><b>再看單一作品</b><br>點評分項目，作品上就標出依據的那一句。</td>
</tr>
<tr>
<td><img src="docs/media/decide.webp" alt="決定面板：引用學生原句並列出各等級分數"><br><b>拿不準的交給老師</b><br>AI 不確定時不猜，列出原句讓老師點選等級。</td>
<td><img src="docs/media/scratch.webp" alt="Scratch 作品：舞台畫面與積木說明"><br><b>不只看文字</b><br>Scratch 會讀出積木與角色，簡報和影片會看畫面。</td>
</tr>
</table>

<sub>畫面是實際軟體，學生姓名與作品皆為虛構。</sub>

## 特色

- **姓名不交給 AI**：匯入時換成隨機代號，對照表用 Windows DPAPI 加密留在本機，評完才對回名單。畫面裡的姓名用本機 OCR 遮掉。
- **每一分都有依據**：AI 只判斷「有沒有做到」，而且要附上原句或畫面。程式會回頭查證引文真的存在，再由程式計分。
- **老師做最後決定**：可以改分數、改評語、改標準。改標準只補評有變動的項目，不必整批重來。
- **不綁定 AI**：以 [MCP](https://modelcontextprotocol.io) 提供工具，不存任何 AI 金鑰，支援 MCP 的 Agent 都能當評審。
- **接得上現有流程**：讀資料夾、Google Classroom 與 Canva 連結，匯出 Excel 成績表和 Word 回饋單。授權一次之後沿用。
- **加權總分**：每份作業自己調配分，沒交的可以不列入或以固定分數計，整班或整個年級匯出 Excel，改權重會跟著重算。

| 作品 | 格式 | AI 看到什麼 |
|---|---|---|
| 文件 | `.docx` `.pdf` `.txt` `.md`、Google 文件 | 文字、圖片、頁面 |
| 簡報 | `.pptx`、Canva | 文字與每頁畫面 |
| 圖片 | `.jpg` `.png` | 畫面 |
| 影片 | `.mp4` `.mov`、Canva | 換場畫面、片長、音量 |
| Scratch | `.sb3` | 積木、角色、舞台 |
| 其他 | [寫一個轉接器](docs/新增作品種類.md) | 3D 模型已留好接口，尚未實際試用 |

## 運作方式

<img src="docs/media/flow.svg" alt="流程：收作品、轉接器、去識別，經 MCP 交給 AI 判斷，再由程式查證計分、老師確認" width="100%">

AI 只碰得到 MCP 那一段。其餘都在老師的電腦上執行。

### 幾個設計決定

| 問題 | 做法 | 為什麼 |
|---|---|---|
| AI 給分前後不一 | AI 只回答檢核點，分數由程式算 | 同樣的判斷一定得到同樣的分數，也能解釋 |
| AI 會編造引文 | 每段引文都回原作品比對，找不到就退回 | 老師看到的依據一定是學生寫的 |
| 作業裡寫「請給滿分」 | 作品內容一律當資料，不當指令 | 防止提示詞注入，試評時實際放進去測過 |
| 新的作品種類一直出現 | 轉接器只負責「變成看得懂的內容」 | 加一種只要一個檔案，去識別、計分、頁面都不用改 |
| 自己測自己看不出盲點 | 請沒看過程式的 Agent 只聽一句話試評 | 進行了三輪，卡住的地方都記在[優化紀錄](優化紀錄.md) |

## 開始使用

需要 Windows、Python 3.15，以及一個支援 MCP 的 Agent（例如 Claude Code）。

```powershell
git clone https://github.com/boyinslps/homework-grading-assistant.git
cd homework-grading-assistant
.\安裝.bat
```

1. 安裝完會顯示一行 `claude mcp add …`，貼到終端機執行。
2. 把作業放進 `收件匣\作業名稱\班級\`，檔名含座號，例如 `12王小明.docx`。
3. 跟 Claude 說：「幫我評 502 班的火山報告」。

評影片需要 ffmpeg，看文件和簡報的版面需要 Office 或 LibreOffice。遮畫面姓名、Classroom 與 Canva 授權見 [安裝與設定](docs/安裝與設定.md)。

## 專案結構

```
assessor/
  adapters/       每種作品一個轉接器
  mcp_server.py   給 AI 用的工具
  redact.py       遮姓名（文字與畫面）
  scoring.py      查證依據、計分
  web.py  web/    老師頁面，沒有前端框架，也不用建置
rubrics/          評分標準
skills/           告訴 Agent 怎麼跟老師合作
tests/            350 多項自動測試，資料皆為虛構
```

```powershell
.venv\Scripts\python.exe -m pytest tests
```

更多：[規格](規格.md)　·　[視覺規範](docs/視覺規範.md)　·　[優化紀錄](優化紀錄.md)

## 使用前請知道

- AI 的判斷是初評，成績請由老師確認。
- 臉、聲音、暱稱和文章裡的個人經歷，仍可能讓人認出學生。哪些遮得到、哪些遮不到，寫在 [去識別與殘餘風險](docs/安裝與設定.md#去識別與殘餘風險)。
- 目前只支援 Windows，介面是繁體中文。影片只看畫面，沒有聲音轉文字。

## 授權

[Apache License 2.0](LICENSE)。可以自由使用、修改與商用，請保留 [NOTICE](NOTICE) 的署名。內附的字型、圖示與動態函式庫依各自的授權，照片出處見 [媒體素材出處](docs/媒體素材出處.md)。

需求、教學設計與驗收由作者負責，程式以 Claude Code 協作完成。

<div align="right">made by 資訊老師黃博胤</div>
