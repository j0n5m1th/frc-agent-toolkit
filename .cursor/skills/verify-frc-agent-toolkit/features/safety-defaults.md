# Safe defaults

With the default settings, tools that write to the robot, deploy code, or record Java are hidden. Calling a hidden tool by name fails as an unknown tool. Read tools still work. Turning a switch on is a separate, gated path and is not the default student setup.

## Sub-features

- `safe-nt4-hidden` hides `nt4_set_value` while writes are off.
- `safe-nt4-unknown` rejects a write called by name with an unknown-tool error.
- `safe-nt4-read` still reads live values while writes are hidden.
- `safe-deploy-hidden` hides `wpilib_deploy` while `VSCODE_ALLOW_DEPLOY` is off.
- `safe-deploy-unknown` rejects deploy called by name while the switch is off.

## How to get to it (user POV)

- Install the plugin and leave every Allow switch off in `/config`. NetworkTables read-only starts on.
- Ask the assistant to change a robot value or deploy. The write and deploy tools are not in the tool list, so the assistant cannot call them.
- A mentor can confirm from a terminal that `frc-mcp nt4 check` reports writing is off.
- Writes cannot be turned on from the plugin dialog alone. A custom server entry with `NT4_ALLOW_WRITES=1` and `NT4_WRITE_PREFIXES` is required, and that is outside the default verification path.

## Driving it with functional_tests

Preconditions:

- Launch and Doctor have succeeded.
- The MCP sessions for this feature start with default safety settings: no `NT4_ALLOW_WRITES`, no `NT4_WRITE_PREFIXES`, no `VSCODE_ALLOW_DEPLOY`.
- This run's practice robot is reachable, so a read can prove the server is otherwise healthy.

- **Drive the safety feature.** Run `uv run --project plugins/frc --python 3.13 python .cursor/skills/verify-frc-agent-toolkit/helpers/drive.py safety-defaults`.
- **List NT4 tools.** MCP `tools/list` on `mcp-wpilib-nt4`. The list includes `nt4_get_values` and does not include `nt4_set_value`.
- **Call the hidden write.** MCP `nt4_set_value` with `{"topic": "/Fake/Tunable/Setpoint", "value": 9.0, "type_str": "double"}`. Reply is an unknown-tool error for `nt4_set_value`.
- **Read still works.** MCP `nt4_get_values` with `{"topics": ["/Fake/Tunable/Setpoint"]}`. Value is `1.0`. The refused write did not change the robot.
- **List VS Code tools.** MCP `tools/list` on `mcp-wpilib-vscode`. The list includes `wpilib_info` and does not include `wpilib_deploy`.
- **Call hidden deploy.** MCP `wpilib_deploy` with `{}`. Reply is an unknown-tool error for `wpilib_deploy`.
- **Proof.** `drive.py` writes `safety-defaults.json` and `safety-defaults.txt`. Success prints `DRIVE_OK feature=safety-defaults`.

## Gotchas

- Hidden is not the same as refused with a long error. The observable default is that the tool is absent, and a call by name is unknown.
- A shell that already exported `NT4_ALLOW_WRITES=1` or `VSCODE_ALLOW_DEPLOY=1` invalidates this journey. Unset those variables for the drive. Do not weaken the assertion to match a dirty environment.
- `NT4_READ_ONLY=1` also hides write tools. The default verification drive for this feature leaves writes unset rather than relying on read-only alone, so the proof matches a fresh plugin install.
- This feature does not prove the Claude Code confirm-first hook. That hook needs a real Claude Code session. Record it as unverified unless a run drives Claude Code.
- Do not turn switches on "to see the tool work" during this feature. That is a different journey.
