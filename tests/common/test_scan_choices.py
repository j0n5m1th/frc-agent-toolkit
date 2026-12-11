"""A number behind a flag was chosen by a conventional leaf or an explicit name.

A word in a name is not a choice. `assert_chosen` is the check: it fails on the substring guess `LINK` used on master
(`packetloss`, `tripti`, `cpu`+`util` anywhere in the name) and on the CAN utilization guess from before PR #7
(`can`+`util`, commit 9bad5d4). The scan now uses the same Choice as the battery, so the check passes.
"""

import pytest

from frc_mcp_wpilib.scan import ScanContext, plan, run
from frc_mcp_wpilib.scan_loop_can import COUNTERS, counter_topics
from frc_mcp_wpilib.scan_roles import (
    LINK_SIGNALS,
    ScanError,
    ScanTopic,
    leaf_and_parents,
    link_choices,
)

ALLOWED = ("convention", "explicit")
# The words the old pickers required, copied from scan.py on master and from scan_queries.py before 489a00c.
MASTER_LINK = (("packet_loss_pct", ("packetloss",)), ("trip_ms", ("tripti",)), ("cpu_pct", ("cpu", "util")))
OLD_CAN = ("can", "util")  # ("can_util_pct", ("can", "util"), 80.0) in LINK before PR #7


def assert_chosen(by: str, topic: str) -> None:
    """Every flagged numeric topic was chosen by a convention or an explicit name."""
    assert by in ALLOWED, f"{topic} chosen by {by!r}, not convention or explicit"


def substring_pick(topics: list[ScanTopic], *words: str) -> list[ScanTopic]:
    """Master's `_pick`: numeric topics whose name holds every word, most updates first."""
    found = [t for t in topics if t.is_numeric and all(w in t.name.lower() for w in words)]
    return sorted(found, key=lambda t: (-t.updates, t.name))


def choice_by(topic: ScanTopic, leaves: tuple[str, ...], *, parent_has: str | None = None) -> str:
    """`convention` only for a published leaf (and, for CAN, a parent path that contains `parent_has`). Anything else is a substring guess."""
    leaf, parents = leaf_and_parents(topic.name)
    if leaf in leaves and (parent_has is None or any(parent_has in p for p in parents)):
        return "convention"
    return "substring"


def topic(name: str, updates: int = 1, type_str: str = "double") -> ScanTopic:
    return ScanTopic(name, type_str, updates)


def test_the_check_fails_on_the_link_substring_guess_and_the_old_can_guess():
    """The busier look-alike is what the old pick used, and the check rejects it. A real leaf still passes."""
    leaves = {signal.label: signal.leaves for signal in LINK_SIGNALS}
    lookalikes = {
        "packet_loss_pct": (topic("/DSLog/PacketLoss", 5), topic("/Robot/PacketLossEstimate", 100)),
        "trip_ms": (topic("/DSLog/TripTimeMS", 5), topic("/Net/RoundTripTime", 100)),
        "cpu_pct": (topic("/DSLog/CPUUtilization", 5), topic("/Robot/CpuUtilEstimate", 100)),
    }
    for label, words in MASTER_LINK:
        real, guess = lookalikes[label]
        picked = substring_pick([real, guess], *words)[0]
        assert picked.name == guess.name  # more updates, and the words are in the name: master would flag this
        with pytest.raises(AssertionError, match="not convention or explicit"):
            assert_chosen(choice_by(picked, leaves[label]), picked.name)
        choice = link_choices([real, guess], {t.name: t for t in (real, guess)})[label]
        assert choice.by == "convention" and choice.topics[0].name == real.name
        assert_chosen(choice.by, choice.topics[0].name)

    util_leaves = tuple(name for name, role in COUNTERS.items() if role == "util")
    real_can, guessed_can = topic("/SystemStats/CANBus/Utilization", 5), topic("/Vision/scanUtilization", 100)
    picked = substring_pick([real_can, guessed_can], *OLD_CAN)[0]
    assert picked.name == guessed_can.name  # "can" and "util" sit inside scanUtilization
    with pytest.raises(AssertionError, match="not convention or explicit"):
        assert_chosen(choice_by(picked, util_leaves, parent_has="can"), picked.name)
    assert choice_by(real_can, util_leaves, parent_has="can") == "convention"
    buses = counter_topics([real_can, guessed_can])
    assert list(buses) == ["/SystemStats/CANBus"] and buses["/SystemStats/CANBus"]["util"].name == real_can.name


