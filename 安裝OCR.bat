@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 選配：畫面文字辨識，用來遮掉影片和圖片裡的姓名
rem onnxruntime 還沒有 Python 3.15 的版本，所以另外用 3.12～3.14 建環境
for %%v in (3.14 3.13 3.12) do if not exist ocr-runtime\Scripts\python.exe py -%%v -m venv ocr-runtime >nul 2>nul
if not exist ocr-runtime\Scripts\python.exe (
  echo 需要 Python 3.12、3.13 或 3.14 其中一個，請先到 python.org 安裝。
  goto fail
)
ocr-runtime\Scripts\python.exe -m pip install -r requirements-ocr.txt || goto fail
echo.
echo 安裝完成。之後讀進來的影片和圖片會自動檢查畫面裡的姓名。
pause
exit /b 0
:fail
echo 安裝失敗，請看上面的訊息。
pause
exit /b 1
