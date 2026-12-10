"""A test must not build an expected time by counting sleeps.

Live tools stamp a value by when it arrived. ``asyncio.sleep(0.02)`` often takes about 31 ms on Windows, so a lag built on ``n * 0.02`` does not match that clock. That is what failed ``test_live_correlation_finds_the_lag`` before it was driven from ``time.monotonic``. A sleep that is the pulse itself (hold a value, leave a gap) is a different thing, and so is a timestamp written into a log. This check only flags an expected timestamp or lag.
"""

import ast

import pytest
from repo_layout import ROOT

FIX = (
    "do not compute an expected timestamp or lag as an index times a sleep duration; "
    "drive timing from time.monotonic or poll with wait_until"
)

# The body of test_live_correlation_finds_the_lag before 4231ea2 (PR #11). The signals were
# sin(n * 0.02) and sin(n * 0.02 - 0.3), and the test expected a lag of 0.3 s.
PRE_FIX_CORRELATION = """
async def test_live_correlation_finds_the_lag(client, nt_server):
    import math

    options = ntcore.PubSubOptions(sendAll=True)
    a = nt_server.getTopic("/Motor/Current").genericPublish("double", options)
    b = nt_server.getTopic("/Battery/Sag").genericPublish("double", options)
    a.set(ntcore.Value.makeDouble(0.0))
    b.set(ntcore.Value.makeDouble(0.0))
    nt_server.flush()
    await wait_for_client_sync(nt_server)

    async def drive():
        for n in range(150):
            t = n * 0.02
            a.set(ntcore.Value.makeDouble(math.sin(t * 2.0)))
            b.set(ntcore.Value.makeDouble(math.sin((t - 0.3) * 2.0)))
            nt_server.flush()
            await asyncio.sleep(0.02)

    task = asyncio.create_task(drive())
    out = j(await client.call_tool("nt4_correlate", {"a": "/Motor/Current", "b": "/Battery/Sag", "duration_s": 3.0, "max_lag_s": 0.8}))
    await task
    assert out["best_lag"]["meaning"] == "b follows a" and abs(out["best_lag"]["lag_s"] - 0.3) <= 0.2  # live times are when updates arrived, so a few tens of ms of jitter
"""

# The same test after the fix: t is elapsed time, and the 0.3 s shift is on that clock.
FIXED_CORRELATION = """
async def test_live_correlation_finds_the_lag():
    import time
    async def drive():
        start = time.monotonic()
        while (t := time.monotonic() - start) < 3.0:
            a.set(math.sin(t * 2.0))
            b.set(math.sin((t - 0.3) * 2.0))
            await asyncio.sleep(0.02)
    assert abs(out["best_lag"]["lag_s"] - 0.3) <= 0.2
"""

# n * 0.02 is meters of travel. The sleep only paces publishing.
POSE_STEP = """
async def test_pose():
    async def drive():
        for n in range(120):
            x = n * 0.02 + (1.5 if n >= 60 else 0.0)
            await asyncio.sleep(0.02)
    assert abs(out["jumps"]["largest"][0]["meters"] - 1.52) < 0.1
"""

# t = n * 0.02 shapes the samples. The assertion is overshoot, not a time.
MECHANISM_SHAPE = """
async def test_mech():
    async def drive():
        for n in range(125):
            t = n * 0.02
            d = t - 0.5
            await asyncio.sleep(0.02)
    assert 8.0 <= out["steps"]["overshoot_pct"]["max"] <= 12.5 and out["following_error"]["n"] >= 40
"""

# The sleep is the pulse width the reducer measures.
PULSE = """
async def test_pulse():
    await asyncio.sleep(0.15)
    assert 120 <= col["t_ms"][2] - col["t_ms"][1] <= 180
"""

# The timestamp is written into the log. Nothing sleeps.
LOG_TIMESTAMP = """
def test_log():
    for n in range(500):
        t = n * 0.02
        w.append(b, math.sin((t - 0.5) * 2.0), at(t))
    assert out["best_lag"]["lag_s"] == pytest.approx(0.5, abs=0.06)
"""

# Poll until a condition holds. The sleep is not a sample clock.
POLL = """
async def test_poll():
    for _ in range(100):
        if ready():
            break
        await asyncio.sleep(0.02)
    assert ready()
"""

# The expected lag is the index times the sleep, written straight into the assertion.
DIRECT_LAG = """
async def test_expected_timestamp():
    for n in range(10):
        await asyncio.sleep(0.02)
    assert out["lag_s"] == n * 0.02
"""

