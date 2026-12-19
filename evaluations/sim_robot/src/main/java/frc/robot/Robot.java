package frc.robot;

import edu.wpi.first.math.MathUtil;
import edu.wpi.first.math.geometry.Pose2d;
import edu.wpi.first.math.geometry.Rotation2d;
import edu.wpi.first.math.kinematics.SwerveModuleState;
import edu.wpi.first.networktables.StructArrayPublisher;
import edu.wpi.first.networktables.StructPublisher;
import edu.wpi.first.wpilibj.DataLogManager;
import edu.wpi.first.wpilibj.DriverStation;
import edu.wpi.first.wpilibj.Timer;
import edu.wpi.first.wpilibj.smartdashboard.SendableChooser;
import edu.wpi.first.wpilibj.smartdashboard.SmartDashboard;
import edu.wpi.first.math.controller.ArmFeedforward;
import edu.wpi.first.math.controller.PIDController;
import edu.wpi.first.math.controller.SimpleMotorFeedforward;
import edu.wpi.first.math.system.plant.DCMotor;
import edu.wpi.first.math.system.plant.LinearSystemId;
import edu.wpi.first.networktables.DoubleEntry;
import edu.wpi.first.networktables.DoublePublisher;
import edu.wpi.first.networktables.NetworkTableInstance;
import edu.wpi.first.wpilibj.RobotController;
import edu.wpi.first.wpilibj.TimedRobot;
import edu.wpi.first.wpilibj.simulation.BatterySim;
import edu.wpi.first.wpilibj.simulation.DriverStationSim;
import edu.wpi.first.wpilibj.simulation.FlywheelSim;
import edu.wpi.first.wpilibj.simulation.RoboRioSim;
import edu.wpi.first.wpilibj.simulation.SingleJointedArmSim;

/**
 * The robot the skill evaluations drive (evaluations/run_skill_evals.py). It is a simulation test bench, not robot code: nothing
 * here talks to hardware.
 *
 * <ul>
 *   <li>An arm (position loop with gravity, SingleJointedArmSim) and a shooter flywheel (velocity loop, FlywheelSim), both starting
 *       with poor gains under /Tunables/ so there is something to tune.
 *   <li>/Tunables/Demo/Script = 1 drives a fixed routine: the arm steps between 0 and 60 degrees, the shooter between 0 and 3000 rpm,
 *       and CTRE-named swerve arrays (/DriveState/ModuleStates, /DriveState/ModuleTargets) follow a pattern.
 *   <li>/Tunables/Demo/Faults = 1 injects known faults: swerve module 2 lags in speed and angle, a 60 ms loop every 10 s, and one
 *       reported error. The evaluations check that the skills find them.
 *   <li>It enables itself in simulationInit, because a headless run has no Driver Station to enable it.
 *   <li>It logs with DataLogManager, like a plain WPILib robot (no AdvantageKit names), into logs/.
 * </ul>
 */
public class Robot extends TimedRobot {
  private final NetworkTableInstance nt = NetworkTableInstance.getDefault();

  // Tunables: the robot only sets defaults, so a dashboard (or an agent) can change them.
  private DoubleEntry tunable(String name, double def) {
    DoubleEntry e = nt.getDoubleTopic("/Tunables/" + name).getEntry(def);
    e.setDefault(def);
    return e;
  }

  private DoublePublisher out(String name) {
    return nt.getDoubleTopic(name).publish();
  }

  // Arm: deliberately poor starting gains.
  private final DoubleEntry armKP = tunable("Arm/kP", 0.02); // volts per degree
  private final DoubleEntry armKI = tunable("Arm/kI", 0.0);
  private final DoubleEntry armKD = tunable("Arm/kD", 0.0);
  private final DoubleEntry armKG = tunable("Arm/kG", 0.0); // volts to hold level
  private final DoubleEntry armGoal = tunable("Arm/GoalDeg", 0.0);

