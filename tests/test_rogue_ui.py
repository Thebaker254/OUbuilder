"""Drives the roguelike page in headless Chromium with a made-up battle: drag and drop, the replay (speed buttons, no skip), the shop.
Skipped when Playwright / Chromium are not installed."""
import glob
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import test_rogue as T
from ou_builder import rogue_battle, rogue_web

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


def chromium():
    hits = glob.glob("/opt/pw-browsers/chromium-*/chrome-linux/chrome")
    return hits[0] if hits else None


@unittest.skipIf(sync_playwright is None, "playwright is not installed")
class Page(unittest.TestCase):
    def test_play_one_round(self):
        app = rogue_web.RogueApp(T.DEX, os.path.join(tempfile.mkdtemp(), "run.json"),
                                 runner=lambda a, b, dex: rogue_battle.fake_fight(a, b), seed=5)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), rogue_web.make_handler(app, "tok", 0))
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        errs = []
        try:
            with sync_playwright() as p:
                try:
                    b = p.chromium.launch(executable_path=chromium()) if chromium() else p.chromium.launch()
                except Exception as ex:
                    self.skipTest(f"no browser: {ex}")
                pg = b.new_page(viewport={"width": 1280, "height": 900})
                pg.on("pageerror", lambda e: errs.append(str(e)))
                pg.goto(f"http://127.0.0.1:{port}/")
                pg.wait_for_selector("text=Choose your first")
                pg.click(".starters .buy >> nth=0")
                pg.wait_for_selector(".battlebar")
                pg.drag_and_drop("#main .zone >> nth=0 >> .chip >> nth=0", ".mon")      # a move onto the Pokemon
                pg.drag_and_drop("#main .zone >> nth=1 >> .chip >> nth=0", ".mon")      # an item onto the Pokemon
                time.sleep(0.4)
                self.assertEqual(len(app.run.team[0]["moves"]), 2)
                self.assertEqual(len(app.run.team[0]["items"]), 1)
                pg.drag_and_drop(".mon .chip.held", ".sell")                             # sell the item off the Pokemon
                time.sleep(0.4)
                self.assertEqual(len(app.run.team[0]["items"]), 0)
                money = app.run.money
                pg.click(".go")
                pg.wait_for_selector(".rlog", timeout=10000)
                self.assertEqual(pg.locator("button", has_text="kip").count(), 0)        # no way to jump to the end
                self.assertEqual(pg.locator(".sp-btn").all_inner_texts(), ["0.5×", "1×", "2×", "4×"])
                self.assertEqual(pg.locator("text=Continue").count(), 0)                # not finished yet
                pg.click(".sp-btn >> nth=3")
                pg.wait_for_selector("text=Continue", timeout=15000)
                pg.click("text=Continue")
                pg.wait_for_selector("text=Shop")
                time.sleep(0.4)
                self.assertEqual(app.run.battles, 1)
                self.assertEqual(app.run.money, money + 4)
                self.assertGreaterEqual(pg.locator(".buy").count(), 6)                   # 2+ of each kind in the shop
                b.close()
        finally:
            httpd.shutdown()
        self.assertEqual(errs, [])


if __name__ == "__main__":
    unittest.main()
