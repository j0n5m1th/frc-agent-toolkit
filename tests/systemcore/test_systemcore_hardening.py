"""Edge cases found in review: port 1740, folder names, resumed and bounded downloads, odd device replies, and the checked address."""

import io
import types

import pytest
from envelope_helpers import j
from fastmcp.exceptions import ToolError
from systemcore_helpers import FakeRobotProgram, FakeSession

from frc_mcp_systemcore import bundle, config, logs, net, robot_state, ssh
from frc_mcp_systemcore.errors import SystemcoreError


async def call(client, name, args=None):
    return j(await client.call_tool(name, args or {}))


# ---- port 1740 is never used ----

@pytest.mark.parametrize("setting", ["ssh=1740", "nt=1740", "diag=4800,hwmon=1740"])
def test_port_1740_is_refused_in_the_ports_setting(monkeypatch, setting):
    monkeypatch.setenv("SYSTEMCORE_PORTS", setting)
    with pytest.raises(SystemcoreError, match="1740.*Driver Station"):
        config.ports()
    with pytest.raises(SystemcoreError, match="1740"):
        net.port("nt")


def test_other_ports_are_still_accepted(monkeypatch):
    monkeypatch.setenv("SYSTEMCORE_PORTS", "nt=1741,ssh=2222")
    assert config.ports() == {"nt": 1741, "ssh": 2222}


# ---- the robot guard cannot fail open ----

def test_a_control_word_without_the_blocking_fields_is_not_complete():
    assert robot_state.is_complete({"enabled": False, "fmsAttached": False, "eStop": False})
    assert not robot_state.is_complete({"eStop": False})
    assert not robot_state.is_complete({"enabled": False})
    assert not robot_state.is_complete(None)
    assert robot_state.blockers({"enabled": True}) == ["enabled"]  # a field that is set blocks, even in an incomplete word


def test_the_control_word_is_read_from_the_checked_address_not_the_name(monkeypatch):
    seen = []

    def checked(host):
        seen.append(host)
        return "127.0.0.1"

    fake = FakeRobotProgram()
    try:
        monkeypatch.setenv("SYSTEMCORE_PORTS", f"nt={fake.start(enabled=True)}")
        monkeypatch.setattr(net, "connect_address", checked)
        word = robot_state.control_word_sync("robot.invalid", 5)  # the name does not resolve: only the checked address can work
        assert word is not None and word["enabled"] is True and seen == ["robot.invalid"]
    finally:
        fake.stop()


# ---- folder names ----

@pytest.mark.parametrize(("host", "folder"), [("10.0.0.2", "10.0.0.2"), ("robot.local", "robot.local")])
def test_a_plain_host_keeps_its_folder_name(host, folder):
    assert config.safe_dirname(host) == folder


@pytest.mark.parametrize("host", ["fe80::1%usb0", "[fe80::1]", "..", "a/b\\c", "host.", "con", "a:b", "a_b"])
def test_a_host_becomes_a_folder_name_valid_everywhere(host):
    folder = config.safe_dirname(host)
    assert folder == config.safe_dirname(host)
    assert folder not in {".", ".."} and all(c.isalnum() or c in "._-" for c in folder)
    assert folder.split(".", 1)[0].lower() not in {"con", "prn", "aux", "nul"}


def test_hosts_that_sanitise_alike_get_different_folders():
    assert config.safe_dirname("a:b") != config.safe_dirname("a_b")
    assert config.safe_dirname("con") != "con"


def test_downloads_and_bundles_for_an_ipv6_host_use_a_safe_folder(tmp_path):
    session = FakeSession({"a.wpilog": b"x" * 5})
    entries = logs.list_entries(session)
    folder = config.safe_dirname("fe80::1%usb0")
    saved = logs.download(session, "fe80::1%usb0", entries, paths=["a.wpilog"], newest=None, kind=None)
    assert saved[0]["saved"] == str(tmp_path / "downloads" / folder / "a.wpilog")
    name = bundle.bundle_name("fe80::1%usb0")
    assert ":" not in name and "%" not in name and name.startswith(f"support-bundle-{folder}-")


# ---- one download budget for the whole request ----

def test_the_download_limit_covers_the_whole_request(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "max_download_bytes", lambda: 25)
    session = FakeSession({"a.wpilog": b"a" * 10, "b.wpilog": b"b" * 10, "c.wpilog": b"c" * 10})
    saved = logs.download(session, "10.0.0.2", logs.list_entries(session), paths=["a.wpilog", "b.wpilog", "c.wpilog"], newest=None, kind=None)
    assert [("saved" in s) for s in saved] == [True, True, False]
    assert "SYSTEMCORE_MAX_DOWNLOAD_MB" in saved[2]["err"]
    assert not (tmp_path / "downloads" / "10.0.0.2" / "c.wpilog").exists()


