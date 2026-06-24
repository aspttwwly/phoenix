@echo off
setlocal

title Phoenix
cd /d "%~dp0"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo.
echo ==========================================
echo   Phoenix - AI Command Center
echo ==========================================
echo.
echo Working directory:
echo   %CD%
echo.
echo Select mode:
echo   1 = Desktop GUI (Tkinter)
echo   2 = Web Server (FastAPI + Vue)
echo.
set /p MODE="Enter choice [1]: "
if "%MODE%"=="" set MODE=1

if "%MODE%"=="2" (
  echo Starting Web Server...
  echo   http://localhost:8000
  echo   API docs: http://localhost:8000/docs
  set "PHOENIX_TARGET=phoenix_server.py"
) else (
  set "PHOENIX_TARGET=model_committee_gui.py"
)

if exist "%~dp0venv\Scripts\python.exe" (
  echo Using local venv:
  echo   %~dp0venv\Scripts\python.exe
  "%~dp0venv\Scripts\python.exe" %PHOENIX_TARGET%
  goto :done
)

if exist "%~dp0.venv\Scripts\python.exe" (
  echo Using local .venv:
  echo   %~dp0.venv\Scripts\python.exe
  "%~dp0.venv\Scripts\python.exe" %PHOENIX_TARGET%
  goto :done
)

where py >nul 2>nul
if %ERRORLEVEL%==0 (
  echo Using Python launcher:
  py -3 --version
  py -3 %PHOENIX_TARGET%
  goto :done
)

where python >nul 2>nul
if %ERRORLEVEL%==0 (
  echo Using system Python:
  python --version
  python %PHOENIX_TARGET%
  goto :done
)

echo Python was not found.
echo Please install Python 3 or add it to PATH.
set "PHOENIX_EXIT_CODE=1"
goto :fail

:done
set "PHOENIX_EXIT_CODE=%ERRORLEVEL%"
if not "%PHOENIX_EXIT_CODE%"=="0" goto :fail
goto :end

:fail
echo.
echo Phoenix failed to start. Error code: %PHOENIX_EXIT_CODE%
echo.
pause

:end
endlocal
