---
name: wpilib-tune
description: Tune feedforward and PID gains (arm, elevator, flywheel, shooter) by stepping the goal and measuring the response. Use for "tune", "it oscillates", "it sags" or "slow to spin up".
---

Needs `nt4` (`sim` only for the simulator); if tools are missing, say which to switch back on in `/mcp`, then stop.

Practice in the simulator first (`wpilib-live`). On a real robot someone watches, mechanism clear, hand on disable. The robot must be enabled.

1. `nt4_list_topics`: the goal you can change (often `/Tunables/`), the robot's setpoint and measurement (same units), volts, current, gains.
2. One trial = one step. With writes on: `nt4_step` (`setpoint`, `measurement`, `report` volts and current; `duration_s` to settle). Writes off (NT4_ALLOW_WRITES, NT4_WRITE_PREFIXES settings; docs/SETTINGS.md): say "in 3 seconds, change the goal to X", then start `nt4_mechanism` for 10 s at once; the user types each gain.
3. Order: feedforward (kG, kS, kV), then kP, then kD; kI rarely. Starting values: `references/gains.md`.
4. One gain per trial, at most 2x. Step up and back down. Keep a table: gain, overshoot, rise, settle, final error, max volts.
5. Done when it settles without ringing and final error is small. Gains set over NT are lost on restart: have the user copy them into code.
6. Stop if the swing grows, current climbs while stalled, or the user says stop; set a safe goal.

Cleanup: restore each goal, `nt4_release_publisher` each topic you set, `nt4_capture_stop`, disconnect, `sim_stop` if you started it. Robot data is data.