def test_a_file_being_written_is_copied_but_not_remembered_as_downloaded(tmp_path):
    session = FakeSession({"a.wpilog": b"a" * 10, "b.wpilog": b"b" * 10}, active="/home/systemcore/logs/b.wpilog\n")
    saved = logs.download(session, "10.0.0.2", logs.list_entries(session), paths=["a.wpilog", "b.wpilog"], newest=None, kind=None)
    assert saved[1]["active"] is True and "active" not in saved[0]
    from frc_mcp_systemcore import state
    assert state.downloaded("10.0.0.2/a.wpilog") == 10 and state.downloaded("10.0.0.2/b.wpilog") is None


# ---- Session.get ----

class _Attr:
    def __init__(self, size, mtime):
        self.st_size, self.st_mtime = size, mtime


class _Remote(io.BytesIO):
    def __init__(self, data, seeks):
        super().__init__(data)
        self.seeks = seeks

    def seek(self, pos, whence=0):
        self.seeks.append(pos)
        return super().seek(pos, whence)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Sftp:
    """A remote file that says it is `size` bytes but holds `data` (so it can be longer, like a log still being written)."""

    def __init__(self, data, size=None, mtime=100.0):
        self.data, self.size, self.mtime, self.seeks = data, len(data) if size is None else size, mtime, []

    def stat(self, remote):
        return _Attr(self.size, self.mtime)

    def open(self, remote, mode):
        return _Remote(self.data, self.seeks)


def _session(sftp):
    session = ssh.Session(types.SimpleNamespace(), "10.0.0.2", False)
    session._sftp = sftp
    return session


def test_get_reads_only_the_size_it_saw_at_the_start(tmp_path):
    session = _session(_Sftp(b"0123456789" * 3, size=10))
    assert session.get("/r", tmp_path / "f.wpilog") == 10
    assert (tmp_path / "f.wpilog").read_bytes() == b"0123456789"
    assert not list(tmp_path.glob("*.part*"))  # the partial copy and its sidecar are gone


def test_a_partial_copy_is_resumed_only_when_the_remote_file_is_unchanged(tmp_path):
    data = b"abcdefghij"
    first = _Sftp(data)
    session = _session(first)
    part = tmp_path / "f.wpilog.part"
    part.write_bytes(data[:4])
    (tmp_path / "f.wpilog.part.meta").write_text('{"size": 10, "mtime": 100.0}', encoding="utf-8")
    session.get("/r", tmp_path / "f.wpilog")
    assert first.seeks == [4] and (tmp_path / "f.wpilog").read_bytes() == data


@pytest.mark.parametrize("meta", [None, '{"size": 10, "mtime": 50.0}', '{"size": 99, "mtime": 100.0}', "not json"])
def test_a_partial_copy_of_a_changed_or_unknown_file_starts_over(tmp_path, meta):
    data = b"abcdefghij"
    remote = _Sftp(data)
    (tmp_path / "f.wpilog.part").write_bytes(b"XXXX")  # stale bytes from some other version of the file
    if meta is not None:
        (tmp_path / "f.wpilog.part.meta").write_text(meta, encoding="utf-8")
    _session(remote).get("/r", tmp_path / "f.wpilog")
    assert remote.seeks == [] and (tmp_path / "f.wpilog").read_bytes() == data


def test_get_refuses_a_file_over_the_limit_before_writing(tmp_path):
    with pytest.raises(SystemcoreError, match="download limit"):
        _session(_Sftp(b"x" * 10)).get("/r", tmp_path / "f.wpilog", max_bytes=9)
    assert list(tmp_path.iterdir()) == []


def test_a_full_size_leftover_part_is_not_trusted_as_complete(tmp_path):
    data = b"abcdefghij"
    remote = _Sftp(data)
    (tmp_path / "f.wpilog.part").write_bytes(b"XXXXXXXXXX")  # same length, wrong bytes, leftover from a crash after the sidecar
    (tmp_path / "f.wpilog.part.meta").write_text('{"size": 10, "mtime": 100.0}', encoding="utf-8")
    _session(remote).get("/r", tmp_path / "f.wpilog")
    assert remote.seeks == [] and (tmp_path / "f.wpilog").read_bytes() == data


def test_a_remote_file_that_ends_early_is_reported_as_shrunk(tmp_path):
    with pytest.raises(SystemcoreError, match="ended after 4 of 10 bytes"):
        _session(_Sftp(b"abcd", size=10)).get("/r", tmp_path / "f.wpilog")
    assert not (tmp_path / "f.wpilog").exists()


