@echo off
setlocal

title Phoenix v1.4 Release Gate
cd /d "%~dp0"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo.
echo ==========================================
echo   Phoenix v1.4 Release Gate
echo ==========================================
echo.
echo This will run a release preflight and then a live DeepSeek gate.
echo If and only if both pass, Phoenix will:
echo   1. promote v1.4 draft docs to official docs
echo   2. commit the release docs
echo   3. create git tag v1.4
echo.

if exist "%~dp0venv\Scripts\python.exe" (
  "%~dp0venv\Scripts\python.exe" release_gate.py v1.4
  goto :done
)

if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" release_gate.py v1.4
  goto :done
)

where py >nul 2>nul
if %ERRORLEVEL%==0 (
  py -3 release_gate.py v1.4
  goto :done
)

where python >nul 2>nul
if %ERRORLEVEL%==0 (
  python release_gate.py v1.4
  goto :done
)

echo Python was not found.
set "PHOENIX_EXIT_CODE=1"
goto :fail

:done
set "PHOENIX_EXIT_CODE=%ERRORLEVEL%"
if not "%PHOENIX_EXIT_CODE%"=="0" goto :fail
echo.
echo Phoenix v1.4 release gate completed.
goto :end

:fail
echo.
echo Phoenix v1.4 release gate failed. Error code: %PHOENIX_EXIT_CODE%
echo No v1.4 release tag was created unless the script reported success above.

:end
echo.
pause
endlocal
