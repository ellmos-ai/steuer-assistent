"""Vertragstests fuer Metadaten, Governance-Invarianten und Discoverability-Paritaet."""

from __future__ import annotations

import ast
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent


class MetadataDiscoverabilityContractCase(unittest.TestCase):
    def setUp(self) -> None:
        self.readme_en = (ROOT / "README.md").read_text(encoding="utf-8")
        self.readme_de = (ROOT / "README_de.md").read_text(encoding="utf-8")
        self.security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
        self.llms = (ROOT / "llms.txt").read_text(encoding="utf-8")
        self.marketing = (ROOT / "MARKETING-LOG.txt").read_text(encoding="utf-8")
        self.gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.third_party_licenses = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
        self.tests_workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        self.stale_workflow = (ROOT / ".github" / "workflows" / "stale.yml").read_text(encoding="utf-8")
        self.welcome_workflow = (ROOT / ".github" / "workflows" / "welcome.yml").read_text(encoding="utf-8")
        self.dependabot = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
        self.changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.code_of_conduct = (ROOT / "CODE_OF_CONDUCT.md").read_text(encoding="utf-8")
        self.llm_pointer = (ROOT / "llm.txt").read_text(encoding="utf-8")

    def test_quick_navigation_anchors_exist(self) -> None:
        en_anchors = re.findall(r"\[([^\]]+)\]\(#([^\)]+)\)", self.readme_en)
        self.assertGreaterEqual(len(en_anchors), 10)
        for label, anchor in en_anchors:
            pattern = re.compile(r"^#+\s+.*", re.MULTILINE)
            headers = [h.strip("#").strip().lower() for h in pattern.findall(self.readme_en)]
            slugs = [re.sub(r"[^a-z0-9\-_ ]", "", h).strip().replace(" ", "-") for h in headers]
            self.assertIn(anchor, slugs, f"Anchor #{anchor} ({label}) not found in README.md headers: {slugs}")

        de_anchors = re.findall(r"\[([^\]]+)\]\(#([^\)]+)\)", self.readme_de)
        self.assertGreaterEqual(len(de_anchors), 10)
        for label, anchor in de_anchors:
            pattern = re.compile(r"^#+\s+.*", re.MULTILINE)
            headers = [h.strip("#").strip().lower() for h in pattern.findall(self.readme_de)]
            slugs = [
                re.sub(r"[^a-z0-9äöüß\-_ ]", "", h)
                .strip()
                .replace(" ", "-")
                .replace("ä", "a")
                .replace("ö", "o")
                .replace("ü", "u")
                .replace("ß", "ss")
                for h in headers
            ]
            raw_slugs = [re.sub(r"[^a-z0-9äöüß\-_ ]", "", h).strip().replace(" ", "-") for h in headers]
            self.assertTrue(
                anchor in slugs or anchor in raw_slugs,
                f"Anchor #{anchor} ({label}) not found in README_de.md headers: {raw_slugs}",
            )

    def test_governance_invariants_parity(self) -> None:
        expected_invariants = [f"INV-LOCAL-{i:02d}" for i in range(1, 11)]
        for inv in expected_invariants:
            self.assertIn(inv, self.readme_en, f"{inv} missing in README.md")
            self.assertIn(inv, self.readme_de, f"{inv} missing in README_de.md")
            self.assertIn(inv, self.llms, f"{inv} missing in llms.txt")
            self.assertIn(inv, self.third_party_licenses, f"{inv} missing in THIRD_PARTY_LICENSES.md")

    def test_mermaid_sequence_diagrams_present(self) -> None:
        self.assertIn("```mermaid\nsequenceDiagram", self.readme_en)
        self.assertIn("```mermaid\nsequenceDiagram", self.readme_de)
        self.assertIn("autonumber", self.readme_en)
        self.assertIn("autonumber", self.readme_de)

    def test_security_policy_sla_and_contacts(self) -> None:
        self.assertIn("48 hours", self.security)
        self.assertIn("5 business days", self.security)
        self.assertIn("30 calendar days", self.security)
        self.assertIn("security@open-bricks.org", self.security)
        self.assertIn("security@ellmos.ai", self.security)
        self.assertIn("lukas@open-bricks.org", self.security)

    def test_marketing_log_structure(self) -> None:
        self.assertIn("Positionierung & Kernnutzen", self.marketing)
        self.assertIn("Zielgruppen (Personas)", self.marketing)
        self.assertIn("Discoverability & SEO-Keywords", self.marketing)
        self.assertIn("Externe Ökosystem-Vernetzung", self.marketing)

    def test_gitignore_contains_conflict_and_lock_rules(self) -> None:
        self.assertIn("*-conflict-*", self.gitignore)
        self.assertIn("*.sync-conflict-*", self.gitignore)
        self.assertIn("LOCK", self.gitignore)
        self.assertIn(".ruff_cache/", self.gitignore)
        self.assertIn("*conflicted copy*", self.gitignore)
        self.assertIn("*-ASUS*", self.gitignore)
        self.assertIn("*-WORKSTATION*", self.gitignore)
        self.assertIn("*-LAPTOP*", self.gitignore)
        self.assertIn("*-Mac Studio*", self.gitignore)
        self.assertIn("LOCK.user.*", self.gitignore)
        self.assertIn("LOCK.until.*", self.gitignore)
        self.assertIn("LOCK.condition.*", self.gitignore)
        self.assertIn("LOCK.permissions.json", self.gitignore)
        self.assertIn("uv.lock", self.gitignore)

    def test_pyproject_ecosystem_urls_and_tool_config(self) -> None:
        self.assertIn('"Parent Organization" = "https://github.com/ellmos-ai"', self.pyproject)
        self.assertIn('"Umbrella Ecosystem" = "https://github.com/open-bricks"', self.pyproject)
        self.assertIn('"Third-Party Licenses" = "https://github.com/ellmos-ai/steuer-assistent/blob/main/THIRD_PARTY_LICENSES.md"', self.pyproject)
        self.assertIn('"LLM Ready" = "https://raw.githubusercontent.com/ellmos-ai/steuer-assistent/main/llms.txt"', self.pyproject)
        self.assertIn('"Marketing Log" = "https://github.com/ellmos-ai/steuer-assistent/blob/main/MARKETING-LOG.txt"', self.pyproject)
        self.assertIn("Documentation =", self.pyproject)
        self.assertIn("Changelog =", self.pyproject)
        self.assertIn("Security =", self.pyproject)
        self.assertIn('license-files = ["LICENSE", "THIRD_PARTY_LICENSES.md"]', self.pyproject)
        self.assertIn("norecursedirs =", self.pyproject)
        self.assertIn("[tool.ruff]", self.pyproject)
        self.assertIn('"Programming Language :: Python :: 3.13"', self.pyproject)

    def test_third_party_licenses_inventory(self) -> None:
        self.assertIn("Zero-Copyleft Guarantee", self.third_party_licenses)
        self.assertIn("RunAsInvoker", self.third_party_licenses)
        self.assertIn("PSF-2.0", self.third_party_licenses)
        self.assertIn("dependencies = []", self.third_party_licenses)
        self.assertIn("Python Standard Library", self.third_party_licenses)
        self.assertIn("30-calendar-day", self.third_party_licenses)

    def test_github_workflows_integrity(self) -> None:
        self.assertIn("timeout-minutes: 15", self.tests_workflow)
        self.assertIn('"3.13"', self.tests_workflow)
        self.assertIn("cancel-in-progress: true", self.tests_workflow)
        self.assertIn("contents: read", self.tests_workflow)

        self.assertIn("actions/stale@v9", self.stale_workflow)
        self.assertIn("timeout-minutes: 10", self.stale_workflow)
        self.assertIn("cancel-in-progress: true", self.stale_workflow)
        self.assertIn("issues: write", self.stale_workflow)
        self.assertIn("pull-requests: write", self.stale_workflow)

        self.assertIn("actions/first-interaction@v3", self.welcome_workflow)
        self.assertIn("timeout-minutes: 5", self.welcome_workflow)
        self.assertIn("cancel-in-progress: true", self.welcome_workflow)
        self.assertIn("issues: write", self.welcome_workflow)
        self.assertIn("pull-requests: write", self.welcome_workflow)

    def test_version_parity_across_all_manifests(self) -> None:
        import steuer_assistent

        match = re.search(r'version = "([^"]+)"', self.pyproject)
        self.assertIsNotNone(match)
        expected = match.group(1)

        self.assertEqual(steuer_assistent.__version__, expected)

        v1 = json.loads((ROOT / "ellmos-module.json").read_text(encoding="utf-8"))
        self.assertEqual(v1["version"], expected)

        v2 = json.loads((ROOT / "ellmos-module.v2.json").read_text(encoding="utf-8"))
        self.assertEqual(v2["version"], expected)

        skill_de = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn(f"version: {expected}", skill_de)

        skill_en = (ROOT / "SKILL.en.md").read_text(encoding="utf-8")
        self.assertIn(f"version: {expected}", skill_en)

        self.assertIn(f"Version: {expected}", self.llms)
        self.assertIn(f"## [{expected}]", self.changelog)

    def test_cli_session_preview_asset_and_parity(self) -> None:
        preview = ROOT / "assets" / "cli-session-preview.svg"
        self.assertTrue(preview.is_file(), "cli-session-preview.svg must exist")
        self.assertIn("assets/cli-session-preview.svg", self.readme_en)
        self.assertIn("assets/cli-session-preview.svg", self.readme_de)

    def test_badge_and_discoverability_currency(self) -> None:
        self.assertIn("tests-62%20passed", self.readme_en)
        self.assertIn("tests-62%20passed", self.readme_de)
        self.assertIn("checked-2026--12--06", self.readme_en)
        self.assertIn("checked-2026--12--06", self.readme_de)
        self.assertIn("receipt-manager", self.pyproject)
        self.assertIn("local-first", self.pyproject)
        self.assertIn("Last-checked: 2026-12-06", self.llms)
        self.assertIn("## [Unreleased]", self.changelog)

    def test_community_health_files_and_governance(self) -> None:
        self.assertTrue((ROOT / ".github" / "ISSUE_TEMPLATE" / "bug_report.md").is_file())
        self.assertTrue((ROOT / ".github" / "ISSUE_TEMPLATE" / "feature_request.md").is_file())
        self.assertIn("Contributor Covenant v2.1", self.code_of_conduct)
        self.assertIn("## Deutsch", self.code_of_conduct)
        self.assertIn("## English", self.code_of_conduct)
        self.assertIn("## Deutsch", self.contributing)
        self.assertIn("## English", self.contributing)
        self.assertIn("INV-LOCAL-01", self.contributing)
        self.assertIn("INV-LOCAL-02", self.contributing)
        self.assertIn("llms.txt", self.llm_pointer)
        self.assertIn("Contributing =", self.pyproject)
        self.assertIn('"Code of Conduct" =', self.pyproject)
        self.assertIn('"LLM Guidance Pointer" =', self.pyproject)
        self.assertIn("CONTRIBUTING.md", self.readme_en)
        self.assertIn("CONTRIBUTING.md", self.readme_de)
        self.assertIn("CODE_OF_CONDUCT.md", self.readme_en)
        self.assertIn("CODE_OF_CONDUCT.md", self.readme_de)
        self.assertIn("llm.txt", self.readme_en)
        self.assertIn("llm.txt", self.readme_de)

    def test_ci_matrix_platforms_full_parity(self) -> None:
        self.assertIn("ubuntu-latest", self.tests_workflow)
        self.assertIn("windows-latest", self.tests_workflow)
        self.assertIn("macos-latest", self.tests_workflow)

    def test_pep561_pep639_and_pytest_isolation_contract(self) -> None:
        self.assertTrue((ROOT / "steuer_assistent" / "py.typed").is_file())
        self.assertIn('"setuptools>=77.0.3"', self.pyproject)
        self.assertIn('"Typing :: Typed"', self.pyproject)
        self.assertIn('steuer_assistent = ["py.typed"]', self.pyproject)
        self.assertNotIn("License :: OSI Approved", self.pyproject)
        self.assertNotIn("--basetemp", self.pyproject)
        self.assertIn("--strict-markers", self.pyproject)
        self.assertIn("--strict-config", self.pyproject)
        self.assertIn('".pytest_temp"', self.pyproject)
        self.assertIn('".pytest_tmp"', self.pyproject)

    def test_dependabot_and_data_gate_gitignore_hygiene(self) -> None:
        self.assertIn('package-ecosystem: "pip"', self.dependabot)
        self.assertIn('package-ecosystem: "github-actions"', self.dependabot)
        self.assertIn("open-pull-requests-limit: 5", self.dependabot)
        for required in (
            "*.pyc",
            ".idea/",
            ".vscode/",
            "data/",
            "*.sqlite*",
            "*.bachdb*",
            "*export*.csv",
            "*dump*",
            "inbox_config*",
            "TO-DECIDE-USER*",
            "data/temp/**",
            "*.pem",
            "*.key",
            ".npmrc",
            ".pypirc",
            "id_rsa*",
            "id_ed25519*",
            "CONFLICT_REVIEW_LOG*",
            "TODO.md",
        ):
            self.assertIn(required, self.gitignore, f"Missing {required} in .gitignore")

    def test_bilingual_security_policy_30d_sla_and_honest_pvr_status(self) -> None:
        self.assertIn("## Sicherheitsrichtlinie (Deutsch)", self.security)
        self.assertIn("48 Stunden", self.security)
        self.assertIn("5 Werktagen", self.security)
        self.assertIn("30 Kalendertagen", self.security)
        self.assertIn("enabled: false", self.security)

    def test_ast_zero_external_imports_zero_network_and_zero_personal_paths(self) -> None:
        forbidden_net = {"socket", "urllib", "http", "ftplib", "smtplib", "poplib", "imaplib", "xmlrpc", "subprocess"}
        stdlib = sys.stdlib_module_names
        pkg_dir = ROOT / "steuer_assistent"
        for py_file in sorted(pkg_dir.glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertIn(top, stdlib | {"steuer_assistent"}, f"Non-stdlib import {top} in {py_file.name}")
                        self.assertNotIn(top, forbidden_net, f"Forbidden network/subprocess import {top} in {py_file.name}")
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    top = node.module.split(".")[0]
                    self.assertIn(top, stdlib | {"steuer_assistent"}, f"Non-stdlib import {top} in {py_file.name}")
                    self.assertNotIn(top, forbidden_net, f"Forbidden network/subprocess import {top} in {py_file.name}")

        user_seg = "lu" + "kas"
        personal_re = re.compile(rf"(?i)(?:[A-Za-z]:[\\/]+Users[\\/]+{user_seg}|/(?:Users|home)/{user_seg})\b")
        token_re = re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16})\b")
        ignored_dirs = {
            ".git",
            "__pycache__",
            ".pytest_cache",
            ".ruff_cache",
            ".pytest_temp",
            ".pytest_tmp",
            ".mypy_cache",
            ".hypothesis",
            ".tox",
            ".nox",
            ".venv",
            "venv",
            "env",
            ".eggs",
            "build",
            "dist",
            ".wheel-smoke",
            "wheelhouse",
            "htmlcov",
            "coverage",
        }
        ignored_suffixes = {
            ".png",
            ".jpg",
            ".jpeg",
            ".gif",
            ".webp",
            ".ico",
            ".svg",
            ".pdf",
            ".zip",
            ".whl",
            ".gz",
            ".tgz",
            ".bz2",
            ".xz",
            ".7z",
            ".tar",
            ".db",
            ".sqlite",
            ".sqlite3",
            ".bachdb",
            ".pyc",
            ".pyo",
            ".pyd",
            ".so",
            ".dll",
            ".exe",
        }
        for path in sorted(ROOT.rglob("*")):
            if not path.is_file():
                continue
            rel_parts = path.relative_to(ROOT).parts
            if any(p in ignored_dirs or p.endswith(".egg-info") for p in rel_parts):
                continue
            if path.suffix.lower() in ignored_suffixes:
                continue
            if path.name.startswith("LOCK") or path.name == "TODO.md":
                continue
            content = path.read_text(encoding="utf-8")
            self.assertIsNone(personal_re.search(content), f"Personal path leak in {path.relative_to(ROOT)}")
            self.assertIsNone(token_re.search(content), f"Secret token leak in {path.relative_to(ROOT)}")


if __name__ == "__main__":
    unittest.main()
