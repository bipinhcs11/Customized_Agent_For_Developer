"""
Smoke tests for tools.skill_generator.update — the Phase 2 incremental updater.

Covers the pure and tempdir-based helpers that contain no subprocess or git
dependencies, since those are the parts most likely to regress silently:

  - _bump_version: extracts the existing version from a SKILL.md and returns
    (old, new). The fallback when version is absent must not crash.
  - _resolve_skills_dir: prefers .github/skills over skills/ and returns None
    when neither exists.
  - _domain_from_skill: reconstructs a minimal domain dict from SKILL.md text
    so the updater can re-crawl only the relevant classes.
  - _map_files_to_features: maps a list of changed file paths to the feature
    whose SKILL.md mentions those filenames.

No network calls, no git subprocess calls, stdlib + tempfile only.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.skill_generator.update import (
    _bump_version,
    _domain_from_skill,
    _map_files_to_features,
    _resolve_skills_dir,
)


class TestBumpVersion(unittest.TestCase):
    def test_normal_version_increments(self):
        md = "---\nskill: foo\nversion: 5\nlast_updated: 2026-01-01\n---\n"
        old, new = _bump_version(md)
        self.assertEqual(old, 5)
        self.assertEqual(new, 6)

    def test_version_1_increments_to_2(self):
        md = "---\nversion: 1\n---\n"
        old, new = _bump_version(md)
        self.assertEqual(old, 1)
        self.assertEqual(new, 2)

    def test_no_version_field_defaults_to_1_2(self):
        # SKILL.md that somehow lacks a version field must not crash.
        md = "---\nskill: foo\n---\n"
        old, new = _bump_version(md)
        self.assertEqual(old, 1)
        self.assertEqual(new, 2)

    def test_version_mid_frontmatter(self):
        # version: appears after other fields — MULTILINE flag must find it.
        md = "---\nskill: bar\ndomain: payments\nversion: 12\nstatus: active\n---\n"
        old, new = _bump_version(md)
        self.assertEqual(old, 12)
        self.assertEqual(new, 13)

    def test_version_field_not_confused_with_prose(self):
        # 'version' in body prose must not be picked up.
        md = "---\nversion: 3\n---\nThis is version 999 of the feature.\n"
        old, new = _bump_version(md)
        self.assertEqual(old, 3)
        self.assertEqual(new, 4)

    def test_returns_tuple(self):
        old, new = _bump_version("version: 7\n")
        self.assertIsInstance(old, int)
        self.assertIsInstance(new, int)
        self.assertEqual(new, old + 1)


class TestResolveSkillsDir(unittest.TestCase):
    def test_github_skills_preferred(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            gh = repo / ".github" / "skills"
            gh.mkdir(parents=True)
            plain = repo / "skills"
            plain.mkdir()
            result = _resolve_skills_dir(repo)
            self.assertEqual(result, gh)

    def test_falls_back_to_skills(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            plain = repo / "skills"
            plain.mkdir()
            result = _resolve_skills_dir(repo)
            self.assertEqual(result, plain)

    def test_returns_none_when_neither_exists(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            result = _resolve_skills_dir(repo)
            self.assertIsNone(result)


class TestDomainFromSkill(unittest.TestCase):
    _SAMPLE_SKILL = """\
---
skill: File Delivery
domain: file-delivery
version: 3
---
## Key Classes & Files
| File | Type |
|------|------|
| FileDeliveryService.java | Service |
| FileDeliveryController.java | Controller |
| FileDeliveryRepository.java | Repository |

