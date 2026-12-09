#!/usr/bin/env python3
"""Compute the next release version from Conventional Commits.

Reads the latest ``vX.Y.Z`` tag reachable from HEAD and the commits made since,
decides the semver bump and writes a Markdown changelog.  Used by
``.github/workflows/release.yml``; results are appended to ``$GITHUB_OUTPUT``.

Bump rules (``--bump auto``):
  * ``type!:`` or ``BREAKING CHANGE`` in the body -> major (minor while on 0.x)
  * ``feat``                                      -> minor
  * ``fix`` / ``perf``                            -> patch
  * anything else                                 -> no release
An explicit ``--bump patch|minor|major`` always releases with that bump.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass

TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
HEADER_RE = re.compile(r"^(?P<type>[a-zA-Z]+)(?:\((?P<scope>[^)]*)\))?(?P<bang>!)?:\s*(?P<desc>.+)$")
BUMP_ORDER = {None: 0, "patch": 1, "minor": 2, "major": 3}

SECTIONS = (
    ("breaking", "Zmiany niekompatybilne"),
    ("feat", "Nowe funkcje"),
    ("fix", "Poprawki"),
    ("perf", "Wydajność"),
)


@dataclass
class Commit:
    sha: str
    subject: str
    body: str = ""

    @property
    def parsed(self):
        return HEADER_RE.match(self.subject.strip())

    @property
    def type(self) -> str | None:
        m = self.parsed
        return m.group("type").lower() if m else None

    @property
    def breaking(self) -> bool:
        m = self.parsed
        return bool(m and m.group("bang")) or "BREAKING CHANGE" in self.body

    def bump(self) -> str | None:
        if self.breaking:
            return "major"
        if self.type == "feat":
            return "minor"
        if self.type in ("fix", "perf"):
            return "patch"
        return None

    def line(self) -> str:
        m = self.parsed
        if not m:
            return f"- {self.subject.strip()} ({self.sha[:7]})"
        scope = f"**{m.group('scope')}:** " if m.group("scope") else ""
        return f"- {scope}{m.group('desc').strip()} ({self.sha[:7]})"


def parse_version(tag: str | None) -> tuple[int, int, int]:
    if not tag:
        return (0, 0, 0)
    m = TAG_RE.match(tag)
    if not m:
        raise ValueError(f"Unsupported tag format: {tag!r}")
    return tuple(int(x) for x in m.groups())  # type: ignore[return-value]


def compute_bump(commits: list[Commit]) -> str | None:
    best = None
    for c in commits:
        b = c.bump()
        if BUMP_ORDER[b] > BUMP_ORDER[best]:
            best = b
    return best


def effective_bump(version: tuple[int, int, int], bump: str) -> str:
    """On 0.x a breaking change only bumps minor."""
    return "minor" if bump == "major" and version[0] == 0 else bump


def apply_bump(version: tuple[int, int, int], bump: str) -> tuple[int, int, int]:
    major, minor, patch = version
    bump = effective_bump(version, bump)
    if bump == "major":
        return (major + 1, 0, 0)
    if bump == "minor":
        return (major, minor + 1, 0)
    if bump == "patch":
        return (major, minor, patch + 1)
    raise ValueError(f"Unknown bump: {bump!r}")


def build_changelog(commits: list[Commit], previous_tag: str | None, repo: str | None) -> str:
    groups: dict[str, list[str]] = {key: [] for key, _ in SECTIONS}
    for c in commits:
        if c.breaking:
            groups["breaking"].append(c.line())
        if c.type in groups:
            groups[c.type].append(c.line())
    parts = []
    for key, title in SECTIONS:
        if groups[key]:
            parts.append(f"### {title}\n\n" + "\n".join(groups[key]))
    if not parts:
        parts.append("Brak zmian typu feat/fix/perf od poprzedniego wydania.")
    if previous_tag and repo:
        parts.append(f"Pełna lista zmian: https://github.com/{repo}/compare/{previous_tag}...HEAD")
    return "\n\n".join(parts) + "\n"


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout


def latest_tag() -> str | None:
    try:
        tag = _git("describe", "--tags", "--abbrev=0", "--match", "v[0-9]*.[0-9]*.[0-9]*").strip()
    except subprocess.CalledProcessError:
        return None
    return tag or None


def commits_since(tag: str | None) -> list[Commit]:
    rev = f"{tag}..HEAD" if tag else "HEAD"
    out = _git("log", "--no-merges", "--format=%H%x1f%s%x1f%b%x1e", rev)
    commits = []
    for record in out.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        sha, subject, body = (record.split("\x1f") + ["", ""])[:3]
        commits.append(Commit(sha=sha.strip(), subject=subject, body=body))
    return commits


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bump", choices=["auto", "patch", "minor", "major"], default="auto")
    ap.add_argument("--output", help="File to append key=value outputs to (e.g. $GITHUB_OUTPUT).")
    ap.add_argument("--changelog", default="changelog.md", help="Where to write the release notes.")
    ap.add_argument("--repo", help="owner/name, used for the compare link.")
    args = ap.parse_args(argv)

    prev = latest_tag()
    commits = commits_since(prev)
    bump = compute_bump(commits) if args.bump == "auto" else args.bump
    should_release = bump is not None

    outputs = {"should_release": str(should_release).lower(), "previous_tag": prev or ""}
    if should_release:
        current = parse_version(prev)
        bump = effective_bump(current, bump)
        version = ".".join(map(str, apply_bump(current, bump)))
        tag = f"v{version}"
        outputs.update(version=version, tag_name=tag, bump_type=bump,
                       release_title=f"Funky Koval - Wbrew Sobie {tag}")
        with open(args.changelog, "w", encoding="utf-8") as fh:
            fh.write(build_changelog(commits, prev, args.repo))

    for key, value in outputs.items():
        print(f"{key}={value}")
    if args.output:
        with open(args.output, "a", encoding="utf-8") as fh:
            for key, value in outputs.items():
                fh.write(f"{key}={value}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
