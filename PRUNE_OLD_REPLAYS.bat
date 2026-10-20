@echo off
rem Double-click to move every replay in replays_pro uploaded before the date in data\replay_cutoff.txt into
rem replays_pro_before_<date> (nothing is deleted; delete that folder yourself if you want them gone).
cd /d "%~dp0"
title Move old replays out
python -m ou_builder prune-replays
echo.
pause
