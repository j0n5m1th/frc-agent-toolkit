# frc-agent-toolkit verification map

This directory is the maintained source for verifying the user-facing behavior of frc-agent-toolkit. Read the index before driving, then use the matching feature file as the recipe.

## Baseline preconditions

- Work from the repository root of `frc-agent-toolkit`.
- Run Launch from `.cursor/skills/verify-frc-agent-toolkit/SKILL.md` so this run has its own `FRC_VERIFY_RUN_ID`, scratch dir, free NT4 port, practice robot, `practice.wpilog`, and minimal project folder.
- Export `FRC_VERIFY_RUN_ID` from Launch output.
- Run Doctor and require `DOCTOR_OK`.
- Drive only the practice robot, log folder, and project folder recorded in this run's `state.json`.
- Keep `NT4_READ_ONLY=1` unless a feature file says otherwise. Default drives leave every `*_ALLOW_*` switch off.
- Never drive an instance that was not started by this verification run. Never bind verification to a robot already listening on port 5810.

## Driving conventions

- Start every recipe from the baseline state unless its preconditions say otherwise.
- Prefer the installed console commands and MCP tool names over internal Python APIs.
- Treat every command as literal. Keep quoted names and flags unchanged.
- Drive MCP tools through `helpers/drive.py` or through `functional_tests.harness.client` / `call`. Do not start a second, unrelated client stack.
- Use `functional_tests/cli.py --target fake` for a full installed-server pass. Do not run two copies at once: they share `functional_tests/.output/`.
- CLI checks use `uv run --project plugins/frc --python 3.13 frc-mcp ...`.
- Restore nothing in the user's real project. Mutations stay inside this run's scratch project.
- Do not remove proof artifacts during cleanup.

## Proof and skip reporting

- Capture the user action and the resulting state, not only a final success line.
- CLI proof includes the command, stdout, stderr, and exit code.
- MCP proof includes the tool name, arguments, and JSON reply.
- Mutation proof includes a read-only second view of the stored value (tool reply and file on disk).
- Record the feature ID and entry point used with every artifact.
- Report an unreachable path with the attempted command and the unmet precondition.
- Do not report a skipped entry point as verified through a different path.
- A missing precondition is a failed verification, not a reason to weaken the journey.
- Stand-in coverage: the practice robot and practice log prove the local demo path. Real robot, Systemcore, CANivore, Gradle simulation of a team project, and paid Claude evals stay unverified unless a run uses them.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. It then uses exactly four H2 sections in this order.

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with functional_tests` starts with `Preconditions:` and uses labeled bullets that pair each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

Keep implementation details out of the map. Name only user paths, stable handles, required state, commands, and observable proof.

## Features

- [Live practice robot](./live-robot.md) covers starting the demo robot, listing topics, reading values, and reading the Auto Chooser.
- [Match log review](./match-log.md) covers writing the practice log, opening it, and answering match questions.
- [Setup check](./setup-check.md) covers `frc-mcp --help`, `frc-mcp doctor`, and per-server `check` commands.
- [Robot project](./robot-project.md) covers reading project facts, setting the team number, and seeing simulation idle.
- [Safe defaults](./safety-defaults.md) covers hidden write, deploy, and record tools while their switches are off.
