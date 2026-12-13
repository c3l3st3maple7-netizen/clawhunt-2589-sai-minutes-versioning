"""Safety/privacy gate: no real personal data, no credential shapes, no egress."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {
    ".git",
    ".pgdata",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "__pycache__",
    ".objects",
    ".staging",
    ".venv",
    "node_modules",
}
TEXT_SUFFIXES = {".py", ".md", ".txt", ".toml", ".yml", ".yaml", ".sh", ".json", ".cfg", ".ini"}

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<!\d)(?:\+?86|0)\d{2,3}[- ]?\d{4}[- ]?\d{4}(?!\d)")
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
AWS_KEY = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
GITHUB_TOKEN = re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")
BEARER = re.compile(r"\bBearer\s+[A-Za-z0-9._-]{20,}")
PASSWORD_ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?([A-Za-z0-9_]+)\s*=\s*(.+)$")
ALLOWED_EMAIL_DOMAINS = {"example.com", "example.org", "example.net"}
# Local throwaway credential for the ephemeral test cluster only; no production secret.
LOCAL_TEST_CREDENTIALS = {"maplesecret"}


def _files() -> list[Path]:
    out: list[Path] = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
            continue
        out.append(path)
    return out


def test_no_real_email_addresses() -> None:
    for path in _files():
        for match in EMAIL.finditer(path.read_text(encoding="utf-8", errors="ignore")):
            domain = match.group(0).split("@", 1)[1].lower()
            assert domain in ALLOWED_EMAIL_DOMAINS, f"{path}: {match.group(0)}"


def test_no_phone_numbers() -> None:
    for path in _files():
        assert not PHONE.search(path.read_text(encoding="utf-8", errors="ignore")), path


def test_no_credential_shaped_strings() -> None:
    for path in _files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in (PRIVATE_KEY, AWS_KEY, GITHUB_TOKEN, BEARER):
            assert not pattern.search(text), f"{path}: {pattern.pattern}"
        for line in text.splitlines():
            assignment = PASSWORD_ASSIGNMENT.match(line)
            if assignment is None:
                continue
            name, value = assignment.group(1).upper(), assignment.group(2).strip().strip('"').strip("'")
            if name.endswith("PASSWORD") or name in {"PASS", "PGPASS"}:
                if value.startswith("${") and ":-" in value:
                    value = value.split(":-", 1)[1].rstrip("}")
                is_var_ref = re.fullmatch(r"\$\{?[A-Za-z_][A-Za-z0-9_]*\}?", value) is not None
                assert not value or is_var_ref or value in LOCAL_TEST_CREDENTIALS, f"{path}: {line}"


def test_application_code_has_no_network_egress() -> None:
    banned = ("requests", "httpx", "aiohttp", "urllib", "socket", "http.client", "boto3")
    for path in (ROOT / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for name in banned:
            assert f"import {name}" not in text, f"{path}: {name}"
            assert f"from {name}" not in text, f"{path}: {name}"


def test_fixtures_are_fictional() -> None:
    text = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert 'visit_id: str = "visit-1"' in text
    assert 'org_id: str = "org-demo"' in text
    assert not EMAIL.search(text)
