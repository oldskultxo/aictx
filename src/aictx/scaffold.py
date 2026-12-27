"""Initialize a private transfer store without changing agent configuration."""

from pathlib import Path


def init_transfer_scaffold(repo: Path, update_gitignore: bool = True):
    base = repo / ".aictx"
    marker = base / "state.json"
    ignore = repo / ".gitignore"
    if not repo.is_dir() or base.is_symlink() or marker.is_symlink():
        raise ValueError("Expected a local repository and ordinary AICTX directory")
    if marker.exists() and not marker.is_file():
        raise ValueError("Invalid transfer marker")
    if update_gitignore:
        if ignore.is_symlink():
            raise ValueError("Refusing to edit a linked .gitignore")
        data = ignore.read_bytes() if ignore.exists() else b""
        if not {b".aictx/", b"/.aictx/"}.intersection(data.splitlines()):
            with ignore.open("ab") as stream:
                if data and not data.endswith(b"\n"):
                    stream.write(b"\n")
                stream.write(b"/.aictx/\n")
    base.mkdir(mode=0o700, exist_ok=True)
    try:
        with marker.open("x") as stream:
            stream.write('{"schema":"transfer/1"}\n')
    except FileExistsError:
        return []
    return [str(marker)]
