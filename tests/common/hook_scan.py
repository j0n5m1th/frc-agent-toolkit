"""Which tools write a project file or open a path outside the allowlist, read from source.

The hook tags (`confirm`, `gated`, `allowlist`, `outside`) are the decision. This scan is how a new tool is noticed when
nobody tagged it. A project-file edit is a `@mcp.tool` that writes a file in its own body, reaches a function that takes
`project` and writes, or takes `project` itself and reaches a write (`write_text`, `write_bytes`, `write_atomic`, `unlink`,
`mkdir`, `copyfile`, `copy2`, or `open` with a write mode). An outside path is a tool that reaches a use of the name `OUTSIDE`
(the `WPILOG_ALLOW_OUTSIDE` capability). The walk stays inside one server package: downloads, CTRE installs and capture logs
live in other helpers and are not project-file edits. A temp file written by a function that does not take `project` (the
Wi-Fi profile, a partial download) is not one either, unless the tool itself writes it. A subprocess is not one either:
the Gradle tools are the allowlist exception, and this scan does not treat `subprocess.run` as a file edit.
"""

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from repo_layout import FRC

WRITE_CALLS = frozenset({"write_text", "write_bytes", "write_atomic", "unlink", "mkdir", "rmdir", "rmtree", "copyfile", "copy2"})
_WRITE_MODE = frozenset("wax+")
Fn = ast.FunctionDef | ast.AsyncFunctionDef
Func = tuple[str, str]  # module key, function name
Binding = tuple[str, ...]


@dataclass(frozen=True)
class HookFacts:
    """`project_editors` is tool name -> why. `outside_tools` is server key -> tool name -> why."""

    project_editors: dict[str, str]
    outside_tools: dict[str, dict[str, str]]


def scan_servers() -> HookFacts:
    """Every server package under `plugins/frc/servers`."""
    editors: dict[str, str] = {}
    outside: dict[str, dict[str, str]] = {}
    for server, package in _server_packages():
        parsed = {module_key(path, package): ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                  for path in sorted(package.rglob("*.py"))}
        facts = _scan(server, parsed)
        for name, why in facts.project_editors.items():
            if name in editors:
                raise RuntimeError(f"{name} writes a project file in two servers")
            editors[name] = why
        if facts.outside_tools.get(server):
            outside[server] = facts.outside_tools[server]
    return HookFacts(editors, outside)


def scan_sources(modules: dict[str, str], server: str) -> HookFacts:
    """One synthetic package. Keys are module paths such as `tools.edit_tools` or `project` (a `pkg.` prefix is added)."""
    parsed = {f"pkg.{key}": ast.parse(source) for key, source in modules.items()}
    return _scan(server, parsed)


def module_key(path: Path, package: Path) -> str:
    """`pkg.tools.edit_tools`. `__init__.py` keeps that name so its package is the directory, not the parent."""
    parts = list(path.relative_to(package).with_suffix("").parts)
    return "pkg." + ".".join(parts)


def _server_packages() -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    for member in sorted((FRC / "servers").iterdir()):
        pkgs = [path for path in member.iterdir() if path.is_dir() and (path / "__init__.py").exists()]
        if len(pkgs) == 1:
            found.append((member.name, pkgs[0]))
    return found


def _package_base(module_name: str, level: int) -> str:
    """The package a relative import of `level` dots starts from, using `pkg` as the server package's name."""
    package = module_name.rpartition(".")[0]
    bits = package.rsplit(".", level - 1)
    if len(bits) < level:
        raise ValueError(f"relative import beyond the package in {module_name}")
    return bits[0]


def _defines(functions: dict[str, dict[str, Fn]], module: str, name: str) -> str | None:
    if name in functions.get(module, {}):
        return module
    init = f"{module}.__init__"
    if name in functions.get(init, {}):
        return init
    return None


def _bindings(module: str, tree: ast.AST, functions: dict[str, dict[str, Fn]]) -> dict[str, Binding]:
    bound: dict[str, Binding] = {}
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom) or node.level == 0:
            continue
        base = _package_base(module, node.level)
        if node.module is None:  # `from . import name`: a submodule, or a function defined in the package's __init__
            for alias in node.names:
                if alias.name == "*":
                    continue
                local = alias.asname or alias.name
                # `from . import save` may name a function in this package's __init__, not a submodule.
                home = _defines(functions, base, alias.name)
                if home:
                    bound[local] = ("func", home, alias.name)
                else:
                    mod = f"{base}.{alias.name}" if base else alias.name
                    bound[local] = ("module", mod)
            continue
        full = f"{base}.{node.module}" if base else node.module
        for alias in node.names:
            if alias.name == "*":
                continue
            local = alias.asname or alias.name
            home = _defines(functions, full, alias.name)
            bound[local] = ("func", home, alias.name) if home else ("module", f"{full}.{alias.name}")
    return bound


