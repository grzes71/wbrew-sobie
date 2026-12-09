"""Unit tests for scripts/release_version.py (Conventional Commits -> semver)."""
import importlib.util
import sys
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "release_version", Path(__file__).resolve().parents[1] / "scripts" / "release_version.py"
)
rv = importlib.util.module_from_spec(_SPEC)
sys.modules["release_version"] = rv  # dataclasses need the module registered
_SPEC.loader.exec_module(rv)


def c(subject, body=""):
    return rv.Commit(sha="abcdef1234567", subject=subject, body=body)


@pytest.mark.parametrize(
    "subjects, expected",
    [
        (["chore: tidy", "docs: readme"], None),
        (["fix: crash"], "patch"),
        (["perf(pickups): faster"], "patch"),
        (["fix: a", "feat(engine): b"], "minor"),
        (["feat(animation)!: new format"], "major"),
        (["Merge pull request #1 from x/y"], None),
    ],
)
def test_compute_bump(subjects, expected):
    assert rv.compute_bump([c(s) for s in subjects]) == expected


def test_breaking_change_footer_is_major():
    assert rv.compute_bump([c("refactor: x", "BREAKING CHANGE: format v6")]) == "major"


@pytest.mark.parametrize(
    "version, bump, expected",
    [
        ((0, 0, 0), "minor", (0, 1, 0)),
        ((0, 3, 2), "patch", (0, 3, 3)),
        ((0, 3, 2), "major", (0, 4, 0)),  # 0.x: breaking -> minor
        ((1, 2, 3), "major", (2, 0, 0)),
        ((1, 2, 3), "minor", (1, 3, 0)),
    ],
)
def test_apply_bump(version, bump, expected):
    assert rv.apply_bump(version, bump) == expected


def test_parse_version():
    assert rv.parse_version(None) == (0, 0, 0)
    assert rv.parse_version("v1.2.3") == (1, 2, 3)
    with pytest.raises(ValueError):
        rv.parse_version("1.2")


def test_changelog_sections():
    text = rv.build_changelog(
        [c("feat(hero): jump"), c("fix: crash"), c("chore: x"), c("feat!: new rooms format")],
        "v0.1.0",
        "owner/repo",
    )
    assert "### Zmiany niekompatybilne" in text
    assert "- **hero:** jump (abcdef1)" in text
    assert "- crash (abcdef1)" in text
    assert "chore" not in text
    assert "compare/v0.1.0...HEAD" in text
