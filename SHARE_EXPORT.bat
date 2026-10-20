@echo off
rem Double-click to make the two copies of the Pokemon Info tab you can share with friends (nothing from the bots in either):
rem   runs\pokemon_info_share.html  with your tournament replays and their stats built in
rem   runs\pokemon_info_blank.html  with no replays: friends add their own by replay link, player name or file
cd /d "%~dp0"
title Pokemon Info to share
python -m ou_builder phone --public --out runs\pokemon_info_share.html
python -m ou_builder phone --blank --out runs\pokemon_info_blank.html
echo.
echo Done. Send runs\pokemon_info_share.html and/or runs\pokemon_info_blank.html to your friends: they open in any browser.
pause
