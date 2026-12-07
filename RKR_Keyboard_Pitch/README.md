# RKR Keyboard with pitch

This update to Keyboard v1 controls the two existing cable motors and a third NEMA 17 for pitch. Testing and Operation use the same motion controller and firmware. The physical midpoint is established each time you open the application.

## Launch

Extract the entire folder before setup. Use Python 3.10 or newer and close Arduino Serial Monitor before connecting the application.

**Linux Mint** — open a terminal in the extracted folder.

```bash
sudo apt install python3-venv python3-tk
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
chmod +x launch_testing.sh launch_operation.sh
./launch_testing.sh --sim
```

Hardware defaults to `/dev/ttyUSB0`. Run `./launch_testing.sh` or `./launch_operation.sh`. Override with `--port /dev/ttyACM0` if needed. Use `.venv/bin/python -m serial.tools.list_ports` to find the port. For a Mint Desktop launcher, point its Command to the absolute path of the script inside the extracted folder. If the port belongs to `dialout` and your account lacks access, run `sudo usermod -aG dialout "$USER"` and log out and in.

**Windows** — open PowerShell in the extracted folder, with Python and Tcl/Tk installed.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\launch_testing.cmd --sim
```

Double-click the appropriate `.cmd` for hardware. If multiple COM ports are present, enter the Arduino port when prompted. You can pass it explicitly with `.\launch_operation.cmd --port COM3`. Create shortcuts that point to the original scripts.

To launch a saved profile in either mode, add `--config path/to/profile.json`. Quote paths containing spaces. Both launchers default to the bundled `config.json`. Applying changes in Testing keeps them in memory for that session. Use **Save profile as…** when you want changes to persist, then select the saved file with `--config` or save it over `config.json` when you want it to become the shared default.

## Wiring and firmware

Open `firmware/rkr_controller/rkr_controller.ino` in the Arduino IDE and select your board and port. Upload this sketch before using the hardware launchers. This release uses serial protocol 2 at 115200 baud.

| Axis | STEP | DIR | EN |
|---|---|---|---|
| Cable M1 | D2 | D3 | D4 |
| Cable M2 | D5 | D6 | D7 |
| Pitch M3 | D8 | D9 | D10 |

D8/D9/D10 are the proposed pitch pins for the same Arduino-style pin numbering. Check your board and wiring before connecting the driver. The sketch uses active-low enable and nominal 5 μs STEP high time. Check enable wiring, logic levels and pulse requirements against the specific driver. The firmware holds driver enable during a stop or disarm. Use the hardware power stop for electrical isolation.

The bundled profile preserves the attached V1 cable settings, including its wide limits. These were not measured here. The pitch example uses 800 pulses per shaft revolution, post-zero limits of ±100 pulses and a setup envelope of ±200 pulses around session start. Verify microstepping, direction, clearance, cable limits and permitted travel on your own robot. Pitch motor revolutions refer to the motor shaft. Account for the transmission ratio to infer joint angle.

## Each run

1. Start with pitch close enough to the midpoint to find it using small motions. Keep the mechanism supported during initial unloaded checks.
2. Press **C** to enable pitch setup, then hold **Up** or **Down** to jog toward the midpoint. The cable channels cannot receive motion commands in this mode. Setup jogs have separate speed and travel settings. The envelope is relative to the starting position and cannot sense physical end stops.
3. Press **Esc** to stop and disarm. Press **P** and confirm that pitch is at the physical midpoint.
4. With both cables at their known neutral positions, press **Z** and confirm their zero. Pitch stays at its own reference.
5. Press **Enter** to arm. After you have referenced both axes, Esc or focus loss disarms motion without clearing either reference. On reconnect, establish both references again.

| Key | Action |
|---|---|
| R / E, M / N | Tighten / release M1 and M2 independently |
| Left / Right | Coupled cable swing with release ratio A |
| Up / Down | Increase / decrease pitch. Can be combined with cable jogging after arming |
| J / L | Run the absolute left / right curl target |
| 1 / 2 / 3 | Run a configured sequence |
| H | Return all three pulse counters to zero by coordinated motion |
| Space | Stop and cancel the current movement. Holding torque stays enabled |
| Esc | Stop and disarm |
| Q | Close the controller |

Pitch-only jogs stop at the configured boundary. A combined jog is rejected if a segment would go outside any configured limit. Release the keys and jog away from the boundary. The firmware checks absolute targets, also checks setup travel, and disarms when command traffic stops for over 500 ms. Test space, key release, focus loss and communication loss unloaded. Every counter is an open-loop STEP count. Lost steps, slipping, driver power loss or manual displacement can invalidate the physical pose. Re-establish the affected reference before resuming.

## Testing controls

- **Quick speeds** apply within the session. Pick a field, type or use its arrows, then press Enter in the field or click **Apply speeds**. Editing disarms motion; arm again after applying. Speeds are in STEP pulses/s. **Pitch** is also the host cap for the pitch component of combined and automated movement. Firmware issues constant-rate pulses without acceleration ramps.
- **Parameters / profiles** exposes the full JSON profile for live editing, loading and saving. Applying a profile disarms. A limit change that excludes a referenced axis's current position is rejected. A polarity change reflects the displayed coordinates around the existing zero. Review asymmetric travel limits and all programmed targets when changing polarity.
- **Cable and pitch jog segment sizes** are pulse counts. Shorter segments improve experimental granularity. Larger segments can reduce communication gaps but make cable limits feel coarser. Mixed jogs use coordinated segments, so achieved pulse rates depend on segment length, pulse quantization and serial polling.
- **Curl targets and preset waypoints** accept `[M1, M2]` to keep pitch at its current value or `[M1, M2, Pitch]` for absolute pitch. Each preset can override `preset_speed` with an optional integer `speed`, and exposes name, repeat count, dwell in milliseconds and waypoints. Check the intermediate path as well as the endpoints.
- **Setup** has its own speed, pulse count per segment and travel envelope. The firmware caps setup at 100 pulses/s, 20 pulses per request and ±2000 pulses maximum relative travel. The normal firmware limits are ±20000 pulses and 1000 pulses/s. Treat these as software bounds.
- **Start / Stop recording** writes a new CSV each time recording starts. It saves an initial settings row and records settings changes, commands, jog key changes and sampled three-axis telemetry. `log_hz` controls the telemetry sampling rate independently of the control loop. It defaults to 2 Hz and supports 1–20 Hz. Logs go in `logs/` next to the application, or use `--log-dir`.

Operation exposes motion, status and the manual reference workflow. It has no tuning or logging controls and generates no motion CSVs. Two-axis V1 profiles load with default pitch parameters. Two-coordinate curls and waypoints keep pitch fixed, so they retain their planar meaning.

## Protocol summary

Responses for accepted commands are `STATE p1 p2 pitch busy armed cableZero pitchZero calibrating`, except `HELLO` which returns `RKR 2`. Rejected commands return `ERR reason`. `RESET` clears session references while disarmed. `CONFIG s1 s2 s3 min1 max1 min2 max2 min3 max3 setupTravel` configures a disarmed controller. `CALARM` and `CAL delta rate` control pre-zero pitch only. `ZEROC`, `ZEROP`, `ARM`, `MOVE p1 p2 pitch rate`, `STATE`, `STOP` and `DISARM` complete the interface.

## Validation

Run `python -m unittest discover -s tests -v` from the application folder. The 18 automated cases cover pitch setup, independent zeroing, mixed jogs, sequence behavior, limits, settings updates, recording and keyboard stop handling. To compile and run the firmware against host Arduino stubs:

```bash
g++ -std=c++11 -Wall -Wextra -Werror -I tests/native tests/native/test_firmware.cpp -o rkr_firmware_test
./rkr_firmware_test
```

The host harness passed actual sketch logic for three-axis pulse counts, direction, configuration, calibration limits, watchdog and oversize input. Arduino target compilation, flashing, physical motion and desktop GUI rendering remain to be tested.
