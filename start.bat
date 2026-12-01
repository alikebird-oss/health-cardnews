@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
title 건강 카드뉴스
where py >nul 2>nul
if errorlevel 1 (
  where python >nul 2>nul
  if errorlevel 1 (
    echo [안내] Python이 설치되어 있지 않습니다.
    echo https://www.python.org/downloads/ 에서 설치한 뒤 다시 실행해 주세요.
    echo 설치할 때 "Add python.exe to PATH" 에 꼭 체크하세요.
    pause
    exit /b 1
  )
)
if not exist ".venv\Scripts\python.exe" (
  echo 처음 실행입니다. 프로그램을 준비하고 있어요. 몇 분 걸릴 수 있습니다...
  py -3 -m venv .venv 2>nul || python -m venv .venv
)
echo 필요한 구성 요소를 확인하는 중...
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo [오류] 구성 요소 설치에 실패했습니다. 인터넷 연결을 확인하고 다시 실행해 주세요.
  pause
  exit /b 1
)
echo.
echo 승인 화면을 여는 중입니다. 브라우저가 자동으로 열립니다.
echo 이 검은 창을 닫으면 프로그램이 꺼집니다.
echo.
".venv\Scripts\python.exe" -m cardnews.web.app
pause
