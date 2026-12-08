"""Verify that all DenkiBridge version declarations match (and optionally match a Git tag).

Checked sources:
  - denkibridge/pyproject.toml    ([project].version)
  - denkibridge/app/__init__.py   (_DEFAULT_VERSION)
  - denkibridge/config.yaml       (version)
  - denkibridge/Dockerfile        (ARG APP_VERSION)

Usage:
    python3 tools/version_check.py
    python3 tools/version_check.py --tag v1.0.0
"""
from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")


def read_versions(root: Path = ROOT) -> dict[str, str]:
    with open(root / "denkibridge" / "pyproject.toml", "rb") as fh:
        proj_ver = str(tomllib.load(fh)["project"]["version"])

    init_text = (root / "denkibridge" / "app" / "__init__.py").read_text(encoding="utf-8")
    m_init = re.search(r'^_DEFAULT_VERSION\s*=\s*["\']([^"\']+)["\']', init_text, re.M)
    if not m_init:
        raise ValueError("denkibridge/app/__init__.py: _DEFAULT_VERSION not found")
    init_ver = m_init.group(1)

    yaml_text = (root / "denkibridge" / "config.yaml").read_text(encoding="utf-8")
    m_yaml = re.search(r'^version:\s*["\']?([^"\'\s#]+)["\']?', yaml_text, re.M)
    if not m_yaml:
        raise ValueError("denkibridge/config.yaml: version not found")
    yaml_ver = m_yaml.group(1)

    docker_text = (root / "denkibridge" / "Dockerfile").read_text(encoding="utf-8")
    m_docker = re.search(r'^ARG\s+APP_VERSION=([^\s#]+)', docker_text, re.M)
    if not m_docker:
        raise ValueError("denkibridge/Dockerfile: ARG APP_VERSION not found")
    docker_ver = m_docker.group(1)

    return {
        "denkibridge/pyproject.toml": proj_ver,
        "denkibridge/app/__init__.py": init_ver,
        "denkibridge/config.yaml": yaml_ver,
        "denkibridge/Dockerfile": docker_ver,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="", help="optional Git tag (e.g. v1.0.0) to match")
    args = ap.parse_args(argv)

    try:
        versions = read_versions()
    except (OSError, KeyError, ValueError) as exc:
        print(f"version_check: {exc}", file=sys.stderr)
        return 2

    unique = set(versions.values())
    if len(unique) != 1:
        print("version_check: version mismatch across files:", file=sys.stderr)
        for path, ver in versions.items():
            print(f"  {path}: {ver}", file=sys.stderr)
        return 1

    ver = next(iter(unique))
    if not SEMVER_RE.match(ver):
        print(f"version_check: {ver!r} is not valid SemVer (X.Y.Z)", file=sys.stderr)
        return 1

    if args.tag:
        if not args.tag.startswith("v"):
            print(f"version_check: tag {args.tag!r} must start with 'v'", file=sys.stderr)
            return 1
        tag_ver = args.tag[1:]
        if tag_ver != ver:
            print(
                f"version_check: git tag {args.tag!r} ({tag_ver}) != source version {ver!r}",
                file=sys.stderr,
            )
            return 1

    print(f"version_check: OK ({ver})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
