@echo off
setlocal

cd /d "%~dp0"

where py >nul 2>nul
if %ERRORLEVEL%==0 (
  py model_committee_gui.py
  goto :done
)

where python >nul 2>nul
if %ERRORLEVEL%==0 (
  python model_committee_gui.py
  goto :done
)

echo Python was not found. Please install Python or add it to PATH.

:done
if not "%ERRORLEVEL%"=="0" (
  echo.
  echo Model Committee failed to start. Error code: %ERRORLEVEL%
  pause
)

endlocal
