import tempfile
import unittest
from pathlib import Path

from scripts.release_notes import release_notes


class ReleaseNotesTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "pyproject.toml").write_text(
            '[project]\nversion = "1.2.3"\n[project.urls]\nRepository = "https://example.com"'
        )
        self.changelog = self.root / "CHANGELOG.md"
        self.heading = "## [1.2.3] - 2026-12-12\n"

    def test_selects_tagged_entry(self):
        self.changelog.write_text(
            "## [Unreleased]\n\n" + self.heading + "[Details](README.md#info)\n## [1.2.2]\nOld"
        )
        self.assertEqual(
            release_notes("v1.2.3", self.root),
            "[Details](https://example.com/blob/v1.2.3/README.md#info)",
        )

    def test_rejects_mismatch_and_invalid_notes(self):
        for tag, text in (
            ("v1.2.4", self.heading + "Changes"),
            ("v1.2.3", "## [Unreleased]\n"),
            ("v1.2.3", self.heading + "\n## [1.2.2]\nOld"),
            ("v1.2.3", (self.heading + "Changes\n") * 2),
        ):
            with self.subTest(tag=tag, text=text), self.assertRaises(ValueError):
                self.changelog.write_text(text)
                release_notes(tag, self.root)
