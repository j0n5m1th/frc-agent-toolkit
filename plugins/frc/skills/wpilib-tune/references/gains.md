# Reading a step and picking the next gain

Units: here gains turn error into volts, as with WPILib's controllers feeding `setVoltage`. kP in volts per unit of error (V/deg, V/m, V/rpm). kG, kS in volts. kV in volts per unit of speed. If the code sends the output to `set()` (a duty cycle from -1 to 1), divide every value below by 12.

## What the numbers say

| Seen | Means | Try |
|---|---|---|
| `final_error` far from 0, no overshoot | Not enough push to hold it there: feedforward missing (kG, kV) or kP small | Feedforward first (below), then raise kP |
| `reached_pct` under 90 | It stopped short (same as above) | Same |
| `overshoot_pct` over about 10, `crossings` 1 | Too much kP for this speed | Lower kP, or add a little kD |
| `crossings` 2 or more | Ringing | Lower kP or add kD |
| Max volts at 12 during the rise | The motor is flat out: a bigger kP cannot make it faster | Accept the rise time, or use a motion profile |
| `rise_s` slow and volts low | Too little kP | Raise kP |
| `warning`: still moving | It had not settled before the step | Wait, then step again |

## Starting values from measurements

- **Arm kG** (volts to hold it level). With kP only, it sags: kG ≈ kP × |final_error| ÷ cos(angle). Use the angle from level, where 0 is horizontal. Or read applied volts while it holds still at angle θ: kG ≈ volts ÷ cos θ.
- **Elevator kG**: kG ≈ kP × |final_error|, or the volts that hold it still.
- **Flywheel or drive kV**: with kP only at a steady speed, kV ≈ applied volts ÷ speed.
- **kS** (friction): the smallest volts that just start it moving. Sim models usually have none.
- **kP from zero**: aim for full output (12 V) at a large error. For example 12 V ÷ 30 deg = 0.4 V/deg; start at a quarter of that.
- **kD**: start at about kP × 0.1 s (kD is volts per unit of speed), raise until the ringing stops.

## Rules

- Change one gain per trial, never more than 2x (from zero, use a starting value above).
- Step both ways, and to different heights: an arm's gravity changes with angle.
- Simulator gains are a starting point. A real mechanism has friction and backlash, so check them on the robot with small steps.

## Measured feedforward (SysId)

When the starting values above are not good enough, WPILib's SysId tool can measure kS, kV and kA. This comes from WPILib's documentation; it has not been tried with this plugin on a robot.

1. The robot code needs a `SysIdRoutine` for the mechanism (`wpilib-project` can check). Without one, say so and stop; do not add it unasked.
2. `wpilib_tool name=SysId` opens the tool (run `wpilib_run install_tools` first if it is missing). The user runs the four tests (quasistatic and dynamic, forward and backward) with the mechanism clear and someone ready to disable. You never enable or move it.
3. The user opens the logged `.wpilog` in SysId, which computes the gains. A log can be read here with `wpilog_open`; look for topics that start with `sysid`.
4. Put kS, kV and kA into the code, then go back to step 3 of the skill with kP.
