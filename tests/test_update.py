"""
Smoke tests for tools.skill_generator.update — pure helpers only.

Covers:
  - _bump_version: extracts the current version and returns (old, new+1) for
    well-formed frontmatter, missing version line, and version = 1 (edge case).
  - _map_files_to_features: maps a list of changed filenames to existing skill
    folders by basename match, skipping unmatched files and absent skills dirs.
  - _domain_from_skill: reconstructs a minimal domain dict from an existing
    SKILL.md, pulling class names, xml/sql/sh file references, and feature id.

All tests use stdlib only (tempfile, pathlib, unittest).
No git subprocess calls, no crawl, no prompt emission.
"""
import tempfile
import unittest
from pathlib import Path

from tools.skill_generator.update import (
    _bump_version,
    _domain_from_skill,
    _map_files_to_features,
)


# ---------------------------------------------------------------------------
# _bump_version
# ---------------------------------------------------------------------------

class TestBumpVersion(unittest.TestCase):
    def test_standard_version_field(self):
        md = "version: 3\nlast_updated: 2025-01-01\n"
        old, new = _bump_version(md)
        self.assertEqual(old, 3)
        self.assertEqual(new, 4)

    def test_version_1_increments_to_2(self):
        md = "version: 1\n"
        old, new = _bump_version(md)
        self.assertEqual(old, 1)
        self.assertEqual(new, 2)

    def test_missing_version_defaults_to_1(self):
        md = "last_updated: 2025-01-01\n# No version line here\n"
        old, new = _bump_version(md)
        self.assertEqual(old, 1)
        self.assertEqual(new, 2)

    def test_version_in_yaml_frontmatter_block(self):
        md = "---\nfeature_id: foo\nversion: 7\n---\n# Body\n"
        old, new = _bump_version(md)
        self.assertEqual(old, 7)
        self.assertEqual(new, 8)

    def test_version_field_not_confused_by_inline_number(self):
        # Ensure a number inside a prose line doesn't trick the regex.
        md = "Some prose with 42 in it.\nversion: 5\n"
        old, new = _bump_version(md)
        self.assertEqual(old, 5)
        self.assertEqual(new, 6)

    def test_empty_string_defaults_to_1(self):
        old, new = _bump_version("")
        self.assertEqual(old, 1)
        self.assertEqual(new, 2)


# ---------------------------------------------------------------------------
# _map_files_to_features
# ---------------------------------------------------------------------------

_SKILL_MD_WITH_FILES = """\
feature_id: file-delivery
version: 2

## Entry Points
FileDeliveryService.java, FileDeliveryController.java

## Config
app.file-delivery.*

## SQL
file_delivery.sql
"""

_SKILL_MD_INVOICE = """\
feature_id: invoice-compare
version: 1

## Entry Points
InvoiceCompareFacade.java

## XML
invoice-compare-beans.xml
"""


class TestMapFilesToFeatures(unittest.TestCase):
    def _make_skills_dir(self, tmpdir: str) -> Path:
        skills = Path(tmpdir) / "skills"
        fd = skills / "file-delivery"
        fd.mkdir(parents=True)
        (fd / "SKILL.md").write_text(_SKILL_MD_WITH_FILES, encoding="utf-8")
        ic = skills / "invoice-compare"
        ic.mkdir(parents=True)
        (ic / "SKILL.md").write_text(_SKILL_MD_INVOICE, encoding="utf-8")
        return skills

    def test_known_java_file_maps_to_feature(self):
        with tempfile.TemporaryDirectory() as td:
            skills = self._make_skills_dir(td)
            result = _map_files_to_features(
                ["src/main/java/FileDeliveryService.java"], skills
            )
            self.assertIn("file-delivery", result)
            self.assertIn("src/main/java/FileDeliveryService.java",
                          result["file-delivery"])

    def test_xml_file_maps_to_feature(self):
        with tempfile.TemporaryDirectory() as td:
            skills = self._make_skills_dir(td)
            result = _map_files_to_features(["conf/invoice-compare-beans.xml"], skills)
            self.assertIn("invoice-compare", result)

    def test_sql_file_maps_to_feature(self):
        with tempfile.TemporaryDirectory() as td:
            skills = self._make_skills_dir(td)
            result = _map_files_to_features(["db/file_delivery.sql"], skills)
            self.assertIn("file-delivery", result)

    def test_unmatched_file_not_in_result(self):
        with tempfile.TemporaryDirectory() as td:
            skills = self._make_skills_dir(td)
            result = _map_files_to_features(["src/Unknown.java"], skills)
            self.assertNotIn("src/Unknown.java", result)
            # Result should be empty — no feature claims Unknown.java
            self.assertEqual(result, {})

    def test_multiple_files_same_feature(self):
        with tempfile.TemporaryDirectory() as td:
            skills = self._make_skills_dir(td)
            result = _map_files_to_features(
                [
                    "src/FileDeliveryService.java",
                    "src/FileDeliveryController.java",
                ],
                skills,
            )
            self.assertEqual(len(result["file-delivery"]), 2)

    def test_file_matches_multiple_features_appears_in_both(self):
        """A basename shared by two features is legitimately claimed by both."""
        with tempfile.TemporaryDirectory() as td:
            skills = self._make_skills_dir(td)
            # Add a third skill that also references FileDeliveryService.java
            extra = skills / "extra-feature"
            extra.mkdir()
            (extra / "SKILL.md").write_text(
                "feature_id: extra\nFileDeliveryService.java\n", encoding="utf-8"
            )
            result = _map_files_to_features(
                ["src/FileDeliveryService.java"], skills
            )
            self.assertIn("file-delivery", result)
            self.assertIn("extra-feature", result)

    def test_absent_skills_dir_returns_empty(self):
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "no-such-skills"
            result = _map_files_to_features(["Foo.java"], missing)
            self.assertEqual(result, {})

    def test_empty_changed_list_returns_empty(self):
        with tempfile.TemporaryDirectory() as td:
            skills = self._make_skills_dir(td)
            result = _map_files_to_features([], skills)
            self.assertEqual(result, {})


