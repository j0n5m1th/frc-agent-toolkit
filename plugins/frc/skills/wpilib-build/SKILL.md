---
name: wpilib-build
description: Build, test and clean robot code; manage vendordeps, team number and WPILib tools. Use for compile or test failures.
---

Needs `vscode`; if tools are missing, say which to switch back on in `/mcp`, then stop.

0. If several projects are configured, pass `project` on every call (calls without it fail).
1. Build/test: `wpilib_run` (build, test, clean, list tasks). The result is short: ok, `BUILD` line, test lines, error lines. Fix errors from those lines. `invalid source release` = wrong JDK (2027 needs Java 25); check `jdk` in `wpilib_info`. A 2026 project on 2027 will not compile until imported with the VS Code importer: say so, do not hand-edit imports.
2. Vendordeps: `wpilib_info` lists installed; `wpilib_vendordep` installs/removes from the local WPILib install (file name without `.json`). Report refused conflicts. Then rebuild.
3. `wpilib_set_team` and `wpilib_tool` (Glass, SysId, etc.) only when asked.
4. Never start a background Gradle run or daemon yourself.
5. Deploying is not here: tell the user to run `/frc-toolkit:wpilib-deploy` themselves. Simulation is not here: use wpilib-live.
6. VS Code commands with no tool (create or import a project, Debug, RioLog, update check): tell the user to run them in VS Code. Tools Shuffleboard, SmartDashboard, PathWeaver and RobotBuilder are gone in 2027; `wpilib_tool` offers Glass, SysId, OutlineViewer, DataLogTool and wpical. Map: `wpilib-project/references/2027.md`.

Cleanup: `wpilib_run` ends, or the timeout ends a hang. A `wpilib_tool` window keeps running until the user closes it: say which you opened. Gradle may leave its daemon running; leave it.
