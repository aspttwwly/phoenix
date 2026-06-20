@echo off
setlocal

title Phoenix v1.3 Candidate Commit
cd /d "%~dp0"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo.
echo ==========================================
echo   Phoenix v1.3 Candidate Commit
echo ==========================================
echo.
echo This will verify and commit only the v1.3 candidate implementation files.
echo It will not stage committee_config.json, API keys, runtime data, or strategy notes.
echo.

for /f %%T in ('git tag --list v1.3') do set "PHOENIX_V13_TAG=%%T"
if defined PHOENIX_V13_TAG (
  echo Git tag v1.3 already exists.
  echo Run repair_v1_3_release_tag.bat instead, so the tag can be repaired to include the implementation commit.
  set "PHOENIX_EXIT_CODE=1"
  goto :fail
)

call :run_python -m py_compile release_gate.py release_v1_1_gate.py model_committee.py model_committee_gui.py model_committee_patch.py phoenix_autopilot.py phoenix_reliability.py phoenix_research.py phoenix_routing.py phoenix_stage_plan.py
if not "%PHOENIX_EXIT_CODE%"=="0" goto :fail

call :run_python -m unittest tests.test_model_committee_patch tests.test_phoenix_autopilot tests.test_phoenix_reliability tests.test_phoenix_research tests.test_phoenix_routing tests.test_phoenix_stage_plan
if not "%PHOENIX_EXIT_CODE%"=="0" goto :fail

git add -- README.md ROADMAP.md VERSION_LOG.md release_gate.py model_committee_gui.py model_committee_patch.py tests/test_model_committee_patch.py docs/releases/v1.3-draft.md docs/verification/v1.3-draft.md docs/committee_reviews/v1.3-draft.md run_v1_3_release_gate.bat commit_v1_3_candidate.bat
if not "%ERRORLEVEL%"=="0" (
  set "PHOENIX_EXIT_CODE=%ERRORLEVEL%"
  goto :fail
)

git diff --cached --quiet
if "%ERRORLEVEL%"=="0" (
  echo No staged v1.3 candidate changes found.
  set "PHOENIX_EXIT_CODE=0"
  goto :end
)

git commit -m "feat: prepare phoenix v1.3 patch manifest layer"
set "PHOENIX_EXIT_CODE=%ERRORLEVEL%"
if not "%PHOENIX_EXIT_CODE%"=="0" goto :fail

echo.
echo Phoenix v1.3 candidate implementation committed.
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
echo Phoenix v1.3 candidate commit failed. Error code: %PHOENIX_EXIT_CODE%
echo No candidate commit was created unless git reported success above.

:end
echo.
git status --short
echo.
pause
endlocal