def _follow_reexports(bindings: dict[str, dict[str, Binding]], functions: dict[str, dict[str, Fn]]) -> None:
    """A `from . import name` that did not find a submodule may be a function the package `__init__` imported and re-exported."""
    for bound in bindings.values():
        for local, value in list(bound.items()):
            if value[0] != "module":
                continue
            mod = value[1]
            if mod in functions or f"{mod}.__init__" in functions:
                continue
            parent, _, name = mod.rpartition(".")
            if not parent:
                continue
            exported = bindings.get(f"{parent}.__init__", {}).get(name)
            if exported and exported[0] == "func":
                bound[local] = exported


def _is_tool(fn: Fn) -> bool:
    for decorator in fn.decorator_list:
        func = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(func, ast.Attribute) and func.attr == "tool":
            return True
        if isinstance(func, ast.Name) and func.id == "tool":
            return True
    return False


def _params(fn: Fn) -> set[str]:
    args = fn.args
    return {arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)}


def _body(fn: Fn) -> Iterator[ast.AST]:
    for stmt in fn.body:  # decorators are not the tool's own work
        yield from ast.walk(stmt)


def _open_writes(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    called_by_name = isinstance(func, ast.Name) and func.id == "open"
    called_on_a_path = isinstance(func, ast.Attribute) and func.attr == "open"
    if not (called_by_name or called_on_a_path):
        return False
    # open(path, mode) takes the mode second; Path.open(mode) takes it first.
    index = 1 if called_by_name else 0
    mode = node.args[index] if len(node.args) > index else None
    for keyword in node.keywords:
        if keyword.arg == "mode":
            mode = keyword.value
    if not isinstance(mode, ast.Constant) or not isinstance(mode.value, str):
        return False  # open(path) reads; a mode that is not a literal is not judged here
    return any(flag in mode.value for flag in _WRITE_MODE)


def _writes(node: ast.AST) -> bool:
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in WRITE_CALLS:
        return True
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and node.attr in WRITE_CALLS:
        return True
    return _open_writes(node)


def _resolve(module: str, bindings: dict[str, Binding], functions: dict[str, dict[str, Fn]], node: ast.AST) -> Func | None:
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
        bound = bindings.get(node.id)
        if bound and bound[0] == "func":
            return bound[1], bound[2]
        if node.id in functions.get(module, {}):
            return module, node.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and isinstance(node.ctx, ast.Load):
        bound = bindings.get(node.value.id)
        if bound and bound[0] == "module":
            home = _defines(functions, bound[1], node.attr)
            if home:
                return home, node.attr
    return None


def _closure(edges: dict[Func, set[Func]]) -> dict[Func, set[Func]]:
    done: dict[Func, set[Func]] = {}
    for start in edges:
        seen: set[Func] = set()
        stack = list(edges[start])
        while stack:
            item = stack.pop()
            if item in seen or item == start:
                continue
            seen.add(item)
            stack.extend(edges.get(item, ()))
        done[start] = seen
    return done


def _label(func: Func) -> str:
    return f"{func[0].removeprefix('pkg.').removesuffix('.__init__')}.{func[1]}"


def _scan(server: str, parsed: dict[str, ast.AST]) -> HookFacts:
    functions: dict[str, dict[str, Fn]] = {}
    for module, tree in parsed.items():
        functions[module] = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)}
    bindings = {module: _bindings(module, tree, functions) for module, tree in parsed.items()}
    _follow_reexports(bindings, functions)
    params: dict[Func, set[str]] = {}
    direct: set[Func] = set()
    outside_fns: set[Func] = set()
    tools: set[Func] = set()
    edges: dict[Func, set[Func]] = {}
    for module, defined in functions.items():
        for name, fn in defined.items():
            key = (module, name)
            params[key] = _params(fn)
            refs: set[Func] = set()
            for node in _body(fn):
                if _writes(node):
                    direct.add(key)
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id == "OUTSIDE":
                    outside_fns.add(key)
                if isinstance(node, ast.Name) and node.id in params[key]:
                    continue
                if (found := _resolve(module, bindings[module], functions, node)):
                    refs.add(found)
            edges[key] = refs
            if _is_tool(fn):
                tools.add(key)
    reaches = _closure(edges)

    def reaches_write(func: Func) -> bool:
        return func in direct or any(item in direct for item in reaches.get(func, ()))

    writers = {func for func, names in params.items() if "project" in names and reaches_write(func)}
    editors: dict[str, str] = {}
    outside: dict[str, str] = {}
    for func in sorted(tools):
        seen = reaches.get(func, set())
        if func in direct:
            editors[func[1]] = "writes a file in its own body"
        elif reached := sorted(item for item in seen if item in writers):
            editors[func[1]] = f"reaches {_label(reached[0])}, which writes a project file"
        elif "project" in params[func] and (writes := sorted(item for item in seen if item in direct)):
            editors[func[1]] = f"takes project and reaches {_label(writes[0])}, which writes a file"
        if func in outside_fns or any(item in outside_fns for item in seen):
            hit = func if func in outside_fns else min(item for item in seen if item in outside_fns)
            outside[func[1]] = f"reaches {_label(hit)}, which honors OUTSIDE"
    return HookFacts(editors, {server: outside} if outside else {})
