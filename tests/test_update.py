"""
Smoke tests for tools.skill_generator.update (Phase-2 updater).

Covers:
  - _bump_version — reads `version:` frontmatter, defaults to 1
  - _resolve_skills_dir — prefers .github/skills, falls back to skills/, else None
  - _domain_from_skill — rebuilds a minimal domain dict from SKILL.md text
  - _map_files_to_features — maps changed files to features by basename
  - _git_changed_files — diff between commits, and the status fallback
  - ingest_responses — version/date forcing, missing skill/response/empty
      handling, and the validation gate (a real reference skill passes,
      garbage is rejected and NOT written)

Stdlib only (tempfile, subprocess, unittest). No network.
"""
import re
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from datetime import date
from io import StringIO
from pathlib import Path

from tools.skill_generator.update import (
    _bump_version,
    _domain_from_skill,
    _git_changed_files,
    _map_files_to_features,
    _resolve_skills_dir,
    ingest_responses,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
REFERENCE_SKILL = REPO_ROOT / "skills" / "file-delivery" / "SKILL.md"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


class BumpVersionTests(unittest.TestCase):
    def test_reads_existing_version(self):
        self.assertEqual(_bump_version("---\nversion: 3\n---\n"), (3, 4))

    def test_defaults_to_one_when_missing(self):
        self.assertEqual(_bump_version("no frontmatter"), (1, 2))


class ResolveSkillsDirTests(unittest.TestCase):
    def test_prefers_github_skills_then_skills_then_none(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertIsNone(_resolve_skills_dir(root))
            (root / "skills").mkdir()
            self.assertEqual(_resolve_skills_dir(root), root / "skills")
            (root / ".github" / "skills").mkdir(parents=True)
            self.assertEqual(_resolve_skills_dir(root), root / ".github" / "skills")


class DomainFromSkillTests(unittest.TestCase):
    def test_extracts_classes_and_sources(self):
        md = ("See `OrderService.java` and `OrderDao.java`; wiring in "
              "conf/beans.xml, schema in db/orders.sql, run via bin/run.sh.")
        d = _domain_from_skill(md, "orders")
        self.assertEqual(d["id"], "orders")
        self.assertEqual(set(d["classes"]), {"OrderService", "OrderDao"})
        self.assertEqual(d["xmlSources"], ["conf/beans.xml: from prior skill"])
        self.assertEqual(d["sqlSources"], ["db/orders.sql: from prior skill"])
        self.assertEqual(d["shellSources"], ["bin/run.sh: from prior skill"])


class MapFilesToFeaturesTests(unittest.TestCase):
    def test_maps_by_basename_and_ignores_unclaimed(self):
        with tempfile.TemporaryDirectory() as d:
            skills = Path(d)
            (skills / "orders").mkdir()
            (skills / "orders" / "SKILL.md").write_text(
                "Uses OrderService.java", encoding="utf-8")
            with redirect_stderr(StringIO()):
                result = _map_files_to_features(
                    ["src/a/OrderService.java", "src/Other.java"], skills)
            self.assertEqual(result, {"orders": ["src/a/OrderService.java"]})

    def test_missing_skills_dir_returns_empty(self):
        self.assertEqual(_map_files_to_features(["A.java"], Path("/nonexistent/xyz")), {})


class GitChangedFilesTests(unittest.TestCase):
    def _init(self, root: Path) -> None:
        _git(root, "init", "-q")
        _git(root, "config", "user.email", "t@example.com")
        _git(root, "config", "user.name", "t")
        _git(root, "config", "commit.gpgsign", "false")

    def test_diff_between_commits(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._init(root)
            (root / "A.java").write_text("a", encoding="utf-8")
            _git(root, "add", "."); _git(root, "commit", "-qm", "one")
            (root / "B.java").write_text("b", encoding="utf-8")
            _git(root, "add", "."); _git(root, "commit", "-qm", "two")
            self.assertEqual(_git_changed_files(root), ["B.java"])

    def test_falls_back_to_status_without_base(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._init(root)
            (root / "A.java").write_text("a", encoding="utf-8")
            _git(root, "add", "."); _git(root, "commit", "-qm", "one")
            (root / "C.java").write_text("c", encoding="utf-8")  # untracked; HEAD~1 invalid
            self.assertEqual(_git_changed_files(root), ["C.java"])


class IngestResponsesTests(unittest.TestCase):
    def _setup(self, root: Path, existing: str, response: str | None, feature="f1"):
        sd = root / ".github" / "skills" / feature
        sd.mkdir(parents=True)
        (sd / "SKILL.md").write_text(existing, encoding="utf-8")
        rd = root / ".skill-gen" / ".update-responses"
        rd.mkdir(parents=True)
        if response is not None:
            (rd / f"{feature}.md").write_text(response, encoding="utf-8")
        return sd / "SKILL.md"

    def _run(self, root, **kw):
        with redirect_stderr(StringIO()):
            return ingest_responses(root, **kw)

    def test_no_skills_dir(self):
        with tempfile.TemporaryDirectory() as d:
            res = self._run(d)
            self.assertEqual(res["reason"], "no skills directory")

    def test_forces_version_bump_and_today(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            skill = self._setup(
                root, "---\nversion: 4\n---\nold",
                "---\nversion: 1\nlast_updated: 2000-01-01\n---\nnew body")
            res = self._run(root, validate_schema=False)
            self.assertEqual(res["updated"], [str(skill)])
            text = skill.read_text(encoding="utf-8")
            self.assertIn("version: 5", text)
            self.assertIn(f"last_updated: {date.today().isoformat()}", text)
            self.assertIn("new body", text)

    def test_empty_response_fails_and_keeps_original(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            skill = self._setup(root, "---\nversion: 1\n---\nold", "   \n")
            res = self._run(root, validate_schema=False)
            self.assertEqual(res["failed"][0]["reason"], "empty response")
            self.assertIn("old", skill.read_text(encoding="utf-8"))

    def test_missing_response_and_missing_skill(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._setup(root, "---\nversion: 1\n---\n", None)
            res = self._run(root, feature="f1", validate_schema=False)
            self.assertEqual(res["failed"][0]["reason"], "response missing")
            res = self._run(root, feature="ghost", validate_schema=False)
            self.assertEqual(res["failed"][0]["reason"], "response missing")
            (root / ".skill-gen" / ".update-responses" / "ghost.md").write_text("x")
            res = self._run(root, feature="ghost", validate_schema=False)
            self.assertEqual(res["failed"][0]["reason"], "skill not found")

    def test_validation_gate_rejects_garbage_and_accepts_reference(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            skill = self._setup(root, "---\nversion: 1\n---\nold", "not a skill")
            res = self._run(root)
            self.assertEqual(res["failed"][0]["reason"], "validation failed")
            self.assertIn("old", skill.read_text(encoding="utf-8"))

            good = REFERENCE_SKILL.read_text(encoding="utf-8")
            (root / ".skill-gen" / ".update-responses" / "f1.md").write_text(
                good, encoding="utf-8")
            res = self._run(root)
            self.assertEqual(res["failed"], [])
            self.assertEqual(len(res["updated"]), 1)
            self.assertRegex(skill.read_text(encoding="utf-8"),
                             re.compile(r"^version:\s*2$", re.M))


if __name__ == "__main__":
    unittest.main()
