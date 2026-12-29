# Graphics card learning, bigger network, Foul Play programs (Dec 29, 2026). INSTALLED on the PC Dec 29, 10:55 local (Baker said go). Originals are in before/ (project files).
Baker approved building it (Dec 29). Install only after Baker says training is stopped and START_UI is closed. It replaces small-fixes/ (those three fixes are inside).
1. Get write access to the app folder, stage the PC's current files again: rival.py, webui.py, foulplay.py, botserver.py, web/index.html, web/rival_rates.js, web/rival_board.html, node/rival/rate.js, tests/test_rival.py, data/rival_settings.json, runs/rival/status.json.
2. `apply_gpu_build.py <folder> --check`, then without --check (needs gpu_build.json beside it). It writes nothing if any expected text is missing or a run is on. Run test_rival.py, test_rival_gpu.py, test_rivalrate.py, then commit the files.
3. Everything is chosen on the Rival bot card, Learning settings. After the install learning uses the graphics card by itself; Network size and the Foul Play programs stay off until picked.

What is in it
- ou_builder/rival_gpu.py: the learning step in PyTorch, same minibatches, loss and Adam as the numpy one. Any graphics card error: the net is untouched, that step and the rest of the run go on in numpy. With the card, one more self-play program starts (no thread kept back for learning).
- Network size "Bigger" (1024/256, 2.3M weights): widened from the current net, plays the same at first, copy kept in runs/rival/before_big, button to go back. Its learning rate is scaled by (256/1024)^0.75: at the full rate it moved 3x too far a step (KL 0.010 against 0.004).
- fp_workers: that many self-play programs play only Foul Play; the others never do.
- Foul Play: a crash inside its engine (PanicException) no longer kills the bot helper.

Checked: numpy vs PyTorch on 9,697 real decisions differ by 0.07% (normal) and 0.4% (big) of the movement. PyTorch ran on a processor here, NOT on a graphics card: its speed on the RTX 3060 Ti is still unmeasured.
Foul Play, 4 programs, 3 rounds of 75 s: random 2% share 23.1 games/s, 0.50 FP games/s; one program only FP 24.0, 0.54; no FP 32.9.

Trial: 30 real learning steps (about 9,000 games) with the big net, graphics card failure forced at step 22 (went on in numpy). Afterwards it won 54.9% +-2.0 of 2,000 games at raw odds against step 47,375, the net it started from. The normal net was not trained the same way for comparison, so this shows widening and training do no harm, not that bigger is better.
Baker's goal (Dec 29): work toward about 90% against Foul Play, until there is evidence it hurts play against others. For that, 3 Foul Play programs of 10 is a bit more practice than the 2% share gave (estimate).
