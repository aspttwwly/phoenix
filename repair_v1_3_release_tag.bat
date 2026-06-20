@echo off
setlocal

title Phoenix v1.3 Tag Repair
cd /d "%~dp0"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo.
echo ==========================================
echo   Phoenix v1.3 Tag Repair
echo ==========================================
echo.
echo This repairs a local v1.3 tag that was created before the v1.3 implementation files were committed.
echo It will:
echo   1. run local verification
echo   2. commit the v1.3 implementation files
echo   3. move the local v1.3 tag to the complete commit
echo.
echo If you already pushed tag v1.3 to a remote, stop here and create a follow-up v1.3.1 instead.
echo.

pause

call :run_python -m py_compile release_gate.py release_v1_1_gate.py model_committee.py model_committee_gui.py model_committee_patch.py phoenix_autopilot.py phoenix_reliability.py phoenix_research.py phoenix_routing.py phoenix_stage_plan.py
if not "%PHOENIX_EXIT_CODE%"=="0" goto :fail

call :run_python -m unittest tests.test_model_committee_patch tests.test_phoenix_autopilot tests.test_phoenix_reliability tests.test_phoenix_research tests.test_phoenix_routing tests.test_phoenix_stage_plan
if not "%PHOENIX_EXIT_CODE%"=="0" goto :fail

git add -- README.md ROADMAP.md VERSION_LOG.md release_gate.py model_committee_gui.py model_committee_patch.py tests/test_model_committee_patch.py docs/releases/v1.3-draft.md docs/verification/v1.3-draft.md docs/committee_reviews/v1.3-draft.md docs/releases/v1.3.md docs/verification/v1.3.md docs/committee_reviews/v1.3-final.md run_v1_3_release_gate.bat commit_v1_3_candidate.bat repair_v1_3_release_tag.bat
if not "%ERRORLEVEL%"=="0" (
  set "PHOENIX_EXIT_CODE=%ERRORLEVEL%"
  goto :fail
)

git diff --cached --quiet
if "%ERRORLEVEL%"=="0" (
  echo No staged implementation changes found. The tag will be moved to the current HEAD.
) else (
  git commit -m "feat: include phoenix v1.3 patch manifest layer"
  set "PHOENIX_EXIT_CODE=%ERRORLEVEL%"
  if not "%PHOENIX_EXIT_CODE%"=="0" goto :fail
)

git tag -f -a v1.3 -m "Phoenix v1.3: Release gate accepted"
set "PHOENIX_EXIT_CODE=%ERRORLEVEL%"
if not "%PHOENIX_EXIT_CODE%"=="0" goto :fail

echo.
echo Phoenix v1.3 tag repaired.
echo.
git log --oneline --decorate -3
echo.
git show --stat --oneline --decorate --no-renames v1.3
goto :end

:run_python
if exist "%~dp0venv\Scripts\python.exe" (
  "%~dp0venv\Scripts\python.exe" %*
  set "PHOENIX_EXIT_CODE=%ERRORLEVEL%"
  exit /b
)

if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" %*
  set "PHOENIX_EXIT_CODE=%ERRORLEVEL%"
  exit /b
)

where py >nul 2>nul
if %ERRORLEVEL%==0 (
  py -3 %*
  set "PHOENIX_EXIT_CODE=%ERRORLEVEL%"
  exit /b
)

where python >nul 2>nul
if %ERRORLEVEL%==0 (
  python %*
  set "PHOENIX_EXIT_CODE=%ERRORLEVEL%"
  exit /b
)

echo Python was not found.
set "PHOENIX_EXIT_CODE=1"
exit /b

:fail
echo.
echo Phoenix v1.3 tag repair failed. Error code: %PHOENIX_EXIT_CODE%

:end
echo.
git status --short
echo.
pause
endlocal
