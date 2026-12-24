@echo off
chcp 65001 >nul
cd /d "%~dp0"
set /p C=班級（例如 501）：
.venv\Scripts\python.exe -X utf8 tools\抓影片連結.py %C%
pause
