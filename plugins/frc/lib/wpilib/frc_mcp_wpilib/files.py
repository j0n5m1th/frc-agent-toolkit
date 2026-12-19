"""Small file helpers every server shares."""

import os
import uuid
from pathlib import Path


def write_atomic(path: Path, data: str | bytes) -> None:
    """Write `data` through a temporary file in the same folder and replace `path` with it, so a reader never sees a half-written file.

    Text is written as UTF-8 with LF line endings on every system (no CRLF translation on Windows). The temporary name is unique, so two
    writers of the same file cannot clobber each other's temporary. Raises OSError (the caller decides how to word it); the temporary
    file is removed on failure.
    """
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    payload = data.encode("utf-8") if isinstance(data, str) else data
    try:
        with temporary.open("xb") as f:  # "x": never reuse a name that exists; the file gets the system's normal permissions
            f.write(payload)
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise
