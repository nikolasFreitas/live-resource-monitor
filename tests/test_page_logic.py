"""The page's marked pure regions, run in node, and the markers of the limits region.

tests/page_logic.test.js runs the regions of live_resource_monitor/static/index.html that sit between the markers
`// ---- <name> BEGIN` and `// ---- <name> END`, in a vm context, with node's built-in test runner. PageLogicTest runs
that file and needs node: without node it is skipped. PageLogicMarkerTest checks the markers of the limits region in
the page and needs nothing. Run from the project root:

    python -m unittest discover -s tests -p "test_page_logic.py" -v
"""

import pathlib
import shutil
import subprocess
import unittest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
PAGE = ROOT / "live_resource_monitor" / "static" / "index.html"
LIMITS_BEGIN = "// ---- limits pure BEGIN"
LIMITS_END = "// ---- limits pure END"


@unittest.skipUnless(shutil.which("node"), "needs node")
class PageLogicTest(unittest.TestCase):
    def test_the_page_logic_file_passes_in_node(self):
        done = subprocess.run(
            ["node", "--test", "tests/page_logic.test.js"],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        output = done.stdout + done.stderr
        self.assertEqual(done.returncode, 0, output)
        self.assertRegex(output, r"pass [1-9]", output)


class PageLogicMarkerTest(unittest.TestCase):
    """No node needed: the limits region has one BEGIN line and one END line, BEGIN first, and the page makes no
    claim that node checks it."""

    @classmethod
    def setUpClass(cls):
        cls.page = PAGE.read_text(encoding="utf-8")
        cls.lines = cls.page.split("\n")

    def test_the_limits_markers_are_each_present_once(self):
        begins = [number for number, line in enumerate(self.lines) if line.startswith(LIMITS_BEGIN)]
        ends = [number for number, line in enumerate(self.lines) if line.startswith(LIMITS_END)]
        self.assertEqual(len(begins), 1, "lines starting with " + LIMITS_BEGIN)
        self.assertEqual(len(ends), 1, "lines starting with " + LIMITS_END)
        self.assertLess(begins[0], ends[0])

    def test_the_limits_comment_claims_no_node_check(self):
        self.assertNotIn("unit-checked", self.page)


if __name__ == "__main__":
    unittest.main()
