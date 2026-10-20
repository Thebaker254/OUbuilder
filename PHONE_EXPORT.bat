@echo off
rem Double-click to refresh the phone copy of the Pokemon Info tab: writes runs\pokemon_info.html
cd /d "%~dp0"
title Pokemon Info for the phone
python -m ou_builder phone
echo.
echo Done. Copy runs\pokemon_info.html to your phone, or ask Claude to update the hosted page.
pause
