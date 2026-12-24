@echo off
chcp 65001 >nul
cd /d "%~dp0"
.venv\Scripts\python.exe -X utf8 tools\抓影片.py 登入
