@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo  柚子短剧下载器  (仅个人本地保存)
echo  直接把剧集页链接粘贴到下面即可
echo ============================================
set "URL="
set /p "URL=剧集链接: "
if "%URL%"=="" (
  echo 没有输入链接，退出。
  pause
  exit /b 1
)
python "%~dp0youzi_dl.py" "%URL%" --jobs 8
echo.
pause
