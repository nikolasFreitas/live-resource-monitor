"""The page's marked pure regions, run in node, and the markers of the limits region.

tests/page_logic.test.js runs the regions of live_resource_monitor/static/index.html that sit between the markers
`// ---- <name> BEGIN` and `// ---- <name> END`, in a vm context, with node's built-in test runner. PageLogicTest runs
that file and needs node: without node it is skipped. PageLogicMarkerTest checks the markers of the limits region in
the page and needs nothing. StopControlsTest reads the stop button, its dialog, the stopped notice and the POST /stop
request from the page text. Run from the project root:

    python -m pytest tests/test_page_logic.py -v
"""

import pathlib
import re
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


def start_tag(page, element_id):
    """The opening tag of the element with this id (its text, from < to >)."""
    found = re.search(r"<[a-zA-Z][^>]*\sid=\"%s\"[^>]*>" % re.escape(element_id), page)
    if found is None:
        raise AssertionError("no element with id " + element_id)
    return found.group(0)


def attributes(tag):
    """The attribute names of a start tag, and their values (None for a bare name such as hidden)."""
    return {name: value for name, value in re.findall(r"\s([\w-]+)(?:=\"([^\"]*)\")?", tag)}


def section(page, start, end):
    """The page text between the first match of start and the next match of end (both excluded). Fails when either is
    missing, so a renamed or removed function is reported rather than passing."""
    found = re.search(start + r"(.*?)" + end, page, re.S)
    if found is None:
        raise AssertionError("no text from " + start + " to " + end)
    return found.group(1)


class StopControlsTest(unittest.TestCase):
    """No node needed: the stop button, its dialog, the stopped notice and its link, and the POST to /stop, read from
    the page text."""

    @classmethod
    def setUpClass(cls):
        cls.page = PAGE.read_text(encoding="utf-8")

    def test_the_stop_button_is_in_the_markup_and_starts_hidden(self):
        tag = start_tag(self.page, "stopBtn")
        self.assertTrue(tag.startswith("<button"), tag)
        self.assertIn("hidden", attributes(tag), tag)

    def test_the_stop_dialog_is_a_dialog_element(self):
        self.assertTrue(start_tag(self.page, "stopDlg").startswith("<dialog"))

    def test_the_stopped_notice_sits_in_a_live_region_that_stays_in_the_page(self):
        # the region is always present and never hidden; showing the notice un-hides its paragraph
        live = start_tag(self.page, "stoppedLive")
        self.assertEqual(attributes(live).get("role"), "status", live)
        self.assertNotIn("hidden", attributes(live), live)
        region = section(self.page, r"<div\b[^>]*\sid=\"stoppedLive\"[^>]*>", r"</div>")
        note = start_tag(region, "stoppedNote")
        self.assertIn("hidden", attributes(note), note)
        self.assertNotIn("role", attributes(note), note)
        self.assertIn("The monitor has stopped.", region)

    def test_the_start_link_points_at_the_start_scheme_exactly(self):
        found = re.search(r"<a\b[^>]*\sid=\"startLink\"[^>]*>", self.page)
        self.assertIsNotNone(found, "no <a> with id startLink")
        self.assertEqual(attributes(found.group(0)).get("href"), "live-resource-monitor:start")

    def test_the_start_link_sits_in_a_span_hidden_until_the_page_may_stop_the_monitor(self):
        found = re.search(r"(<span\b[^>]*\sid=\"startPart\"[^>]*>)(.*?)</span>", self.page, re.S)
        self.assertIsNotNone(found, "no <span> with id startPart")
        self.assertIn("hidden", attributes(found.group(1)))
        self.assertIn('id="startLink"', found.group(2))

    def test_the_stop_request_is_a_post_to_stop(self):
        self.assertRegex(self.page, r"fetch\(\s*'/stop'\s*,\s*\{\s*method:\s*'POST'")

    def test_the_socket_close_sets_the_stopped_state(self):
        body = section(self.page, r"ws\.onclose = function \(ev\) \{", r"ws\.onerror")
        self.assertRegex(body, r"S\.stopped\s*=\s*stoppedAfterClose\(", "the onclose handler no longer sets S.stopped")

    def test_hello_sets_whether_the_page_may_stop(self):
        body = section(self.page, r"if \(msg\.type === 'hello'\) \{", r"\} else if \(msg\.type === 'history'\)")
        self.assertRegex(body, r"setCanStop\(\s*msg\.can_stop\s*===\s*true\s*\)", "hello no longer calls setCanStop")

    def test_set_can_stop_hides_the_stop_button_unless_the_page_may_stop(self):
        body = section(self.page, r"function setCanStop\(on\) \{", r"\n\}\n")
        self.assertRegex(body, r"E\.stopBtn\.hidden\s*=\s*!on\s*;", "setCanStop no longer hides the stop button")

    def test_refresh_status_hides_the_notice_unless_stopped(self):
        body = section(self.page, r"function refreshStatus\(\) \{", r"\n\}\n")
        self.assertRegex(body, r"E\.stoppedNote\.hidden\s*=\s*st\s*!==\s*'Stopped'\s*;")

    def test_refresh_status_hides_the_start_link_unless_the_page_may_stop(self):
        body = section(self.page, r"function refreshStatus\(\) \{", r"\n\}\n")
        self.assertRegex(body, r"E\.startPart\.hidden\s*=\s*!S\.canStop\s*;")

    def test_refresh_status_disables_stop_until_connected(self):
        body = section(self.page, r"function refreshStatus\(\) \{", r"\n\}\n")
        self.assertRegex(body, r"E\.stopBtn\.disabled\s*=\s*!S\.connected\s*;")

    def test_a_failed_stop_decides_by_the_socket_state_before_any_error_shows(self):
        body = section(self.page, r"function onStopFailed\(\) \{", r"\n\}\n")
        self.assertRegex(
            body,
            r"if \(\s*stopFailureAction\(\s*S\.connected\s*\)\s*===\s*'close'\s*\)\s*\{\s*E\.stopDlg\.close\(\)",
            "onStopFailed no longer closes the dialog for a closed socket",
        )
        self.assertRegex(body, r"return;\s*\}\s*S\.stopAsked\s*=\s*false;", "the error must follow the close branch")

    def test_both_failed_stop_replies_go_through_that_decision(self):
        body = section(self.page, r"function onStopYes\(\) \{", r"\n\}\n")
        self.assertEqual(len(re.findall(r"onStopFailed\(\s*\)", body)), 2, "the refused and the failed reply")

    def test_the_stop_is_asked_before_the_request_is_sent(self):
        body = section(self.page, r"function onStopYes\(\) \{", r"\n\}\n")
        asked = re.search(r"S\.stopAsked\s*=\s*true\s*;", body)
        request = re.search(r"\bfetch\(", body)
        self.assertIsNotNone(asked, "onStopYes no longer sets S.stopAsked = true;")
        self.assertIsNotNone(request, "onStopYes no longer calls fetch")
        self.assertLess(asked.start(), request.start(), "S.stopAsked must be set before the fetch call")


if __name__ == "__main__":
    unittest.main()