# An annotated binding is still the sleep duration: `t = n * dt` with `dt: float = 0.02`.
ANNOTATED_LAG = """
async def test_annotated_step():
    dt: float = 0.02

    async def drive():
        for n in range(150):
            t = n * dt
            b.set(math.sin((t - 0.3) * 2.0))
            await asyncio.sleep(dt)
    assert abs(out["best_lag"]["lag_s"] - 0.3) <= 0.2
"""

# A typed duration can still be a real pulse. Nothing multiplies an index by it.
ANNOTATED_PULSE = """
async def test_annotated_pulse():
    gap: float = 0.15
    await asyncio.sleep(gap)
    assert 120 <= col["t_ms"][2] - col["t_ms"][1] <= 180
"""

ALLOWED = (FIXED_CORRELATION, POSE_STEP, MECHANISM_SHAPE, PULSE, LOG_TIMESTAMP, POLL, ANNOTATED_PULSE)


def _number(node: ast.AST) -> float | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    return None


def _names(target: ast.AST) -> set[str]:
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, ast.Tuple | ast.List):
        found: set[str] = set()
        for elt in target.elts:
            found |= _names(elt)
        return found
    return set()


def _bound_number(node: ast.AST) -> tuple[str, float] | None:
    """``step = 0.02`` or ``step: float = 0.02``: the name and the number, when the value is a plain number."""
    target: ast.expr | None = None
    value: ast.expr | None = None
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target, value = node.targets[0], node.value
    elif isinstance(node, ast.AnnAssign):
        target, value = node.target, node.value
    if isinstance(target, ast.Name) and value is not None and (number := _number(value)) is not None:
        return target.id, number
    return None


def _aliases(nodes: list[ast.AST]) -> dict[str, float]:
    """Names assigned to one number in this test, so a sleep and a multiply can share it."""
    found: dict[str, set[float]] = {}
    for node in nodes:
        if (bound := _bound_number(node)) is not None:
            found.setdefault(bound[0], set()).add(bound[1])
    return {name: next(iter(values)) for name, values in found.items() if len(values) == 1}


def _value(node: ast.AST, aliases: dict[str, float]) -> float | None:
    if (value := _number(node)) is not None:
        return value
    if isinstance(node, ast.Name):
        return aliases.get(node.id)
    return None


def _offset(node: ast.BinOp, time_names: set[str], aliases: dict[str, float]) -> float | None:
    """The constant taken off an index-clock name in ``t - 0.3`` (a lag of 0.3 on that clock)."""
    if isinstance(node.left, ast.Name) and node.left.id in time_names:
        return _value(node.right, aliases)
    if isinstance(node.right, ast.Name) and node.right.id in time_names:
        return _value(node.left, aliases)
    return None


def _is_sleep(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and node.args and isinstance(node.func, ast.Attribute) and node.func.attr == "sleep"
            and isinstance(node.func.value, ast.Name) and node.func.value.id in {"asyncio", "time"})


def _time_name(name: str) -> bool:
    """A field the test is treating as a time: a lag, or a name in seconds or milliseconds."""
    lower = name.lower()
    if lower in {"lag", "lags", "time", "timestamp", "delay", "seconds"} or "lag" in lower or "timestamp" in lower:
        return True
    return lower.endswith(("_s", "_ms")) and not lower.endswith("_pct")


def _is_time(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute):
        return _time_name(node.attr) or _is_time(node.value)
    if isinstance(node, ast.Subscript):
        slice_node = node.slice
        named = isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str) and _time_name(slice_node.value)
        return named or _is_time(node.value)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "abs" and node.args:
        return _is_time(node.args[0])
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add | ast.Sub):
        return _is_time(node.left) or _is_time(node.right)
    return False