  private final DoubleEntry shKP = tunable("Shooter/kP", 0.0); // volts per rpm
  private final DoubleEntry shKV = tunable("Shooter/kV", 0.0); // volts per rpm
  private final DoubleEntry shKS = tunable("Shooter/kS", 0.0);
  private final DoubleEntry shGoal = tunable("Shooter/GoalRPM", 0.0);

  private final DoublePublisher armSetpoint = out("/Arm/SetpointDeg");
  private final DoublePublisher armPos = out("/Arm/PositionDeg");
  private final DoublePublisher armVel = out("/Arm/VelocityDegPerS");
  private final DoublePublisher armAmps = out("/Arm/CurrentAmps");
  private final DoublePublisher armVolts = out("/Arm/AppliedVolts");
  private final DoublePublisher shSetpoint = out("/Shooter/SetpointRPM");
  private final DoublePublisher shVel = out("/Shooter/VelocityRPM");
  private final DoublePublisher shAmps = out("/Shooter/CurrentAmps");
  private final DoublePublisher shVolts = out("/Shooter/AppliedVolts");
  private final DoublePublisher battery = out("/Robot/BatteryVolts");

  // Demo script and injected faults, for exercising the analysis tools.
  private final DoubleEntry script = tunable("Demo/Script", 0.0);
  private final DoubleEntry faults = tunable("Demo/Faults", 0.0);
  private final StructArrayPublisher<SwerveModuleState> moduleStates =
      nt.getStructArrayTopic("/DriveState/ModuleStates", SwerveModuleState.struct).publish();
  private final StructArrayPublisher<SwerveModuleState> moduleTargets =
      nt.getStructArrayTopic("/DriveState/ModuleTargets", SwerveModuleState.struct).publish();
  private final StructPublisher<Pose2d> pose = nt.getStructTopic("/DriveState/Pose", Pose2d.struct).publish();
  private final double[] modSpeed = new double[4];
  private final double[] modAngle = new double[4];
  private double poseX, poseY, heading;
  private final SendableChooser<String> autoChooser = new SendableChooser<>();
  private final Timer scriptTimer = new Timer();
  private boolean reported;

  private final PIDController armPid = new PIDController(0, 0, 0);
  private final PIDController shPid = new PIDController(0, 0, 0);

  private static final double ARM_LENGTH_M = 0.6;
  private static final double ARM_MASS_KG = 4.0;
  private final SingleJointedArmSim armSim =
      new SingleJointedArmSim(
          DCMotor.getKrakenX60(1),
          100.0,
          SingleJointedArmSim.estimateMOI(ARM_LENGTH_M, ARM_MASS_KG),
          ARM_LENGTH_M,
          Math.toRadians(-75),
          Math.toRadians(255),
          true,
          0.0);
  private final FlywheelSim shSim =
      new FlywheelSim(
          LinearSystemId.createFlywheelSystem(DCMotor.getKrakenX60(1), 0.004, 1.0),
          DCMotor.getKrakenX60(1));

  private double armOut;
  private double shOut;

  @Override
  public void robotInit() {
    DataLogManager.start();
    DriverStation.startDataLog(DataLogManager.getLog());
    autoChooser.setDefaultOption("Do Nothing", "none");
    autoChooser.addOption("Two Piece", "two");
    autoChooser.addOption("Taxi", "taxi");
    SmartDashboard.putData("Auto Chooser", autoChooser);
    scriptTimer.start();
  }

