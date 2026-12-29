# Live practice robot

A student with no robot starts the practice robot, points the live server at it, and asks what the robot is doing now: which topics exist, what a value is, and what the Auto Chooser says.

## Sub-features

- `live-start` starts the practice robot and leaves it running.
- `live-check` confirms the live server can connect, from the terminal, without an assistant.
- `live-topics` lists the robot's topics.
- `live-values` reads current values such as gain and arm angle.
- `live-chooser` reads the Auto Chooser widget as one object.

## How to get to it (user POV)

- In a second terminal, run `frc-mcp demo robot` and leave that window open. The default listen port is 5810.
- In Claude Code, ask "what topics does the robot have?" or "what is the arm angle?" with the `nt4` server on.
- Without an assistant, run `frc-mcp nt4 check --host localhost --port 5810`.
- From a clone, put `uv run --project plugins/frc --python 3.13` in front of those commands. Verification uses a free port instead of 5810 so it does not collide with a robot the user already started.

## Driving it with functional_tests

Preconditions:

- Launch has printed `READY` and `FRC_VERIFY_RUN_ID` is exported.
- Doctor has printed `DOCTOR_OK`.
- This run's practice robot is listening on the port in `state.json`.
- `NT4_READ_ONLY=1` for the MCP session.

- **Confirm the robot is reachable.** From a terminal, check the connection. Run `uv run --project plugins/frc --python 3.13 frc-mcp nt4 check --host 127.0.0.1 --port <port>` with this run's port. Exit code `0`, stdout contains `Connected. Discovered`.
- **Drive the live feature.** Run `uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/drive.py live-robot`. The helper starts `mcp-wpilib-nt4` over stdio through `functional_tests.harness.client`.
- **Connect.** The assistant connects. MCP `nt4_connection` with `{}`. Reply has `"connected": true`.
- **List topics.** The user asks what topics the robot has. MCP `nt4_list_topics` with `{"prefix": "/Fake/", "limit": 100}`. Reply `topics` includes `/Fake/Elevator/Current`, `/Fake/Arm/Angle`, and `/Fake/Tunable/Gain`.
- **Read values.** The user asks for the gain and arm angle. MCP `nt4_get_values` with `{"topics": ["/Fake/Tunable/Gain", "/Fake/Arm/Angle"]}`. `/Fake/Tunable/Gain` value is `2.0`. `/Fake/Arm/Angle` is a number.
- **Read the chooser.** The user asks what the Auto Chooser says. MCP `nt4_get_widgets` with `{"bases": ["/Fake/Auto Chooser"]}`. Reply text includes `Left`, `Center`, and `Right`.
- **Disconnect.** MCP `nt4_connection` with `{"action": "disconnect"}`. Reply has no `EXC`.
- **Proof.** `drive.py` writes `live-robot.json` and `live-robot.txt` under `<temp>/frc-agent-toolkit-verify-proof/<run-id>/`, where `<temp>` is `tempfile.gettempdir()` (`/tmp` when `TMPDIR` is unset on Linux). Both files show the CLI check and each MCP reply. Success prints `DRIVE_OK feature=live-robot`.

## Gotchas

- Ready is the listening line plus a successful `nt4 check`, not merely a live PID. A robot that bound the port but has not published topics is not usable.
- Port 5810 is the student default. Verification must use this run's free port. Driving 5810 can attach to someone else's practice robot.
- `frc-mcp doctor` skips `nt4` on purpose. A skipped doctor line is not a live-robot proof.
- Gain `2.0` is a practice-robot constant. A different number means the client is not talking to this run's demo robot.
- The practice robot stands in for a real robot. A passing run does not prove radio links, a Systemcore, or team robot code.
- If `nt4 check` cannot connect, report failure with the command and stdout. Do not switch to reading topics through ntcore directly and call that the user path.