def test_every_flagged_numeric_topic_has_chosen_by_of_convention_or_explicit():
    """Battery and the three link numbers, each over its limit. Look-alikes are busier, so a substring pick would have flagged them."""
    topics = [
        topic("/SystemStats/BatteryVoltage", 5), topic("/SystemStats/UserVoltage5V", 100),
        topic("/DSLog/PacketLoss", 5), topic("/Robot/PacketLossEstimate", 100),
        topic("/DSLog/TripTimeMS", 5), topic("/Net/RoundTripTime", 100),
        topic("/DSLog/CPUUtilization", 5), topic("/Robot/CpuUtilEstimate", 100),
        topic("/Vision/scanUtilization", 200),
    ]
    values = {
        "/SystemStats/BatteryVoltage": 5.5, "/SystemStats/UserVoltage5V": 5.0,
        "/DSLog/PacketLoss": 40.0, "/Robot/PacketLossEstimate": 90.0,
        "/DSLog/TripTimeMS": 250.0, "/Net/RoundTripTime": 400.0,
        "/DSLog/CPUUtilization": 10.0, "/Robot/CpuUtilEstimate": 95.0,
        "/Vision/scanUtilization": 95.0,
    }
    known = {t.name: t for t in topics}
    out = run(plan(topics, [], known, cpu="/Robot/CpuUtilEstimate"), {name: [(0, value)] for name, value in values.items()},
              ScanContext(end_us=1_000_000, duration_s=1.0, origin_us=0, label="start", windows=((0, 1_000_000),)))
    link = out["link"]
    flagged = []
    for flag in out["flags"]:
        if "battery fell" in flag:
            flagged.append((out["battery"]["topic"], out["battery"]["chosen_by"]))
        else:
            label = next(name for name in ("packet_loss_pct", "trip_ms", "cpu_pct") if name in flag)
            flagged.append((link["from"][label], link["chosen_by"][label]))
    assert [topic for topic, _ in flagged] == ["/SystemStats/BatteryVoltage", "/DSLog/PacketLoss", "/DSLog/TripTimeMS", "/Robot/CpuUtilEstimate"]
    for name, by in flagged:
        assert_chosen(by, name)
    assert {by for _, by in flagged} == {"convention", "explicit"}
    assert link["others"]["cpu_pct"] == ["/DSLog/CPUUtilization"]  # the conventional leaf, listed because the caller named another
    assert "PacketLossEstimate" not in str(link["from"]) and "RoundTripTime" not in str(link["from"])
    assert "can_bus" not in out and not any("scanUtilization" in flag for flag in out["flags"])


def test_a_suggestive_link_name_is_listed_and_not_flagged():
    topics = [topic("/Robot/PacketLossEstimate", 40), topic("/Net/RoundTripTime", 30), topic("/Robot/CpuUtilEstimate", 20)]
    rows = {t.name: [(0, 250.0)] for t in topics}  # over every link limit, so a substring pick would flag
    out = run(plan(topics, [], {t.name: t for t in topics}), rows, ScanContext(end_us=1_000_000, duration_s=1.0, origin_us=0, label="start"))
    assert out["link"]["checked"] is False
    assert out["link"]["candidates"] == {
        "packet_loss_pct": ["/Robot/PacketLossEstimate"], "trip_ms": ["/Net/RoundTripTime"], "cpu_pct": ["/Robot/CpuUtilEstimate"],
    }
    assert "not used" in out["link"]["hint"] and not any("peaked" in flag for flag in out["flags"])


def test_the_busiest_conventional_leaf_is_used_and_the_other_is_named():
    topics = [topic("/DSLog/CPUUtilization", 5), topic("/SystemStats/CPUUtilization", 50), topic("/Robot/CpuUtilEstimate", 80)]
    choice = link_choices(topics, {t.name: t for t in topics})["cpu_pct"]
    assert choice.by == "convention" and choice.topics[0].name == "/SystemStats/CPUUtilization"
    assert choice.others == ["/DSLog/CPUUtilization"]  # the look-alike is not listed once a leaf matched


def test_a_named_link_topic_must_exist_and_be_a_number():
    known = {"/Robot/Flag": topic("/Robot/Flag", type_str="boolean")}
    with pytest.raises(ScanError, match="not among the topics"):
        link_choices([], known, packet_loss="/No/Such")
    with pytest.raises(ScanError, match="must be a number"):
        link_choices([], known, trip="/Robot/Flag")
