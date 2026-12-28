# Setup check

A student or mentor checks that the toolkit is installed and that each local server can see its folder, without connecting to a robot. `frc-mcp doctor` looks only at this computer. Each server also has its own `check` command.

## Sub-features

- `setup-help` prints the `frc-mcp` commands and the installed server keys.
- `setup-doctor` runs the local doctor and reports ok, failed, and skipped servers.
- `setup-wpilog` checks that the log server can see the practice log.
- `setup-sim` checks that the simulation server can see a WPILib project.
- `setup-vscode` checks that the VS Code server can see a WPILib project.

## How to get to it (user POV)

- Run `frc-mcp --help` to see servers, `doctor`, and `demo`.
- A student runs `frc-mcp doctor` in the robot project folder. Optional CTRE tools that are not installed show as FAILED; that is normal. Verification drives still run every command from the toolkit repository root and pass project folders through `SIM_PROJECT_DIR` / `VSCODE_PROJECT_DIR` / `WPILOG_DIR`.
- Run `frc-mcp wpilog check`, `frc-mcp sim check`, or `frc-mcp vscode check` for one server.
- `frc-mcp nt4 check`, `systemcore check`, `ctre-diag check`, and `ctre-caniv check` talk to a robot or device. Doctor skips those.

## Driving it with functional_tests

Preconditions:

- Launch and Doctor have succeeded for this run.
- Stay in the toolkit repository root. Do not `cd` into the scratch project; the drive commands are repo-relative.
- This run's practice project is at `<scratch>/project`.
- This run's practice log is at `<scratch>/logs/practice.wpilog`.

- **Ask what the command can do.** Run `uv run --project plugins/frc --python 3.13 frc-mcp --help`. Exit code `0`. Stdout contains `frc-mcp doctor` and `demo robot|log`.
- **Drive the setup feature.** Run `uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/drive.py setup-check`.
- **Run doctor.** Run `uv run --project plugins/frc --python 3.13 frc-mcp doctor`. Stdout starts with `frc-mcp doctor: looking at this computer only`. It reports `wpilog` and `jfr` as ok and `nt4` as skipped, ignoring column padding. Pass only when the exit code is `0`, or when it is `1` and every FAILED server is one of `ctre-owlet`, `ctre-passerine`, `sim`, `vscode`.
- **Check the practice log.** Set `WPILOG_DIR` to this run's logs folder, then run `uv run --project plugins/frc --python 3.13 frc-mcp wpilog check practice.wpilog`. Exit code `0` and stdout contains the practice-log duration `30.0 s`.
- **Check simulation setup.** Set `SIM_PROJECT_DIR` to this run's project folder, then run `uv run --project plugins/frc --python 3.13 frc-mcp sim check`. Exit code `0` and stdout contains `would run:`.
- **Check the VS Code server setup.** Set `VSCODE_PROJECT_DIR` to this run's project folder, then run `uv run --project plugins/frc --python 3.13 frc-mcp vscode check`. Exit code `0` and stdout contains `(team `.
- **Proof.** `drive.py` writes `setup-check.json` and `setup-check.txt` with each command's exit code and stdout. Success prints `DRIVE_OK feature=setup-check`.

## Gotchas

- Doctor FAILED for `ctre-owlet` or `ctre-passerine` on a machine without those tools is expected. Do not install CTRE tools just to make doctor exit 0.
- Doctor FAILED for `sim` or `vscode` when the current folder is the toolkit repo is expected: the repo is not a robot project. That doctor miss does not skip the later drive steps. Point `SIM_PROJECT_DIR` and `VSCODE_PROJECT_DIR` at this run's scratch project and require those checks to exit 0.
- Doctor skipping `nt4` is not proof that the practice robot is reachable. Use `frc-mcp nt4 check --host 127.0.0.1 --port <port>`.
- `sim check` and `vscode check` need a JDK the project can use. If Java is missing, report failure with the check output. Do not skip the check and mark the feature verified.
- Do not run `systemcore check` or `ctre-diag check` against a discovered real device during a default verification run.
