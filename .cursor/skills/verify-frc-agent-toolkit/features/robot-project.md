# Robot project

A student opens the assistant in a WPILib project folder and asks what the project is, changes the team number, and asks whether a simulation is already running. The VS Code server reads and edits project files. The simulation server reports idle until someone starts a sim.

## Sub-features

- `project-info` reports team, year, language, and vendordeps from the project files.
- `project-set-team` writes a new team number and the next info call shows it.
- `project-persist` leaves the new team number in `.wpilib/wpilib_preferences.json`.
- `project-sim-idle` reports that no simulation is running.

## How to get to it (user POV)

- Open Claude Code in the robot project folder so `VSCODE_PROJECT_DIR` and `SIM_PROJECT_DIR` are that folder.
- Ask "what team is this project?" or "what year is this project?" The assistant uses `wpilib_info`.
- Ask to set the team number. The assistant uses `wpilib_set_team`. Claude Code asks the person to confirm first.
- Ask "is the simulator running?" The assistant uses `sim_status`.
- Without the plugin, set `VSCODE_PROJECT_DIR` and `SIM_PROJECT_DIR` to the project folder and start `frc-mcp vscode` or `frc-mcp sim`.

## Driving it with functional_tests

Preconditions:

- Launch wrote a minimal project with team `2559`, year `2025`, language `java`, and vendordep PathplannerLib `2025.1.1`.
- Doctor has printed `DOCTOR_OK`.
- `VSCODE_ALLOW_DEPLOY` is unset. This journey does not deploy or run Gradle.
- Use a fresh Launch scratch project. If a previous `robot-project` drive already set the team to `1234`, run Cleanup and Launch again instead of retrying against the mutated folder.

- **Drive the project feature.** Run `uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/drive.py robot-project`. The helper starts `mcp-wpilib-vscode` and `mcp-wpilib-sim` over stdio through `functional_tests.harness.client`, with `VSCODE_PROJECT_DIR` and `SIM_PROJECT_DIR` set to this run's project.
- **Read project facts.** The user asks what this project is. MCP `wpilib_info` with `{}`. Reply `team` is `2559`, `year` is `2025`, `language` is `java`.
- **Set the team number.** The user sets team 1234. MCP `wpilib_set_team` with `{"team": 1234}`. Reply `team` is `1234` and `was` is `2559`.
- **Read the facts again.** MCP `wpilib_info` with `{}`. Reply `team` is `1234`.
- **Confirm the file changed.** Read `<scratch>/project/.wpilib/wpilib_preferences.json`. `teamNumber` is `1234`.
- **Ask about simulation.** The user asks whether a sim is running. MCP `sim_status` with `{}`. Reply `state` is `idle` and `nt_port_open` is `false`.
- **Proof.** `drive.py` writes `robot-project.json` and `robot-project.txt`, including the disk read. Success prints `DRIVE_OK feature=robot-project`.

## Gotchas

- The plugin uses the folder where Claude Code started. Pointing the servers at the toolkit repository is the wrong project and is not this feature.
- `wpilib_set_team` edits files. Proof needs the second `wpilib_info` and the preferences file, not only the write reply.
- This journey does not start Gradle. `sim_start` and `wpilib_run` need a real wrapper and a JDK that can build. If a later run starts a sim, stop it before Cleanup and never leave port 5810 occupied.
- The scratch project is a stand-in for a team robot project. A passing run does not prove a full WPILib build or deploy.
- If the scratch project is missing, report failure. Do not invent project facts from the helper source.
- A retry against the same scratch folder after a partial drive sees team `1234` already. That is leftover mutation, not a product regression. Launch a new run.
