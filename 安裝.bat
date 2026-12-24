@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  python -m venv .venv || goto fail
)
.venv\Scripts\python.exe -m pip install -r requirements.txt || goto fail
echo.
echo 安裝完成。
echo.
echo 接到 Claude Code：在終端機貼上這一行
echo claude mcp add assessor -e PYTHONPATH="%CD%" -- "%CD%\.venv\Scripts\python.exe" -X utf8 -m assessor.mcp_server
echo.
echo 其他 Agent 的設定方式見 docs\安裝與設定.md
pause
exit /b 0
:fail
echo 安裝失敗，請看上面的訊息。
pause
exit /b 1
