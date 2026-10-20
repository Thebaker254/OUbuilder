@echo off
rem Double-click this file to open the OU Builder control page in your browser.
cd /d "%~dp0"
title OU Builder control page (leave this window open)
rem Settings such as PS_DIR live in .env (copy .env.example to .env and edit it). Python reads .env itself.
if "%PS_DIR%"=="" if exist ".env" for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do if /i "%%A"=="PS_DIR" set "PS_DIR=%%~B"
python -m ou_builder ui
echo.
echo The control page has stopped. If you saw an error above, send it to me.
pause
