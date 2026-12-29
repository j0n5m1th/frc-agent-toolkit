---
name: verify-frc-agent-toolkit
description: Drive frc-agent-toolkit the way a student does — CLI (`frc-mcp`) plus the installed MCP servers over stdio — and capture proof. Use when verifying live NT4, practice logs, setup checks, robot-project tools, or default safety gates.
---

# Verify frc-agent-toolkit

This skill is for a cold agent. Follow it in order. Drive the real user path: `frc-mcp` commands and the installed MCP servers over stdio. Reuse `functional_tests/harness.py` and the practice data from `frc-mcp demo` / `evaluations/`. Do not invent a second client stack.

Primary surface: the `frc-mcp` CLI and the eleven MCP servers (`nt4`, `wpilog`, `sim`, `vscode`, `jfr`, `systemcore`, `ctre-tools`, `ctre-owlet`, `ctre-passerine`, `ctre-caniv`, `ctre-diag`). A student usually reaches those servers through Claude Code (`/mcp`, plugin skills). This skill drives the same console commands and stdio tools the plugin starts.

Other surfaces, not the default proof path: paid model evals in `evaluations/run_with_claude_code.py` and `evaluations/run_skill_evals.py` (need a Claude login and cost money); a real robot, Systemcore, CANivore, or CTRE download (`--target real`, `--host`, `--live`).

Read `features/README.md` before driving. Then open the matching feature file.

## Launch

From the repository root. Helpers are executable; invoke them with the project interpreter so Windows, Linux, and macOS all work:

```bash
uv sync --project plugins/frc --group dev --python 3.13
uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/launch.py
```

Optional: `FRC_VERIFY_RUN_ID=<id>` or `--run-id <id>` so two runs stay apart.

Launch does all of the following:

1. `uv sync --project plugins/frc --group dev --python 3.13`
2. Creates scratch at `<temp>/frc-verify/<run-id>/` (practice log, minimal WPILib project from `functional_tests.harness.make_project`, NT4 capture folder, robot log). `<temp>` is `tempfile.gettempdir()` (`/tmp` on this Linux environment; `%TEMP%` on Windows). Helpers do not depend on `TMPDIR` being set.
3. Picks a free localhost port and starts `frc-mcp demo robot --port <port> --run-id <run-id> --persistence-file <scratch>/networktables.json`. Launch writes `state.json` as soon as the robot PID exists, retries a fresh free port if the robot exits before listening, and stops that PID if Launch fails.
4. Writes `<temp>/frc-verify/<run-id>/logs/practice.wpilog` with `frc-mcp demo log`
5. Writes proof to `<temp>/frc-agent-toolkit-verify-proof/<run-id>/` (`launch.txt`, `state.json`, `demo-robot.log`)

Ready means usable, not merely that a process exists:

- The robot log contains `fake robot listening on 127.0.0.1:<port>`
- `uv run --project plugins/frc --python 3.13 frc-mcp nt4 check --host 127.0.0.1 --port <port>` exits 0 and prints `Connected. Discovered`
- From the repository root, set `WPILOG_DIR` to this run's logs folder, then run `uv run --project plugins/frc --python 3.13 frc-mcp wpilog check practice.wpilog`. Exit 0 and stdout contains `30.0 s`. Do not paste a `VAR=value` prefix if the shell is PowerShell; set the variable first. Do not paste an unquoted `<scratch>` token.

Launch prints `READY port=... pid=...` and `export FRC_VERIFY_RUN_ID=...`. Export that id for later steps.

The MCP servers themselves are stdio processes. They start when a drive opens a client; they are not left running after the client exits.

Teardown is Cleanup below. If Launch fails, run Cleanup for that run id before retrying.

Stand-in: `frc-mcp demo robot` is a local NT4 practice robot, and `frc-mcp demo log` is a made-up 30 s match. They stand in for a real robot and a real match log. Hardware, radio links, Gradle simulation of a real project, Systemcore, and CTRE devices stay unverified unless a later run uses them on purpose.

## Doctor

One read-only check. Run it after Launch and whenever a drive looks wrong:

```bash
uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/doctor.py
```

Doctor answers "is this instance worth driving?" It checks: venv Python 3.13, installed `frc-mcp` and the four `mcp-wpilib-*` scripts (`mcp-wpilib-nt4`, `mcp-wpilib-wpilog`, `mcp-wpilib-sim`, `mcp-wpilib-vscode`), `functional_tests/harness.py`, evaluations fake robot/log, this run's scratch and proof paths, practice robot PID still alive and owned by this run, `nt4 check` against this run's port, `wpilog check` against this run's log, and that `frc-mcp doctor` still reports `ok wpilog`, `ok jfr`, and `skipped nt4`.

`frc-mcp doctor` passes only when its exit code is 0, or when it exits 1 and every `FAILED` server is one of the known optional misses on a verification machine: `ctre-owlet`, `ctre-passerine`, `sim`, `vscode`. `ok wpilog` and `ok jfr` are required either way. A FAILED `wpilog` or `jfr` line is a real failure.

Doctor runs from the toolkit repo root, so `sim` and `vscode` usually FAIL there because that folder is not a robot project. That doctor miss is expected. The setup-check drive still requires `frc-mcp sim check` and `frc-mcp vscode check` to exit 0 after `SIM_PROJECT_DIR` and `VSCODE_PROJECT_DIR` point at this run's scratch project.

