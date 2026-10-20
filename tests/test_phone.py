import os
import tempfile
import unittest

from ou_builder.phone import build


class Phone(unittest.TestCase):
    def test_builds_one_page(self):
        out = os.path.join(tempfile.mkdtemp(), "p.html")
        build(".", out, progress=lambda s: None)
        text = open(out, encoding="utf-8").read()
        self.assertIn("const DATA=", text)
        self.assertIn("function api(", text)
        self.assertNotIn('src="/sprites/${', text)          # icons come from the page itself
        self.assertIn("window.SPRB_OVERRIDE", text)                # and so do the battle sprites
        self.assertIn('id="vrTable"', text)


if __name__ == "__main__":
    unittest.main()
