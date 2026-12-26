"""Bounded local import discovery. Never execute project code to find dependencies."""

from __future__ import annotations

import ast
import json
import os
import re
from functools import lru_cache
from pathlib import Path

MAX_DEPENDENCIES = 96
MAX_SOURCE = 512_000
JS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
IMPORT = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)['"](\.[^'"]+)['"]"""
)
CONFIGS = {
    ".py": (
        "pyproject.toml",
        "requirements.txt",
        "uv.lock",
        "pytest.ini",
        "conftest.py",
    ),
    ".rb": ("Gemfile", "Gemfile.lock"),
    ".java": ("pom.xml", "build.gradle", "build.gradle.kts"),
}


def indexed(repo):
    base = repo / ".aictx/repo_map"
    index = base / "index.json"
    try:
        if index.resolve() != index or index.stat().st_size > 4_000_000:
            return {}
        config = base / "config.json"
        if config.is_symlink() or not json.loads(config.read_bytes()).get("enabled"):
            return {}
        records = json.loads(index.read_bytes())["files"]
        return {
            r["path"]: [
                i["module"]
                for i in r.get("imports", [])
                if isinstance(i.get("module"), str)
            ]
            for r in records
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


@lru_cache(maxsize=256)
def imports(path, digest):
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".py":
        names = []
        # Imports are statements. Skip expression subtrees, including literals.
        pending = ast.parse(text).body
        while pending:
            n = pending.pop()
            for field in ("body", "orelse", "finalbody", "handlers", "cases"):
                children = getattr(n, field, None)
                if children:
                    pending.extend(children)
            if isinstance(n, ast.Import):
                names.extend(a.name for a in n.names)
            elif isinstance(n, ast.ImportFrom):
                prefix = "." * n.level + (n.module or "")
                names.append(prefix)
                names.extend(
                    prefix + ("." if n.module else "") + a.name for a in n.names
                )
        return tuple(names)
    if path.suffix in JS:
        return tuple(IMPORT.findall(text))
    if path.suffix == ".rb":
        return tuple(re.findall(r"""require_relative\s*[( ]*['"]([^'"]+)""", text))
    if path.suffix == ".java":
        return tuple(re.findall(r"(?m)^\s*import\s+(?:static\s+)?([\w.]+);", text))
    return ()


def candidates(path, name):
    if not name or len(name) > 240 or "/" == name[:1] or "\x00" in name:
        return
    if path.suffix == ".py":
        stripped = name.lstrip(".")
        depth = len(name) - len(stripped)
        parts = stripped.split(".") if stripped else []
        if depth > len(path.parents) or not all(p.isidentifier() for p in parts):
            return
        roots = (
            [path.parents[depth - 1]]
            if depth
            else [Path("."), Path("src"), path.parent]
        )
        for root in roots:
            # Keep speculative paths as strings until a real local file exists.
            base = os.fspath(root)
            yield os.path.join(base, "__init__.py")
            for part in parts:
                base = os.path.join(base, part)
                yield os.path.join(base, "__init__.py")
            if parts:
                yield base + ".py"
    elif path.suffix in JS and name.startswith("."):
        base = path.parent / name
        yield base
        for ext in JS:
            yield Path(str(base) + ext)
            yield base / ("index" + ext)
            if base.suffix in (".js", ".jsx"):
                yield base.with_suffix(ext)
    elif path.suffix == ".rb":
        yield path.parent / name
        yield path.parent / (name + ".rb")
    elif path.suffix == ".java" and all(p.isidentifier() for p in name.split(".")):
        for root in [
            Path("."),
            Path("src/main/java"),
            Path("src/test/java"),
            *path.parents,
        ]:
            yield root / Path(*name.split(".")).with_suffix(".java")


def discover(repo, files, fingerprint, *, exhaustive):
    pending = [(name, 0) for name in files]
    all_files = dict(files)
    records = indexed(repo)
    issues = set()
    seen = set()
    while pending:
        name, depth = pending.pop()
        if depth >= 2 and not exhaustive:
            continue
        path = Path(name)
        if all_files[name] == "missing" or path.suffix not in (*JS, *CONFIGS):
            continue
        try:
            if (repo / path).stat().st_size > MAX_SOURCE:
                issues.add("large_source")
                continue
            modules = imports(repo / path, all_files[name]) + tuple(
                records.get(name, ())
            )
        except (OSError, SyntaxError, UnicodeError, RecursionError):
            issues.add("unreadable_source")
            continue
        modules = tuple(dict.fromkeys(modules))
        configs = CONFIGS.get(
            path.suffix,
            (
                "package.json",
                "tsconfig.json",
                "package-lock.json",
                "yarn.lock",
                "pnpm-lock.yaml",
            ),
        )
        paths = [root / c for root in path.parents for c in configs]
        for module in modules[:384]:
            paths.extend(candidates(path, module))
        if len(modules) > 384:
            issues.add("import_limit")
        for candidate in paths:
            key = os.path.normpath(candidate)
            if key in seen:
                continue
            seen.add(key)
            if len(seen) > 5000:
                return all_files, sorted(issues | {"candidate_limit"})
            try:
                if os.path.isabs(key) or key.split(os.sep, 1)[0] in {
                    "..",
                    ".",
                    ".git",
                    ".aictx",
                }:
                    continue
                key = key.replace(os.sep, "/")
                if key in all_files or not os.path.isfile(os.path.join(repo, key)):
                    continue
                if len(all_files) - len(files) >= MAX_DEPENDENCIES:
                    return all_files, sorted(issues | {"dependency_limit"})
                all_files[key] = fingerprint(repo, key)
                pending.append((key, depth + 1))
            except (OSError, ValueError, RuntimeError):
                issues.add("unreadable_dependency")
    return all_files, sorted(issues)
