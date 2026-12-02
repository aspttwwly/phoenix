@echo off
setlocal
title Phoenix - Research Studio (Restart)
cd /d "%~dp0"
call "%~dp0start_phoenix.bat" --studio --restart %*
exit /b %ERRORLEVEL%
