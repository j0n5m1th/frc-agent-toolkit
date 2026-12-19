"""Small file helpers every server shares."""

import os
import uuid
from pathlib import Path


def write_atomic(path: Path, data: str | bytes) -> None:
    """Write `data` through a temporary file in the same folder and replace `path` with it, so a reader never sees a half-written file.

    Text is written as UTF-8 with LF line endings on every system (no CRLF translation on Windows). The temporary name is unique, so two
    writers of the same file cannot clobber each other's temporary. A name that already exists is retried. Raises OSError (the caller
    decides how to word it); only a temporary this call created is removed on failure.
    """
    payload = data.encode("utf-8") if isinstance(data, str) else data
    for _ in range(8):
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
        created = False
        try:
            with temporary.open("xb") as f:  # "x": never reuse a name that exists; the file gets the system's normal permissions
                created = True  # only this call's file may be removed below
                f.write(payload)
            os.replace(temporary, path)
            return
        except FileExistsError:
            continue  # another writer already owns that name; pick a new one
        except OSError:
            if created:
                temporary.unlink(missing_ok=True)
            raise
    raise OSError(f"Could not create a temporary file next to {path}.")
