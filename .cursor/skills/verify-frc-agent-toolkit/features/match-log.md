# Match log review

A student writes or copies a `.wpilog`, opens it with the log server, and asks what happened in the match: length, enabled periods, a value at a time, battery sag, elevator spikes, and error text.

## Sub-features

- `log-write` creates the practice log in the folder the server is allowed to read.
- `log-check` confirms from the terminal that the file opens and shows auto and teleop.
- `log-list` lists logs the server may read.
- `log-open` opens one log and shows duration and enabled phases.
- `log-query` answers value, summary, condition, and text questions.
- `log-close` closes the log when the review is done.

## How to get to it (user POV)

- In the project folder, run `frc-mcp demo log`. It writes `practice.wpilog` in the current folder.
- Ask "what happened in practice.wpilog?" with the `wpilog` server on. Claude Code must be open in the folder that holds the log, or `WPILOG_DIR` must name that folder.
- Without an assistant, run `frc-mcp wpilog check practice.wpilog`.
- `--scenario brownout` writes the same match with a battery sag. The default practice log is the clean 30 s match.

## Driving it with functional_tests

Preconditions:

- Launch has written `<scratch>/logs/practice.wpilog`.
- Doctor has printed `DOCTOR_OK`.
- `WPILOG_DIR` for this drive is this run's logs folder, not the repository root.

- **Confirm the file is readable.** From the toolkit repo root, set `WPILOG_DIR` to this run's logs folder, then run `uv run --project plugins/frc --python 3.13 frc-mcp wpilog check practice.wpilog`. Exit code `0`. Stdout contains `30.0 s`, `enabled in auto: 2.0 s to 17.0 s`, and `enabled in teleop: 19.0 s to 29.0 s`.
- **Drive the log feature.** Run `uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/drive.py match-log`. The helper starts `mcp-wpilib-wpilog` over stdio through `functional_tests.harness.client`.
- **List logs.** The user asks which logs are available. MCP `wpilog_list` with `{}`. Reply `logs` includes `practice.wpilog`.
- **Open the log.** The user opens the practice match. MCP `wpilog_open` with `{"path": "practice.wpilog"}`. Reply `log` is `l1`, `duration_s` is `30.0`, and enabled modes are `auto` then `teleop`.
- **Read a value at a time.** The user asks for the arm angle at 2.5 s. MCP `wpilog_get_values` with `{"topics": ["/Fake/Arm/Angle", "/Fake/Drive/Pose"], "at_ms": 2500}`. Arm angle is within `0.5` of `30`.
- **Summarize battery.** The user asks for the lowest battery voltage. MCP `wpilog_query` with `{"topics": ["/Fake/Battery/Voltage"], "reduce": "summary"}`. `min` is within `1e-6` of `11.475`.
- **Find elevator spikes.** The user asks when elevator current went over 40 A in auto. MCP `wpilog_when` with `{"topic": "/Fake/Elevator/Current", "op": ">", "value": 40, "align": "auto", "since_ms": 0, "until_ms": 15000}`. `n` is `3`.
- **Search errors.** The user searches for ERROR. MCP `wpilog_text` with `{"name_contains": "ERROR"}`. `n` is `1` and the item time is `22000.0` ms.
- **Close the log.** MCP `wpilog_close` with `{}`. Reply has no `EXC`.
- **Proof.** `drive.py` writes `match-log.json` and `match-log.txt` under the proof directory. Success prints `DRIVE_OK feature=match-log`.

## Gotchas

- The log server reads `WPILOG_DIR` or the folder it started in. Checking from the repository root without `WPILOG_DIR` looks in the wrong place and is not a failed product.
- Times in tool replies are milliseconds after time zero. The CLI `check` output uses seconds. Do not mix the two in an assertion.
- The practice log is a stand-in for a real match log. A passing run does not prove a team's AdvantageKit log, a USB stick, or a Driver Station `.dslog`.
- If `practice.wpilog` is missing, report failure. Do not rebuild expected answers from memory and skip opening the file.
- Leave `wpilog_close` in the journey. An open log at the end is leftover state, even when the answers were right.
