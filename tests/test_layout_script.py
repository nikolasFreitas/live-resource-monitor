"""The page's layout code, run in node against the vendored GridStack library.

tests/layout_script_check.js runs the layout section of live_resource_monitor/static/index.html, unchanged, with the
vendored gridstack-all.js and a small DOM stub. It checks what the page reads from the grid (all four values of every
block, also at minimum sizes) and what it stores (only layouts its own check accepts). It needs node: without node
this test is skipped. Run from the project root:

    python -m unittest discover -s tests -p "test_layout_script.py" -v
"""

import html.parser
import pathlib
import re
import shutil
import subprocess
import unittest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
CHECK = HERE / "layout_script_check.js"
PAGE = ROOT / "live_resource_monitor" / "static" / "index.html"
LIBRARY = ROOT / "live_resource_monitor" / "static" / "vendor" / "gridstack" / "gridstack-all.js"


@unittest.skipUnless(shutil.which("node"), "needs node")
class LayoutScriptTest(unittest.TestCase):
    def test_layout_code_reads_all_four_values_and_stores_only_valid_layouts(self):
        done = subprocess.run(
            ["node", str(CHECK), str(PAGE), str(LIBRARY)],
            capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertRegex(done.stdout, r"\d+ of \d+ checks passed")


ANCHOR = '<section class="tblbox" id="tblBox">'   # a place in the markup after the blocks
TILE_LIST = "LAY_TILE_IDS"
PANEL_LIST = "LAY_PANEL_IDS"


class _MarkupBlocks(html.parser.HTMLParser):
    """The tile ids (class "stat" with an id) and the panel classes ("p-...") in the markup."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tiles = []
        self.panels = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        names = (values.get("class") or "").split()
        if "stat" in names and values.get("id"):
            self.tiles.append(values["id"])
        self.panels.extend(name for name in names if name.startswith("p-"))


def _listed(page, list_name):
    match = re.search(r"var " + list_name + r" = \[([^\]]*)\];", page)
    if match is None:
        raise AssertionError("the page does not define " + list_name)
    return re.findall(r"'([^']*)'", match.group(1))


def registry_problems(page):
    """What does not agree between the markup and the layout lists of the page (an empty list when all agree)."""
    blocks = _MarkupBlocks()
    blocks.feed(page)
    problems = []
    for kind, found, list_name in (("tile", blocks.tiles, TILE_LIST), ("panel", blocks.panels, PANEL_LIST)):
        listed = _listed(page, list_name)
        for name in sorted(set(found) - set(listed)):
            problems.append(f"{kind} {name} is in the markup but not in {list_name}")
        for name in sorted(set(listed) - set(found)):
            problems.append(f"{kind} {name} is listed in {list_name} but not in the markup")
        for name in sorted({name for name in found if found.count(name) > 1}):
            problems.append(f"{kind} {name} appears more than once in the markup")
    return problems


class LayoutRegistryTest(unittest.TestCase):
    """No node needed: every tile and panel in the markup is in the layout lists, and every listed one is in the markup."""

    @classmethod
    def setUpClass(cls):
        cls.page = PAGE.read_text(encoding="utf-8")

    def test_the_markup_and_the_layout_lists_agree(self):
        self.assertEqual(registry_problems(self.page), [])

    def test_a_tile_added_to_a_copy_of_the_page_is_reported(self):
        self.assertIn(ANCHOR, self.page)
        copy = self.page.replace(ANCHOR, '<div class="stat" id="tExtra"></div>\n  ' + ANCHOR, 1)
        self.assertIn("tile tExtra is in the markup but not in LAY_TILE_IDS", registry_problems(copy))

    def test_a_panel_added_to_a_copy_of_the_page_is_reported(self):
        self.assertIn(ANCHOR, self.page)
        copy = self.page.replace(ANCHOR, '<section class="panel p-extra"></section>\n  ' + ANCHOR, 1)
        self.assertIn("panel p-extra is in the markup but not in LAY_PANEL_IDS", registry_problems(copy))

    def test_a_tile_missing_from_the_markup_is_reported(self):
        self.assertIn('<div class="stat" id="tRam">', self.page)
        copy = self.page.replace('<div class="stat" id="tRam">', '<div class="stat" id="tRamX">', 1)
        problems = registry_problems(copy)
        self.assertIn("tile tRamX is in the markup but not in LAY_TILE_IDS", problems)
        self.assertIn("tile tRam is listed in LAY_TILE_IDS but not in the markup", problems)


if __name__ == "__main__":
    unittest.main()
