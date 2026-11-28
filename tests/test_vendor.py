"""The vendored GridStack files are exactly the ones the project was checked with.

Run from the project root:

    python -m unittest discover -s tests -p "test_vendor.py" -v

Portable: only reads three files under live_resource_monitor/static/vendor/gridstack/.
"""

import base64
import hashlib
import pathlib
import unittest

VENDOR = pathlib.Path(__file__).resolve().parent.parent / "live_resource_monitor" / "static" / "vendor" / "gridstack"

# SHA-256 of each file, base64. Changing a vendored file means updating these values on purpose.
EXPECTED = {
    "gridstack-all.js": "4SaQ6OZx11LIAHmTlngw5qS4vPsnh6yF0RAN/3ZUYLQ=",
    "gridstack.min.css": "dO/IIVnF6NKMss69n5Er6dcouwf6g4lqa2L0qEMgcSY=",
    "LICENSE": "KNKKbgtcbryodZsWKmRMMc6iiqtZEGDA2Vx3N9hFZ2Q=",
}


class VendorFilesTest(unittest.TestCase):
    def test_each_vendored_file_has_its_expected_sha256(self):
        for name, expected in EXPECTED.items():
            with self.subTest(name=name):
                digest = hashlib.sha256((VENDOR / name).read_bytes()).digest()
                self.assertEqual(base64.b64encode(digest).decode("ascii"), expected)

    def test_no_other_files_are_vendored_here(self):
        self.assertEqual(sorted(path.name for path in VENDOR.iterdir()), sorted(EXPECTED))


if __name__ == "__main__":
    unittest.main()