def _is_approx(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and (
        (isinstance(node.func, ast.Attribute) and node.func.attr == "approx")
        or (isinstance(node.func, ast.Name) and node.func.id == "approx"))


class _Clock:
    def __init__(self, nodes: list[ast.AST]) -> None:
        self.aliases = _aliases(nodes)
        self.indexes = {name for node in nodes if isinstance(node, ast.For) for name in _names(node.target)}
        self.sleeps = {value for node in nodes if _is_sleep(node) and (value := _value(node.args[0], self.aliases)) is not None and value > 0}
        self.time_names: set[str] = set()
        self.line = 0
        for node in nodes:
            value = node.value if isinstance(node, ast.Assign | ast.AnnAssign) else None
            if value is not None and self._index_times_sleep(value):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        self.time_names.add(target.id)
                        self.line = self.line or node.lineno

    def _index_times_sleep(self, node: ast.AST) -> bool:
        if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.Mult):
            return False
        left, right = node.left, node.right
        if isinstance(left, ast.Name) and left.id in self.indexes and _value(right, self.aliases) in self.sleeps:
            return True
        return isinstance(right, ast.Name) and right.id in self.indexes and _value(left, self.aliases) in self.sleeps

    def _uses_index_clock(self, node: ast.AST) -> bool:
        if self._index_times_sleep(node) or (isinstance(node, ast.Name) and node.id in self.time_names):
            return True
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add | ast.Mult | ast.Sub):
            return self._uses_index_clock(node.left) or self._uses_index_clock(node.right)
        if _is_approx(node) and node.args:
            return self._uses_index_clock(node.args[0])
        return False

    def offsets(self, nodes: list[ast.AST]) -> set[float]:
        """Constants taken off the index clock (``t - 0.3`` is a lag of 0.3 on that clock)."""
        found: set[float] = set()
        for node in nodes:
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Sub) and (value := _offset(node, self.time_names, self.aliases)) is not None:
                found.add(value)
        return found

    def expects(self, nodes: list[ast.AST]) -> tuple[set[float], bool]:
        """Numbers a test asserts as a lag or a timestamp, and whether that assertion is the index clock itself."""
        numbers: set[float] = set()
        direct = False
        for node in nodes:
            if not isinstance(node, ast.Assert):
                continue
            for part in ast.walk(node):
                if isinstance(part, ast.BinOp) and isinstance(part.op, ast.Sub):
                    numbers |= self._pair(part.left, part.right)
                    direct = direct or self._clock_pair(part.left, part.right)
                elif isinstance(part, ast.Compare) and _is_time(part.left):
                    for comp in part.comparators:
                        value = _value(comp, self.aliases)
                        if value is None and _is_approx(comp) and comp.args:
                            value = _value(comp.args[0], self.aliases)
                        if value is not None:
                            numbers.add(value)
                        direct = direct or self._uses_index_clock(comp)
        return numbers, direct

    def _pair(self, left: ast.AST, right: ast.AST) -> set[float]:
        if _is_time(left) and (value := _value(right, self.aliases)) is not None:
            return {value}
        if _is_time(right) and (value := _value(left, self.aliases)) is not None:
            return {value}
        return set()

    def _clock_pair(self, left: ast.AST, right: ast.AST) -> bool:
        return (_is_time(left) and self._uses_index_clock(right)) or (_is_time(right) and self._uses_index_clock(left))


def problems_in(tree: ast.AST, path: str) -> list[str]:
    """Lines where `path` expects a timestamp or a lag that is an index times a sleep duration."""
    found: list[str] = []
    functions: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    for node in tree.body if isinstance(tree, ast.Module) else []:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            functions.append(node)
        elif isinstance(node, ast.ClassDef):
            functions.extend(item for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef))
    for func in functions:
        nodes = list(ast.walk(func))
        clock = _Clock(nodes)
        if not clock.time_names and not clock.sleeps:
            continue
        expected, direct = clock.expects(nodes)
        if not direct and not (clock.offsets(nodes) & expected):
            continue
        if not clock.line:
            clock.line = func.lineno
        found.append(f"{path}:{clock.line}: {func.name}: {FIX}")
    return found


def scan_tests() -> list[str]:
    """Every expected timestamp or lag in `tests/` that is an index times a sleep."""
    problems: list[str] = []
    for path in sorted((ROOT / "tests").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        problems.extend(problems_in(ast.parse(text), path.relative_to(ROOT).as_posix()))
    return problems


def main() -> int:
    """The lint job runs this file. Exit 1 when a test builds an expected time from an index times a sleep."""
    problems = scan_tests()
    if problems:
        print("\n".join(problems))
        return 1
    return 0


def test_no_test_computes_an_expected_time_as_an_index_times_a_sleep():
    problems = scan_tests()
    assert problems == [], FIX + "\n" + "\n".join(problems)


def test_the_pre_fix_correlation_test_is_the_pattern_this_catches():
    found = problems_in(ast.parse(PRE_FIX_CORRELATION), "tests/nt4/integration/test_server_checks.py")
    assert found == [
        "tests/nt4/integration/test_server_checks.py:15: test_live_correlation_finds_the_lag: " + FIX,
    ]
    direct = problems_in(ast.parse(DIRECT_LAG), "snippet.py")
    assert len(direct) == 1 and direct[0].endswith(FIX) and "test_expected_timestamp" in direct[0]
    annotated = problems_in(ast.parse(ANNOTATED_LAG), "snippet.py")
    assert len(annotated) == 1 and annotated[0].endswith(FIX) and "test_annotated_step" in annotated[0]


@pytest.mark.parametrize("source", ALLOWED)
def test_a_pulse_a_pose_step_and_a_written_log_time_are_not_that_pattern(source):
    assert problems_in(ast.parse(source), "snippet.py") == []


if __name__ == "__main__":
    raise SystemExit(main())