## Data Flow
See delivery-config.xml and batch-job.sql for schema.
"""

    def test_feature_id_preserved(self):
        d = _domain_from_skill(self._SAMPLE_SKILL, "file-delivery")
        self.assertEqual(d["id"], "file-delivery")
        self.assertEqual(d["name"], "file-delivery")

    def test_java_class_names_extracted(self):
        d = _domain_from_skill(self._SAMPLE_SKILL, "file-delivery")
        self.assertIn("FileDeliveryService", d["classes"])
        self.assertIn("FileDeliveryController", d["classes"])
        self.assertIn("FileDeliveryRepository", d["classes"])

    def test_xml_sources_extracted(self):
        d = _domain_from_skill(self._SAMPLE_SKILL, "file-delivery")
        xml_files = [x.split(":")[0] for x in d["xmlSources"]]
        self.assertIn("delivery-config.xml", xml_files)

    def test_sql_sources_extracted(self):
        d = _domain_from_skill(self._SAMPLE_SKILL, "file-delivery")
        sql_files = [x.split(":")[0] for x in d["sqlSources"]]
        self.assertIn("batch-job.sql", sql_files)

    def test_empty_skill_md_does_not_crash(self):
        d = _domain_from_skill("", "unknown")
        self.assertEqual(d["id"], "unknown")
        self.assertEqual(d["classes"], [])
        self.assertEqual(d["xmlSources"], [])

    def test_no_java_files_in_skill_gives_empty_classes(self):
        md = "---\nskill: Pure-XML Feature\n---\n## Key Classes & Files\nnone found\n"
        d = _domain_from_skill(md, "xml-feature")
        self.assertEqual(d["classes"], [])

    def test_description_is_empty_string(self):
        d = _domain_from_skill(self._SAMPLE_SKILL, "file-delivery")
        self.assertEqual(d["description"], "")


class TestMapFilesToFeatures(unittest.TestCase):
    _SKILL_A = """\
---
skill: File Delivery
---
## Key Classes & Files
FileDeliveryService.java, FileDeliveryRepository.java
"""
    _SKILL_B = """\
---
skill: Invoice Compare
---
## Key Classes & Files
InvoiceCompareService.java, InvoiceCompareController.java
"""

    def _make_skills_dir(self, tmpdir: str) -> Path:
        skills = Path(tmpdir) / "skills"
        for feature, text in [("file-delivery", self._SKILL_A),
                               ("invoice-compare", self._SKILL_B)]:
            d = skills / feature
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(text, encoding="utf-8")
        return skills

    def test_java_file_mapped_to_correct_feature(self):
        with tempfile.TemporaryDirectory() as td:
            skills = self._make_skills_dir(td)
            result = _map_files_to_features(
                ["src/main/java/FileDeliveryService.java"], skills
            )
            self.assertIn("file-delivery", result)
            self.assertNotIn("invoice-compare", result)

    def test_unrelated_file_not_mapped(self):
        with tempfile.TemporaryDirectory() as td:
            skills = self._make_skills_dir(td)
            result = _map_files_to_features(["src/Unknown.java"], skills)
            self.assertEqual(result, {})

    def test_multiple_files_same_feature(self):
        with tempfile.TemporaryDirectory() as td:
            skills = self._make_skills_dir(td)
            result = _map_files_to_features(
                [
                    "src/FileDeliveryService.java",
                    "src/FileDeliveryRepository.java",
                ],
                skills,
            )
            self.assertIn("file-delivery", result)
            self.assertEqual(len(result["file-delivery"]), 2)

    def test_files_across_two_features(self):
        with tempfile.TemporaryDirectory() as td:
            skills = self._make_skills_dir(td)
            result = _map_files_to_features(
                [
                    "src/FileDeliveryService.java",
                    "src/InvoiceCompareController.java",
                ],
                skills,
            )
            self.assertIn("file-delivery", result)
            self.assertIn("invoice-compare", result)

    def test_no_skills_dir_returns_empty(self):
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "nonexistent"
            result = _map_files_to_features(["src/Foo.java"], missing)
            self.assertEqual(result, {})

    def test_empty_changed_list_returns_empty(self):
        with tempfile.TemporaryDirectory() as td:
            skills = self._make_skills_dir(td)
            result = _map_files_to_features([], skills)
            self.assertEqual(result, {})


if __name__ == "__main__":
    unittest.main()