  private void runScript() {
    double t = scriptTimer.get();
    boolean bad = faults.get() > 0.5;
    armGoal.set(((int) (t / 3)) % 2 == 0 ? 0.0 : 60.0);
    shGoal.set(((int) (t / 5)) % 2 == 0 ? 0.0 : 3000.0);
    double speed = 3.0 * Math.sin(t * 0.8);
    double angle = Math.toDegrees(t * 0.5) % 360 - 180;
    SwerveModuleState[] targets = new SwerveModuleState[4];
    SwerveModuleState[] measured = new SwerveModuleState[4];
    for (int i = 0; i < 4; i++) {
      double lag = (bad && i == 2) ? 0.04 : 0.3;
      double gain = (bad && i == 2) ? 0.7 : 1.0;
      modSpeed[i] += lag * (speed * gain - modSpeed[i]);
      modAngle[i] += lag * MathUtil.inputModulus(angle - modAngle[i], -180, 180);
      targets[i] = new SwerveModuleState(speed, Rotation2d.fromDegrees(angle));
      measured[i] = new SwerveModuleState(modSpeed[i], Rotation2d.fromDegrees(modAngle[i]));
    }
    moduleTargets.set(targets);
    moduleStates.set(measured);
    heading += 0.01;
    poseX += 0.02 * speed * Math.cos(heading);
    poseY += 0.02 * speed * Math.sin(heading);
    pose.set(new Pose2d(poseX, poseY, new Rotation2d(heading)));
    if (bad) {
      if (t % 10 < 0.1) {
        try {
          Thread.sleep(60); // a slow loop: the watchdog reports an overrun
          DataLogManager.log("Warning: Loop time of 0.02s overrun"); // the simulation's console is not in its log
        } catch (InterruptedException e) {
          Thread.currentThread().interrupt();
        }
      }
      if (t > 8 && !reported) {
        DriverStation.reportError("Shooter motor fault: overcurrent on CAN ID 14", false);
        DataLogManager.log("Error: Shooter motor fault: overcurrent on CAN ID 14");
        reported = true;
      }
    }
  }

  @Override
  public void robotPeriodic() {
    if (isEnabled() && script.get() > 0.5) {
      runScript();
    }
    double posDeg = Math.toDegrees(armSim.getAngleRads());
    double goal = armGoal.get();
    armPid.setPID(armKP.get(), armKI.get(), armKD.get());
    shPid.setP(shKP.get());
    double rpm = shSim.getAngularVelocityRPM();
    double shGoalRpm = shGoal.get();
    if (isEnabled()) {
      double ff = new ArmFeedforward(0, armKG.get(), 0).calculate(Math.toRadians(posDeg), 0);
      armOut = MathUtil.clamp(armPid.calculate(posDeg, goal) + ff, -12, 12);
      double shFf = new SimpleMotorFeedforward(shKS.get(), shKV.get()).calculate(shGoalRpm);
      shOut = MathUtil.clamp(shPid.calculate(rpm, shGoalRpm) + shFf, -12, 12);
    } else {
      armOut = 0;
      shOut = 0;
    }
    armSetpoint.set(goal);
    armPos.set(posDeg);
    armVel.set(Math.toDegrees(armSim.getVelocityRadPerSec()));
    armAmps.set(Math.abs(armSim.getCurrentDrawAmps()));
    armVolts.set(armOut);
    shSetpoint.set(shGoalRpm);
    shVel.set(rpm);
    shAmps.set(Math.abs(shSim.getCurrentDrawAmps()));
    shVolts.set(shOut);
    battery.set(RobotController.getBatteryVoltage());
  }

  @Override
  public void simulationInit() {
    // No driver station in a headless run: enable teleop so the loops run.
    DriverStationSim.setDsAttached(true);
    DriverStationSim.setEnabled(true);
    DriverStationSim.notifyNewData();
  }

  @Override
  public void simulationPeriodic() {
    double vbus = RobotController.getBatteryVoltage();
    armSim.setInputVoltage(armOut * vbus / 12.0);
    shSim.setInputVoltage(shOut * vbus / 12.0);
    armSim.update(0.02);
    shSim.update(0.02);
    RoboRioSim.setVInVoltage(
        BatterySim.calculateDefaultBatteryLoadedVoltage(
            armSim.getCurrentDrawAmps(), shSim.getCurrentDrawAmps()));
  }
}
