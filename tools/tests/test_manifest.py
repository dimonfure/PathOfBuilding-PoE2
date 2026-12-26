"""Manifest generator and validator checks for the Russian fork updater."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class ManifestForkTests(unittest.TestCase):
    def test_validate_current_manifest(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "validate_manifest.py")],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)

    def test_generator_keeps_fork_branch_and_required_files(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "update_manifest.py"), "--quiet"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        updated = (ROOT / "manifest-updated.xml").read_text(encoding="utf-8")
        self.assertIn('branch="ru-mod"', updated)
        self.assertIn('platform="win32"', updated)
        self.assertRegex(updated, r'number="\d+\.\d+\.\d+(?:\.\d+)?"')
        self.assertIn("dimonfure/RuPathOfBuilding-PoE2/{branch}/", updated)
        self.assertNotIn("PathOfBuildingCommunity/PathOfBuilding-PoE2", updated)
        for name in (
            "L10n/guide_translation_instructions.txt",
            "Classes/GuidesTab.lua",
            "Modules/GuideSync.lua",
            "L10n/ru.lua",
        ):
            self.assertIn(f'name="{name}"', updated)
        self.assertNotIn('name="Update/', updated)
        (ROOT / "manifest-updated.xml").unlink(missing_ok=True)

    def test_updater_temp_files_stay_excluded(self) -> None:
        leftover_dir = ROOT / "src" / "Update"
        leftover_dir.mkdir(exist_ok=True)
        leftover = leftover_dir / "changelog.txt"
        leftover.write_text("temp\n", encoding="utf-8")
        src_changelog = ROOT / "src" / "changelog.txt"
        created_changelog = not src_changelog.exists()
        if created_changelog:
            src_changelog.write_text("temp\n", encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, str(ROOT / "update_manifest.py"), "--quiet"],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            updated = (ROOT / "manifest-updated.xml").read_text(encoding="utf-8")
            self.assertNotIn("Update/changelog.txt", updated)
            self.assertNotIn('name="Update/', updated)
        finally:
            leftover.unlink(missing_ok=True)
            try:
                leftover_dir.rmdir()
            except OSError:
                pass
            if created_changelog:
                src_changelog.unlink(missing_ok=True)
            (ROOT / "manifest-updated.xml").unlink(missing_ok=True)

    def test_four_part_version_is_accepted(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "update_manifest.py"),
                "--quiet",
                "--set-version",
                "0.28.1.2",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        updated = (ROOT / "manifest-updated.xml").read_text(encoding="utf-8")
        self.assertIn('number="0.28.1.2"', updated)
        (ROOT / "manifest-updated.xml").unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
