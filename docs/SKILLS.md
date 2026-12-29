# Skills

A skill is a short recipe the assistant follows. You do not need to name one: ask in your own words ("what should we fix after that match?") and the right skill starts. You can also type its slash command, such as `/frc-toolkit:wpilib-triage`. A skill marked **you start it** changes something, so the assistant never starts it alone.

Each skill needs the servers in the last column switched on in `/mcp`. Servers marked optional are only for some jobs. If one is off, the skill says which.

| Skill | Ask it | Servers |
|---|---|---|
| `frc-start-here` | What can you do? What is set up? | none |
| `frc-explain` | Teach me how this works, with my data | none |
| `frc-reasoning` | (used by the others) say why, without overclaiming | none |
| `wpilib-project` | Explain or review our robot code | `vscode` |
| `wpilib-build` | It will not build; add a vendor library | `vscode` |
| `wpilib-deploy` | **You start it.** Deploy to the robot | `vscode` |
| `wpilib-live` | Read values from the robot or the simulator | `nt4` (optional: `sim`, `vscode`) |
| `wpilib-connect` | I cannot connect to the robot | `nt4` |
| `wpilib-prematch` | Are we ready to queue? | `nt4` |
| `wpilib-tune` | Tune this arm or flywheel | `nt4` (optional: `sim`) |
| `wpilib-swerve` | Which swerve module is off? | `wpilog` or `nt4` |
| `wpilib-localize` | The pose jumps, or auto goes to the wrong spot | `wpilog` or `nt4` |
| `wpilib-profile` | Where is the code slow? | `jfr` (optional: `sim`) |
| `wpilib-log-analysis` | Look into this log | `wpilog` |
| `wpilib-triage` | What should we fix first? | `wpilog` |
| `wpilib-compare` | Why was practice good and the match bad? | `wpilog` |
| `systemcore` | Is the controller full or slow? Get its logs | `systemcore` |
| `systemcore-live` | Is the controller OK right now? | `nt4` |
| `systemcore-restart` | **You start it.** Restart the robot program | `systemcore` |
| `systemcore-provision` | **You start it.** SSH is refused or the host key changed | `systemcore` |
| `ctre-diagnose` | A CAN device is missing; check CTRE versions | `ctre-diag`, `ctre-tools` |
| `ctre-convert` | Turn a `.hoot` log or MIDI file into something usable | `ctre-tools` (optional: `ctre-owlet`, `wpilog`, `ctre-passerine`) |
| `ctre-canivore` | **You start it.** Rename, reset or flash a CANivore | `ctre-caniv`, `ctre-tools` |

A test keeps this table equal to the skills folder, including the servers each skill needs, so a new skill must be added here.