# ---------------------------------------------------------------------------
# _domain_from_skill
# ---------------------------------------------------------------------------

_RICH_SKILL_MD = """\
feature_id: payment-method-determination
version: 4

## Entry Points
PaymentMethodService.java calls determineMethod().
PaymentGatewayAdapter.java wraps gateway calls.

## XML Config
payment-beans.xml wires the spring context.

## SQL
payment_method.sql

## Shell
run_payment_job.sh
"""


class TestDomainFromSkill(unittest.TestCase):
    def test_feature_id_in_result(self):
        d = _domain_from_skill(_RICH_SKILL_MD, "payment-method-determination")
        self.assertEqual(d["id"], "payment-method-determination")
        self.assertEqual(d["name"], "payment-method-determination")

    def test_java_class_names_extracted(self):
        d = _domain_from_skill(_RICH_SKILL_MD, "payment-method-determination")
        self.assertIn("PaymentMethodService", d["classes"])
        self.assertIn("PaymentGatewayAdapter", d["classes"])

    def test_xml_sources_extracted(self):
        d = _domain_from_skill(_RICH_SKILL_MD, "payment-method-determination")
        xml_names = [entry.split(":")[0] for entry in d["xmlSources"]]
        self.assertIn("payment-beans.xml", xml_names)

    def test_sql_sources_extracted(self):
        d = _domain_from_skill(_RICH_SKILL_MD, "payment-method-determination")
        sql_names = [entry.split(":")[0] for entry in d["sqlSources"]]
        self.assertIn("payment_method.sql", sql_names)

    def test_shell_sources_extracted(self):
        d = _domain_from_skill(_RICH_SKILL_MD, "payment-method-determination")
        sh_names = [entry.split(":")[0] for entry in d["shellSources"]]
        self.assertIn("run_payment_job.sh", sh_names)

    def test_description_is_empty_string(self):
        d = _domain_from_skill(_RICH_SKILL_MD, "payment-method-determination")
        self.assertEqual(d["description"], "")

    def test_no_java_no_classes(self):
        md = "feature_id: empty-feature\nversion: 1\n## Notes\nnone found\n"
        d = _domain_from_skill(md, "empty-feature")
        self.assertEqual(d["classes"], [])

    def test_duplicate_class_names_deduplicated(self):
        md = (
            "PaymentMethodService.java\n"
            "PaymentMethodService.java\n"
            "PaymentMethodService.java\n"
        )
        d = _domain_from_skill(md, "dedupe-test")
        count = d["classes"].count("PaymentMethodService")
        self.assertEqual(count, 1, "duplicate class names should be deduplicated via set()")

    def test_lowercase_java_filename_not_captured_as_class(self):
        # Class names must start with uppercase per the regex \b([A-Z][A-Za-z0-9]+)\.java\b
        md = "helper.java does some utility work\n"
        d = _domain_from_skill(md, "lower-test")
        self.assertNotIn("helper", d["classes"])


if __name__ == "__main__":
    unittest.main()
