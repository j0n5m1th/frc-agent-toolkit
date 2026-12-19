---
name: wpilib-localize
description: Check where the robot thinks it is: pose jumps, odometry drift, vision disagreeing. Use for "auto goes to the wrong spot", "pose jumps" or "AprilTags".
---

Needs `wpilog` (a log) or `nt4` (live); if tools are missing, say which to switch back on in `/mcp`, then stop.

Goal: when and how far the pose is wrong, then test why. A jump is a lead, not a cause (`frc-reasoning`).

From a log:
1. `wpilog_open`, then `wpilog_pose`. It names the topic it used. If several Pose2d topics exist, ask which is the robot's and which is vision or odometry alone, then pass `pose=` and `reference=`.
2. Read each jump (time, size) and, with a reference, how far apart position and heading were.
3. Test a cause with a second signal at that time (`align=auto`, `wpilog_when`): vision topics (`name_contains` tag or vision), module currents and `wpilog_swerve` for slip, heading or gyro, CAN and battery with `wpilog_scan`.

Live: `nt4_pose` records for a few seconds, same answer. The drivers must be moving the robot; never ask for motion yourself.

Hypotheses to check: vision with wrong latency or no outlier rejection, a gyro or pose reset, wheels slipping, a wrong wheel diameter or encoder offset (steady one-way drift), a wrong starting pose. Without a reference pose, slow drift is invisible: say so.

Report: when, how far, what you tested, how sure, the next robot test.

Cleanup: `wpilog_close` logs you opened; `nt4_connection action=disconnect` if you connected.
