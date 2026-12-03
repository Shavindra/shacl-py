"""Local attachments declared on catalogue records."""

import os
import subprocess
import sys

from shacl_py.files import scoped_path


def attachment_path(root, name):
    path = scoped_path(root, name)
    if any(part.startswith(".") for part in path.relative_to(root).parts):
        raise ValueError(f"{name}: expected a visible project file")
    if path.is_symlink() or not path.is_file():
        return None
    return path


def attachment_rows(root, records, *, desktop=False, requested=None):
    """Resolve only attachments belonging to the displayed record."""
    rows = {}
    for record in records:
        names = record.get("attachments", [])
        if not isinstance(names, list):
            continue
        for name in names:
            if not isinstance(name, str) or name in rows:
                continue
            try:
                path = attachment_path(root, name)
            except ValueError:
                path = None
            action = ""
            if path and desktop:
                action = (
                    "Open PDF" if path.suffix.casefold() == ".pdf" else "Show folder"
                )
                if requested == name:
                    open_attachment(path)
            rows[name] = {"path": name, "available": bool(path), "action": action}
    return list(rows.values())


def open_attachment(path):
    """Open the original PDF in the desktop reader, or reveal another file's folder."""
    target = path.parent
    if path.suffix.casefold() == ".pdf":
        with path.open("rb") as stream:
            if b"%PDF-" not in stream.read(1024):
                raise ValueError(f"{path.name}: missing PDF header")
        target = path
    if sys.platform == "win32":
        os.startfile(str(target))
    else:
        subprocess.Popen(
            ["open" if sys.platform == "darwin" else "xdg-open", str(target)]
        )
