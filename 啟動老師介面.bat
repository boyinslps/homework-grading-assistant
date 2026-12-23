@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo 請先執行 安裝.bat
  pause
  exit /b 1
)
.venv\Scripts\python.exe -X utf8 -m assessor.web --open
if errorlevel 1 pause
