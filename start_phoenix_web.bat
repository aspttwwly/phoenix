@echo off
setlocal

title Phoenix Web
cd /d "%~dp0"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo.
echo ==========================================
echo   Phoenix - Web Command Center
echo ==========================================
echo.
echo Working directory:
echo   %CD%
echo.
echo URL:
echo   http://127.0.0.1:8765/
echo.

if exist "%~dp0venv\Scripts\python.exe" (
  echo Using local venv:
  echo   %~dp0venv\Scripts\python.exe
  "%~dp0venv\Scripts\python.exe" phoenix_web.py --host 127.0.0.1 --port 8765 --open
  goto :done
)

if exist "%~dp0.venv\Scripts\python.exe" (
  echo Using local .venv:
  echo   %~dp0.venv\Scripts\python.exe
  "%~dp0.venv\Scripts\python.exe" phoenix_web.py --host 127.0.0.1 --port 8765 --open
  goto :done
)

where py >nul 2>nul
if %ERRORLEVEL%==0 (
  echo Using Python launcher:
  py -3 --version
  py -3 phoenix_web.py --host 127.0.0.1 --port 8765 --open
  goto :done
)

where python >nul 2>nul
if %ERRORLEVEL%==0 (
  echo Using system Python:
  python --version
  python phoenix_web.py --host 127.0.0.1 --port 8765 --open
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
echo Phoenix Web failed to start. Error code: %PHOENIX_EXIT_CODE%
echo.
pause

:end
endlocal