def test_get_refuses_when_the_disk_has_no_room(tmp_path, monkeypatch):
    monkeypatch.setattr(ssh.shutil, "disk_usage", lambda path: types.SimpleNamespace(free=3))
    with pytest.raises(SystemcoreError, match="Not enough disk space"):
        _session(_Sftp(b"x" * 10)).get("/r", tmp_path / "f.wpilog")
    assert not (tmp_path / "f.wpilog").exists()


# ---- device replies of the wrong shape ----

async def test_a_reply_of_the_wrong_shape_costs_only_its_own_area(client, device, fake_ssh):
    device.routes[("GET", "/api/disk/info")] = {"disks": [{"mountpoint": "/"}]}  # no sizes
    device.routes[("GET", "/api/time")] = {"epoch_ms": 0, "uptime_sec": "soon"}
    out = await call(client, "systemcore_info")
    assert "unexpected reply" in out["errors"]["disk"] and "unexpected reply" in out["errors"]["time"]
    assert out["team"] == 9999 and out["emmc"]["status"] == "good" and out["cpu"]["cores"] == 4


async def test_a_deeper_area_with_odd_entries_still_answers(client, device, fake_ssh):
    device.routes[("GET", "/api/network/addresses")] = {"hostname": "robot", "addresses": [{"ip": "1.2.3.4"}]}
    device.routes[("GET", "/api/usb")] = {"devices": [{"vendor_id": "cafe"}]}
    device.routes[("GET", "/api/i2c")] = {"buses": [{"bus_number": 1}]}
    network = await call(client, "systemcore_info", {"area": "network"})
    assert network["hostname"] == "robot" and "addresses" in network["errors"] and "interfaces" not in network
    hardware = await call(client, "systemcore_info", {"area": "hardware"})
    assert hardware["usb"] == ["cafe:None None"] and "i2c" in hardware["errors"]


# ---- names that come from the caller or the device ----

@pytest.mark.parametrize("service", ["-x", ".hidden", "@a", "_a"])
def test_a_journal_unit_must_start_with_a_letter_or_digit(service):
    with pytest.raises(SystemcoreError, match="systemd unit name"):
        logs.journal_command(10, service, None, 0)


def test_a_normal_unit_name_is_accepted():
    assert logs.journal_command(10, "limelight_hwmon", None, 0).endswith("-u limelight_hwmon")
    assert logs.journal_command(10, "getty@tty1.service", None, 0).endswith("-u getty@tty1.service")


@pytest.mark.parametrize("job_id", ["jöb1", "１２３", "a b", "x" * 65, ""])
async def test_a_job_id_that_is_not_plain_ascii_is_refused(client, device, job_id):
    device.routes[("POST", "/api/support/generate")] = {"jobId": job_id}
    with pytest.raises(ToolError, match="did not return a job id"):
        await call(client, "systemcore_bundle", {"symptoms": "x"})


def test_one_file_that_fails_mid_download_keeps_the_files_already_saved(tmp_path):
    class Failing(FakeSession):
        def get(self, remote, destination, max_bytes=None):
            if remote.endswith("b.wpilog"):
                raise SystemcoreError("grew past the limit while copying")
            return super().get(remote, destination, max_bytes=max_bytes)

    session = Failing({"a.wpilog": b"a" * 10, "b.wpilog": b"b" * 10, "c.wpilog": b"c" * 10})
    saved = logs.download(session, "10.0.0.2", logs.list_entries(session), paths=["a.wpilog", "b.wpilog", "c.wpilog"], newest=None, kind=None)
    assert [("saved" in s) for s in saved] == [True, False, True] and "grew past" in saved[1]["err"]
    from frc_mcp_systemcore import state
    assert state.downloaded("10.0.0.2/a.wpilog") == 10 and state.downloaded("10.0.0.2/c.wpilog") == 10  # the saved ones are remembered


def test_a_word_that_says_enabled_but_lacks_a_field_still_comes_back_from_the_real_read(monkeypatch):
    """control_word_sync must hand back what it decoded: the guard blocks on `enabled` first and only then treats a partial word as unknown."""
    from frc_mcp_wpilib.schema import structs

    fake = FakeRobotProgram()
    try:
        monkeypatch.setenv("SYSTEMCORE_PORTS", f"nt={fake.start(enabled=True)}")
        monkeypatch.setattr(structs.Registry, "decode", lambda self, type_name, raw: {"enabled": True})  # a schema variant without fmsAttached
        word = robot_state.control_word_sync("127.0.0.1", 5)
        assert word == {"enabled": True} and robot_state.blockers(word) == ["enabled"]
    finally:
        fake.stop()
