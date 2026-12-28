"""Compressed logs (`.wpilogxz`, AdvantageKit 27): the same answers as the plain log, and safe with cut, damaged, huge or wrong files."""

import lzma
import os

import pytest
from fastmcp import Client
from log_builder import build_sample_log
from test_wpilog_cut_short import check_open

from frc_mcp_wpilib.wpilog_writer import LogWriter
from frc_mcp_wpilog import config, logfile, store, xzlog
from frc_mcp_wpilog.errors import WPILogError
from frc_mcp_wpilog.logfile import PRELOAD_ROWS_PER_TOPIC, LogFile, load
from frc_mcp_wpilog.overview import overview
from frc_mcp_wpilog.spec import SPEC

mcp, _ = SPEC.load()


def noisy_log() -> bytes:
    """A log that does not compress to almost nothing, with one topic too busy to be kept while indexing."""
    w = LogWriter()
    e = w.start("/x", "double", "", 0)
    for i in range(PRELOAD_ROWS_PER_TOPIC + 500):
        w.append(e, (i * 7919 % 10007) / 7, 20_000 * (i + 1))
    return w.to_bytes()


def packed(tmp_path, data: bytes, name: str = "match.wpilogxz"):
    path = tmp_path / name
    path.write_bytes(lzma.compress(data, preset=0))
    return path


def answers(log: LogFile) -> dict:
    """Everything the log tools work from."""
    return {"topics": log.topics, "schemas": log.schemas, "span": (log.start_us, log.end_us), "records": log.records, "skipped": log.skipped_reasons,
            "cut": log.cut_short, "rows": {name: list(rows) for name, rows in log.rows(list(log.topics)).items()}}


@pytest.mark.parametrize("name", ["match.wpilogxz", "MATCH.WPILOGXZ", "match.wpilog.xz"])
def test_a_compressed_log_gives_the_same_answers_as_the_plain_one(tmp_path, name):
    for data in (build_sample_log(tmp_path / "plain.wpilog").read_bytes(), noisy_log()):
        (tmp_path / "plain.wpilog").write_bytes(data)
        plain, compressed = load(tmp_path / "plain.wpilog"), load(packed(tmp_path, data, name))
        assert answers(compressed) == answers(plain)
        assert not compressed.not_closed
        assert compressed.size_bytes == (tmp_path / name).stat().st_size  # the size shown is the file's, not the unpacked one
        same = {k: v for k, v in overview(compressed, "l1").items() if k not in ("file", "size_mb")}
        assert same == {k: v for k, v in overview(plain, "l1").items() if k not in ("file", "size_mb")}


async def test_every_tool_reply_is_the_same_for_the_compressed_log(tmp_path, monkeypatch):
    data = build_sample_log(tmp_path / "plain.wpilog").read_bytes()
    packed(tmp_path, data)
    monkeypatch.setenv("WPILOG_DIR", str(tmp_path))
    questions = [("wpilog_topics", {"counts": True}), ("wpilog_get_values", {"topics": ["/Fake/Drive/Pose", "/Fake/Arm/Angle"], "at_ms": 3000}),
                 ("wpilog_query", {"topics": ["/Fake/Elevator/Current"], "align": "auto"}), ("wpilog_scan", {}), ("wpilog_text", {"name_contains": "error"}),
                 ("wpilog_when", {"topic": "/Fake/Elevator/Current", "op": ">", "value": 40})]
    replies = []
    for name in ("plain.wpilog", "match.wpilogxz"):
        store.logs.reset()
        async with Client(mcp) as client:
            await client.call_tool("wpilog_open", {"path": name})
            replies.append([(await client.call_tool(tool, args)).content[0].text for tool, args in questions])
    assert replies[0] == replies[1]


def test_a_log_cut_off_by_a_power_loss_keeps_what_was_before_the_cut(tmp_path):
    data = noisy_log()
    path = packed(tmp_path, data)
    whole = path.read_bytes()
    kept = []
    for part in (0.3, 0.6, 0.95):
        path.write_bytes(whole[:int(len(whole) * part)])
        log = load(path)
        got = bytes(log._data)
        assert data.startswith(got) and log.not_closed
        check_open(log, got, len(got))  # cut_short, the counts and the rows all follow from the bytes that were readable
        assert "warnings" in overview(log, "l1")
        kept.append(log.records)
    assert 0 < kept[0] < kept[1] < kept[2]


def recording(data: bytes) -> bytes:
    """What is on disk while a log is recorded: everything written so far is readable, and the stream has no end."""
    packer = lzma.LZMACompressor(preset=0)
    stream = packer.compress(data) + packer.flush()
    unpacker = lzma.LZMADecompressor()
    low, high = 0, len(stream)  # the shortest start of the stream that already holds all the data
    while low < high:
        middle = (low + high) // 2
        if len(lzma.LZMADecompressor().decompress(stream[:middle])) == len(data):
            high = middle
        else:
            low = middle + 1
    assert unpacker.decompress(stream[:low]) == data and not unpacker.eof
    return stream[:low]


