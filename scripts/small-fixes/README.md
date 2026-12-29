# Small fixes, prepared Dec 29, 2026. NOT on the PC yet.
Install only when Baker has approved it and no training or match is running, with START_UI closed:
1. Stage the PC's current rival.py, rate.js, rival_rates.js, rival_board.html, tests/test_rival.py, data/rival_settings.json, runs/rival/status.json.
2. Run apply_small_fixes.py <folder> --check, then without --check. It writes nothing if any expected text is missing. Run the tests, then commit the files.
Built against copies: rival.py and rate.js from the PC (Dec 28, 22:5x); rival_rates.js, rival_board.html and test_rival.py from project files (the PC may be newer).
- Older copies: _ckpts_to_drop spaces them by age. From the PC's list, 11 of the 20 stuck copies are left after 200 steps, 6 after 475, 3 after 1,600.
- match_games at least 400, bench_games at least 4000 (saved values raised, boxes on the card still work).
- Odds: p = real odds, m = at the match setting; both shown.