Doctor writes `doctor.txt` and `doctor.json` into the proof directory. Success ends with `DOCTOR_OK`.

Never drive a practice robot, port, or scratch folder that this run did not start.

## Drive

Use the feature map. Default recipe, from the repository root, after Launch and Doctor:

```bash
uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/drive.py live-robot
uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/drive.py match-log
uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/drive.py setup-check
uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/drive.py robot-project
uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/drive.py safety-defaults
```

`drive.py` imports `functional_tests.harness` (`client`, `call`, `tool_names`, `is_unknown_tool`) and starts the installed console scripts (`mcp-wpilib-nt4`, `mcp-wpilib-wpilog`, `mcp-wpilib-vscode`, `mcp-wpilib-sim`) over stdio, which is the same path `functional_tests/cli.py` uses.

Full installed-server regression (shared output folder; do not run two copies at once):

```bash
uv run --project plugins/frc --python 3.13 python functional_tests/cli.py --target fake
uv run --project plugins/frc --python 3.13 python functional_tests/cli.py nt4 --target fake
```

`--target fake` keeps Systemcore on the local fake. Do not pass `--target auto`, `--target real`, `--host`, or `--live` unless the proof is explicitly about real hardware or CTRE's website.

Paid model evals are optional and out of scope unless the user asked for them:

```bash
uv run --project plugins/frc --python 3.13 python evaluations/run_with_claude_code.py --practice-log
```

Each drive writes `<feature>.json` and `<feature>.txt` under the proof directory. Success ends with `DRIVE_OK`.

## Evidence

Proof directory (survives Cleanup):

`<temp>/frc-agent-toolkit-verify-proof/<run-id>/`

`<temp>` is `tempfile.gettempdir()`. On Linux that is usually `/tmp` even when `TMPDIR` is unset.

Typical files: `launch.txt`, `state.json`, `demo-robot.log`, `doctor.txt`, `doctor.json`, `<feature>.json`, `<feature>.txt`, `cleanup.json`.

Proof standards:

- Exercise the real user path: `frc-mcp` CLI and the installed MCP server tools. Do not call internal Python setters or pytest fixtures as a substitute for the tool.
- Capture both the action and the resulting state (command or tool name, reply JSON, CLI stdout/stderr/exit code).
- Verify side effects next to visible output (for example `wpilib_set_team` then `wpilib_info` and `.wpilib/wpilib_preferences.json`).
- Mock only at production boundaries that already isolate hardware: practice robot, practice log, `harness.make_project`, functional-test fakes for Systemcore/CTRE. Do not mock the MCP handshake or the tool replies.
- A dry-run or "read-only" claim is not proof. Observe the tool list, the unknown-tool error, and whether a value or file changed.

CLI proof includes the command, stdout, stderr, and exit code. MCP proof includes the tool name, arguments, and JSON reply.

## Cleanup

```bash
uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/cleanup.py
```

Cleanup reads this run's `state.json`, stops only `robot_pid` after confirming the command line still looks like `demo robot`, deletes only `<temp>/frc-verify/<run-id>/`, and leaves `<temp>/frc-agent-toolkit-verify-proof/<run-id>/` in place.

Never kill by process name (`pkill frc-mcp`, `killall python`). Never delete the proof directory. Never stop a practice robot or simulation you did not start.

After Cleanup, confirm the proof files still exist and that the recorded PID is gone.

## Helpers

All helpers live in `.cursor/skills/verify-frc-agent-toolkit/helpers/` and are executable. Run them from the repository root with the project interpreter:

| Helper | Invocation |
|---|---|
| Launch | `uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/launch.py` |
| Doctor | `uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/doctor.py` |
| Drive | `uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/drive.py <feature>` |
| Cleanup | `uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/cleanup.py` |
| Smoke | `uv run --project plugins/frc --group dev --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/smoke.py` |

`<feature>` is one of `live-robot`, `match-log`, `setup-check`, `robot-project`, `safety-defaults`. Always pass `--run-id <id>` from Launch output when `FRC_VERIFY_RUN_ID` is unset. Helpers can also read `<temp>/frc-verify/CURRENT`, a one-line file Launch writes with the latest run id; do not guess a run id from leftover proof folders.

## Isolation

- Each Launch gets its own run id, scratch dir, proof dir, free NT4 port, and robot PID.
- Do not use the documented default port `5810` for verification; a user's `frc-mcp demo robot` may already own it.
- pytest NT4 workers use ports 5800-5809. Do not bind those on purpose.
- `functional_tests/cli.py` writes a shared `functional_tests/.output/` folder. Two concurrent full harness runs are not isolated; serialize that command, or drive features through `drive.py`, which uses this run's scratch.
- `frc-mcp doctor` and the installed `.venv` are machine-wide for this checkout. Concurrent `uv sync` is safe; concurrent drives against the same practice-robot PID are not. One Launch, one driver.
- A real robot, a real Systemcore, USB CANivore, and CTRE's download host cannot be isolated by this skill. Refuse to drive them unless the user asked and the run is read-only where the docs require it.

When the CLI, demos, or feature map drift, update this skill and the files under `features/` so they still match the real commands.
