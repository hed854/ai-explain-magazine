"""Filesystem helpers: slugs, safe deletion, atomic writes."""

from __future__ import annotations

import os
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Callable


def slugify(name: str) -> str:
    """Turn a magazine name into a filesystem-friendly slug."""
    normalized = unicodedata.normalize("NFKD", name)
    ascii_name = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    return slug or "magazine"


def unique_slug(base: str, exists: Callable[[str], bool]) -> str:
    """Return ``base`` or ``base-2``, ``base-3``... until it is unused."""
    candidate = base
    counter = 2
    while exists(candidate):
        candidate = f"{base}-{counter}"
        counter += 1
    return candidate


def ensure_within(path: Path, root: Path) -> Path:
    """Resolve ``path`` and make sure it is inside ``root`` (not equal)."""
    resolved = path.expanduser().resolve()
    resolved_root = root.expanduser().resolve()
    if resolved == resolved_root or resolved_root not in resolved.parents:
        raise ValueError(f"Refusing to operate on path outside {resolved_root}: {resolved}")
    return resolved


def remove_tree(path: Path, root: Path) -> None:
    """Delete a magazine/issue directory, but only below the library root."""
    resolved = ensure_within(path, root)
    if resolved.exists():
        shutil.rmtree(resolved)


def write_text_atomic(path: Path, content: str) -> None:
    """Write text via a temporary file so a crash cannot leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def write_bytes_atomic(path: Path, content: bytes) -> None:
    """Write binary data via a temporary file and an atomic replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(content)
    os.replace(temporary, path)


def copy_file_atomic(source: Path, destination: Path) -> None:
    """Copy a file through a temporary path so readers never see a partial copy."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    shutil.copyfile(source, temporary)
    os.replace(temporary, destination)
