@echo off
setlocal
title Phoenix - Research Studio
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONDONTWRITEBYTECODE=1"

echo Phoenix Research Studio launcher - opens /studio on the configured board entry (.quant_v1, port 8788).
echo Auto-restarts a verified stale Phoenix instance whenever backend/frontend code is updated on disk.
echo Keep this window open while Phoenix is running; close it to stop the server.
echo Optional flags: --check, --restart, --data-root .ex03/u --port 8786, --pilot, --demo, --desktop.
echo.

if "%~1"=="" (
  set "PHOENIX_ARGS=--studio --restart-if-stale"
) else (
  set "PHOENIX_ARGS=%*"
)

if exist "%~dp0.venv\Scripts\python.exe" goto project_dotvenv
if exist "%~dp0venv\Scripts\python.exe" goto project_venv
if exist "%LocalAppData%\Programs\Python\Python311\python.exe" goto user_python311
where py >nul 2>nul
if not errorlevel 1 goto python_launcher
where python >nul 2>nul
if not errorlevel 1 goto python_path
echo Python was not found. Install Python 3.11 and the Phoenix Web dependencies.
pause
exit /b 2

:project_dotvenv
"%~dp0.venv\Scripts\python.exe" -B "%~dp0scripts\launch_phoenix.py" %PHOENIX_ARGS%
goto done
:project_venv
"%~dp0venv\Scripts\python.exe" -B "%~dp0scripts\launch_phoenix.py" %PHOENIX_ARGS%
goto done
:user_python311
"%LocalAppData%\Programs\Python\Python311\python.exe" -B "%~dp0scripts\launch_phoenix.py" %PHOENIX_ARGS%
goto done
:python_launcher
py -3 -B "%~dp0scripts\launch_phoenix.py" %PHOENIX_ARGS%
goto done
:python_path
python -B "%~dp0scripts\launch_phoenix.py" %PHOENIX_ARGS%
:done
set "PHOENIX_EXIT=%ERRORLEVEL%"
if not "%PHOENIX_EXIT%"=="0" pause
exit /b %PHOENIX_EXIT%
