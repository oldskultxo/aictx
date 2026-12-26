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
    r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)['"]((?:\.|@/)[^'"]+)['"]"""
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
        tree = ast.parse(text)
        if "import_module" in text or "__import__" in text:
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                method = getattr(node.func, "id", None) or getattr(
                    node.func, "attr", None
                )
                value = node.args[0]
                if (
                    method in {"import_module", "__import__"}
                    and isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                ):
                    names.append(value.value)
        pending = list(tree.body)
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
        return tuple(
            ("./" if relative else "lib:") + module
            for relative, module in re.findall(
                r"""\brequire(_relative)?\s*[( ]*['"]([^'"]+)""", text
            )
        )
    if path.suffix == ".java":
        names = []
        for static, qualified in re.findall(
            r"\bimport\s+(?:(static)\s+)?([\w.]+(?:\.\*)?)\s*;", text
        ):
            if static:
                qualified = qualified.rpartition(".")[0]
            names.append(qualified)
        # A same-package type needs no import. Check only referenced sibling names.
        names.extend("sibling:" + name for name in re.findall(r"\b[A-Z]\w*\b", text))
        return tuple(names)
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
    elif path.suffix in JS and name.startswith((".", "@/")):
        base = Path("src") / name[2:] if name.startswith("@/") else path.parent / name
        yield base
        for ext in JS:
            yield Path(str(base) + ext)
            yield base / ("index" + ext)
            if base.suffix in (".js", ".jsx"):
                yield base.with_suffix(ext)
    elif path.suffix == ".rb":
        base = Path("lib") / name[4:] if name.startswith("lib:") else path.parent / name
        yield base
        yield Path(str(base) + ".rb")
    elif path.suffix == ".java" and name.startswith("sibling:"):
        yield path.parent / (name[8:] + ".java")
    elif path.suffix == ".java" and all(p.isidentifier() for p in name.split(".")):
        for root in [
            Path("."),
            Path("src/main/java"),
            Path("src/test/java"),
            *path.parents,
        ]:
            yield root / Path(*name.split(".")).with_suffix(".java")


def discover(repo, files, fingerprint, *, exhaustive):
    from collections import deque

    pending = deque((name, 0) for name in files)
    all_files = dict(files)
    records = indexed(repo)
    issues = set()
    seen = set()
    while pending:
        name, depth = pending.popleft()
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
