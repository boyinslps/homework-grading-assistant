@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  python -m venv .venv || goto fail
)
.venv\Scripts\python.exe -m pip install -r requirements.txt || goto fail
echo.
echo 安裝完成。MCP 設定方式見 README.md
pause
exit /b 0
:fail
echo 安裝失敗，請看上面的訊息。
pause
exit /b 1
