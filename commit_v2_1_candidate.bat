@echo off
setlocal

title Phoenix v2.1 Candidate Commit
cd /d "%~dp0"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo.
echo ==========================================
echo   Phoenix v2.1 Candidate Commit
echo ==========================================
echo.
echo This will run the generic Phoenix candidate commit workflow:
echo   1. local compile and unittest verification
echo   2. release-relevant candidate staging
echo   3. candidate implementation commit
echo.

if exist "%~dp0venv\Scripts\python.exe" (
  "%~dp0venv\Scripts\python.exe" candidate_commit.py v2.1
  goto :done
)

if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" candidate_commit.py v2.1
  goto :done
)

where py >nul 2>nul
if %ERRORLEVEL%==0 (
  py -3 candidate_commit.py v2.1
  goto :done
)

where python >nul 2>nul
if %ERRORLEVEL%==0 (
  python candidate_commit.py v2.1
  goto :done
)

echo Python was not found.
set "PHOENIX_EXIT_CODE=1"
goto :fail

:done
set "PHOENIX_EXIT_CODE=%ERRORLEVEL%"
if not "%PHOENIX_EXIT_CODE%"=="0" goto :fail
echo.
echo Phoenix v2.1 candidate commit completed.
goto :end

:fail
echo.
echo Phoenix v2.1 candidate commit failed. Error code: %PHOENIX_EXIT_CODE%
echo No candidate commit was created unless the script reported success above.

:end
echo.
git status --short
echo.
pause
endlocal
