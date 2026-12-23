"""Tests für version.py (Version aus dem Git-Tag)."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import version  # noqa: E402


class TestVersion(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ordner = Path(self.tmp.name) / "repo"
        self.ordner.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                       cwd=self.ordner, check=True, capture_output=True)

    def commit(self):
        self.git("commit", "--allow-empty", "-m", "x")

    def test_lesbare_version(self):
        self.assertEqual(version.aus_describe("1.0.0-1-0-gabc1234\n"), "1.0.0-1")
        self.assertEqual(version.aus_describe("1.0.0-1-3-gabc1234"), "1.0.0-1 (+3 Änderungen, abc1234)")

    def test_aus_repository(self):
        self.assertEqual(version.lesen(self.ordner), "unbekannt")
        self.git("init")
        self.commit()
        self.assertTrue(version.lesen(self.ordner).startswith("ohne Tag ("))
        self.git("tag", "1.0.0-1")
        self.assertEqual(version.lesen(self.ordner), "1.0.0-1")
        self.commit()
        self.assertTrue(version.lesen(self.ordner).startswith("1.0.0-1 (+1 Änderung, "))

    def test_uebergeordnetes_repository_zaehlt_nicht(self):
        self.git("init")
        self.commit()
        self.git("tag", "9.9.9")
        unter = self.ordner / "zip"
        unter.mkdir()
        self.assertEqual(version.lesen(unter), "unbekannt")


if __name__ == "__main__":
    unittest.main()