def test_a_log_still_being_recorded_opens_without_being_called_cut_short(tmp_path):
    data = build_sample_log(tmp_path / "plain.wpilog").read_bytes()
    path = tmp_path / "live.wpilogxz"
    path.write_bytes(recording(data))
    log = load(path)
    assert log.not_closed and not log.cut_short and log.records == load(tmp_path / "plain.wpilog").records
    assert any("never closed" in w for w in overview(log, "l1")["warnings"])
    path.write_bytes(path.read_bytes() + b"\x00")  # the robot writes on
    assert not log.is_current() and not log.is_replaced()  # growth is not replacement: the open log still answers
    assert log.rows(["/Fake/Arm/Angle"])["/Fake/Arm/Angle"]


def test_only_the_bytes_the_file_had_when_it_was_opened_are_read(tmp_path):
    path = packed(tmp_path, noisy_log())
    half = path.stat().st_size // 2
    assert not xzlog.unpack(path, half, 2**30).ended  # the rest of the file was written after the size was taken


def test_a_damaged_log_keeps_what_came_before_the_damage(tmp_path):
    data = noisy_log()
    path = packed(tmp_path, data)
    broken = bytearray(path.read_bytes())
    middle = len(broken) // 2
    broken[middle:middle + 64] = b"\xff" * 64
    path.write_bytes(broken)
    log = load(path)
    assert log.cut_short and 0 < log.records < PRELOAD_ROWS_PER_TOPIC + 500
    assert log.rows(["/x"])["/x"][0] == (20_000, 0.0)


@pytest.mark.parametrize(("content", "message"), [(b"WPILOG\x00\x01\x00\x00\x00\x00 not compressed", "not a readable XZ file"), (b"", "is empty"),
                                                  (lzma.compress(b"hello, not a log"), "not a valid WPILOG file")])
def test_a_file_that_is_not_a_compressed_log_is_refused_with_the_reason(tmp_path, content, message):
    path = tmp_path / "wrong.wpilogxz"
    path.write_bytes(content)
    with pytest.raises(WPILogError, match=message):
        load(path)


def test_a_file_cut_inside_its_first_bytes_is_refused(tmp_path):
    path = packed(tmp_path, noisy_log())
    path.write_bytes(path.read_bytes()[:20])
    with pytest.raises(WPILogError, match="cut off before its first data"):
        load(path)


def test_unpacking_stops_at_the_size_limit(tmp_path, monkeypatch):
    path = packed(tmp_path, bytes(64 * 2**20))  # 64 MB of zeros in a few kB
    assert path.stat().st_size < 2**20
    monkeypatch.setenv("WPILOG_DIR", str(tmp_path))
    monkeypatch.setenv("WPILOG_MAX_MB", "1")
    unpacked = 0
    real = lzma.LZMADecompressor

    class Counting:
        def __init__(self, *args, **kwargs):
            self._real = real(*args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._real, name)

        def decompress(self, *args):
            nonlocal unpacked
            piece = self._real.decompress(*args)
            unpacked += len(piece)
            return piece

    monkeypatch.setattr(xzlog.lzma, "LZMADecompressor", Counting)
    with pytest.raises(WPILogError, match="unpacks to more than 1 MB, over the WPILOG_MAX_MB limit"):
        load(config.resolve_log(path.name))
    assert unpacked <= 2**20 + xzlog._PIECE_BYTES  # it stopped there, it did not unpack the rest first


def test_a_file_that_asks_for_a_huge_decoder_is_refused(tmp_path):
    path = tmp_path / "big.wpilogxz"
    path.write_bytes(lzma.compress(b"WPILOG", filters=[{"id": lzma.FILTER_LZMA2, "preset": 0, "dict_size": 2**20}]))
    raw = path.read_bytes()
    assert xzlog.unpack(path, len(raw), 2**20).ended
    limited = pytest.MonkeyPatch()
    limited.setattr(xzlog, "_DECODER_BYTES", 2**20)  # below what the file asks for, instead of building a file that needs 256 MB
    try:
        with pytest.raises(WPILogError, match="needs more than 1 MB of memory to unpack"):
            xzlog.unpack(path, len(raw), 2**20)
    finally:
        limited.undo()


def test_compressed_logs_are_listed_found_by_name_and_kept_inside_the_folders(tmp_path, monkeypatch):
    folder = tmp_path / "logs"
    (folder / "event").mkdir(parents=True)
    old, new = packed(folder, noisy_log(), "akit_27-03-14_15-30-00_nhgrs_q12.wpilogxz"), packed(folder / "event", noisy_log(), "b.wpilog.xz")
    (folder / "notes.xz").write_bytes(b"x")
    os.utime(old, (1, 1))
    outside = packed(tmp_path, noisy_log(), "outside.wpilogxz")
    monkeypatch.setenv("WPILOG_DIR", str(folder))
    assert config.find_logs() == [new.resolve(), old.resolve()]
    assert config.resolve_log("b.wpilog.xz") == new.resolve() and config.resolve_log(old.name) == old.resolve()
    with pytest.raises(WPILogError, match="outside the folders"):
        config.resolve_log(str(outside))
    with pytest.raises(WPILogError, match="Only .wpilog, .wpilogxz"):
        config.resolve_log("notes.xz")


def test_reopening_a_replaced_compressed_log_reads_it_again(tmp_path):
    path = packed(tmp_path, build_sample_log(tmp_path / "plain.wpilog").read_bytes())
    log = load(path)
    packed(tmp_path, noisy_log())
    assert log.is_replaced() and set(load(path).topics) == {"/x"}
    assert logfile.load(path).is_current()
