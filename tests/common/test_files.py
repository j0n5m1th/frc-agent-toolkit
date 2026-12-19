"""write_atomic: the file is replaced whole, text and bytes, and no temporary file is left behind.

One helper writes a caller's text or bytes to a temporary sibling and `os.replace`s it into place. A second copy of that
helper (evaluations used to keep `atomic_write_text`) is a failure here. Downloads that stream into a `.part` file are a
different job and are not this pattern.
"""

import ast
import os
import uuid
from pathlib import Path

import pytest
from repo_layout import ROOT

from frc_mcp_wpilib.files import write_atomic

# The writer that used to live next to write_atomic, in evaluations/eval_common.py.
_REINTRODUCED_WRITER = '''\
import contextlib
import os
import tempfile
from pathlib import Path


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Write via a temporary sibling file and os.replace so readers never see a half-written file."""
    path = Path(path)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding=encoding) as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
'''


def _in_function(fn: ast.AST):
    """Nodes that belong to `fn` itself, not to a function or class nested inside it."""
    pending = list(ast.iter_child_nodes(fn))
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        yield node
        pending.extend(ast.iter_child_nodes(node))


def _replaces_a_temp_file(call: ast.Call) -> bool:
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr != "replace":
        return False
    if isinstance(func.value, ast.Name) and func.value.id == "os":
        return True
    # Path.replace takes the destination. str.replace takes the old text and the new text.
    return len(call.args) == 1 and not isinstance(func.value, ast.Constant)


def _names_a_tmp_sibling(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and ".tmp" in node.value.lower()


def temp_replace_writers(path: Path) -> list[str]:
    """Names of functions in `path` that write a `.tmp` sibling and replace the destination with it."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = list(_in_function(node))
        replaces = any(isinstance(child, ast.Call) and _replaces_a_temp_file(child) for child in body)
        if replaces and any(_names_a_tmp_sibling(child) for child in body):
            found.append(node.name)
    return found


def _python_sources() -> list[Path]:
    roots = [ROOT / name for name in ("plugins", "evaluations", "tests", "functional_tests")]
    skipped = {"__pycache__", ".venv", ".skill_eval_work"}  # the last: the skill evaluation's git-ignored copy of the plugin
    return [path for root in roots for path in root.rglob("*.py") if not skipped & set(path.parts)]


def test_text_and_bytes_replace_the_file_and_leave_no_temporary(tmp_path):
    target = tmp_path / "data.json"
    write_atomic(target, "one")
    assert target.read_text(encoding="utf-8") == "one"
    write_atomic(target, "two \u00e9")
    assert target.read_text(encoding="utf-8") == "two \u00e9"
    write_atomic(target, b"\x00\x01")
    assert target.read_bytes() == b"\x00\x01" and sorted(p.name for p in tmp_path.iterdir()) == ["data.json"]


def test_a_failure_is_an_oserror_and_cleans_up(tmp_path, monkeypatch):
    target = tmp_path / "data.json"
    target.write_text("keep", encoding="utf-8")

    def broken(*args):
        raise PermissionError("denied")

    monkeypatch.setattr(os, "replace", broken)
    with pytest.raises(OSError, match="denied"):
        write_atomic(target, "new")
    assert target.read_text(encoding="utf-8") == "keep" and sorted(p.name for p in tmp_path.iterdir()) == ["data.json"]


def test_text_is_written_with_lf_on_every_system(tmp_path):
    target = tmp_path / "data.json"
    write_atomic(target, "a\nb\n")
    assert target.read_bytes() == b"a\nb\n"  # not b"a\r\nb\r\n" on Windows


def test_a_temp_name_collision_does_not_delete_the_other_writers_file(tmp_path, monkeypatch):
    target = tmp_path / "data.json"
    winner = tmp_path / ".data.json.aaaaaaaa.tmp"
    winner.write_text("winner", encoding="utf-8")
    names = iter(["aaaaaaaa" + "0" * 24, "bbbbbbbb" + "0" * 24])
    monkeypatch.setattr(uuid, "uuid4", lambda: type("U", (), {"hex": next(names)})())
    write_atomic(target, "new")
    assert winner.read_text(encoding="utf-8") == "winner" and target.read_text(encoding="utf-8") == "new"


def test_the_temporary_name_is_unique_and_in_the_same_folder(tmp_path, monkeypatch):
    target = tmp_path / "data.json"
    seen = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda src, dst: (seen.append(Path(src)), real(src, dst))[1])
    write_atomic(target, "one")
    write_atomic(target, "two")
    assert len(set(seen)) == 2 and all(p.parent == tmp_path and p.name.endswith(".tmp") for p in seen)


def test_write_atomic_is_the_only_temp_and_replace_writer():
    found = [f"{path.relative_to(ROOT).as_posix()}:{name}" for path in _python_sources() for name in temp_replace_writers(path)]
    assert sorted(found) == ["plugins/frc/lib/wpilib/frc_mcp_wpilib/files.py:write_atomic"]


def test_a_reintroduced_temp_and_replace_writer_is_caught(tmp_path):
    """The check flags the evaluations copy that this change removed (a `.tmp` sibling and `os.replace`)."""
    copy = tmp_path / "eval_common.py"
    copy.write_text(_REINTRODUCED_WRITER, encoding="utf-8")
    assert temp_replace_writers(copy) == ["atomic_write_text"]
