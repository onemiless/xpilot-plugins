# ARS408 Radar Receiver

Migration order confirmed by the owner: radar was installed first; overtaking
was added later. Complete the radar integration independently before resuming
navigation/overtaking work. Neither feature is a prerequisite for this driver.

An independent `source:radar` plugin extracted from the user's working C3XL
commit `6db98169cfefd6e7e4bd1f3bdaaf70623f79750d`. No navigation imports, route
decisions, lane changes or overtaking policy live here. The DBC is bundled and
loaded by absolute package path, without changing opendbc or global DBC paths.

The receiver preserves sensor decode, upside-down coordinate conversion,
quality states, exact/partial cycle assembly, track association/grace, duplicate
suppression, truck-echo handling and diagnostics. It returns standard RadarData
through the existing host radar_interface hook. Enabling an external receiver
does not modify factory CP/CP_SP flags or the original fallback receiver.

## Upstream sensor_input runtime rules (0.3.0)

The plugin uses `control_sends` at 20 Hz and declares upstream `template_clone.v1`
rules with `sensor_input` (`0x300` speed and `0x301` yaw rate on bus 1, gated by
fresh `0x60A` radar status presence, rate, collision and mode checks in the
upstream rule engine).

`motion.py` and `motion_subscriber.py` maintain calibrated `deviceMotion`
extraction: 150 ms motion freshness, 2 s calibration freshness, sensor health,
finite values, calibrated axes and cache invalidation. Plugin-owned subscriptions
use `deviceMotion` and `extrinsicsCalibration`, polling with timeout zero. The
send callback clears its old yaw before each poll. Invalid CAN speed or
missing/stale calibrated motion stops both sends; zero yaw and Tesla
`CarState.yawRate` are never substituted. `MotionAwareRadar` logs rate-limited
missing-motion warnings without relabelling healthy radar point output as
unavailable, and exceptions fall back to the host's stock receiver.

NVM configuration/filter writes (`0x200` / `0x202`) are intentionally omitted:
the radar's persistent NVM configuration (object and quality output, sensor ID 0)
is provisioned once on the bench and never kept open on the vehicle CAN bus.
Disable/uninstall while parked and restart to release claims and omit its rules.
No private configuration, raw socket, background process or additional parameter
is introduced for transmission. Settings and subscriptions are fixed per drive.

Enable only while parked, with compatible firmware and the correct sensor configuration, then
restart. CAN bus is 1, sensor ID 0, expected object output/quality and a 200-250 m even maximum distance follow the CP-supported range. Mount inversion defaults true to preserve
this user's confirmed old installation; set it to match the actual installation,
never infer orientation from radar model. Settings are read at drive startup.

Only one source:radar provider wins. Other radar models get independent packages;
this plugin makes no compatibility claim for them. Radar errors and unknown or
unmeasured targets must not be taken as proof that adjacent lanes are clear.
The existing host falls back to its original receiver on exceptions; consumers
cannot infer the current source/coverage from the selected manifest alone.

## Provenance and validation

`source.json` lists exact source hashes and narrowly scoped port changes.
Existing decoder/cycle/diagnostic/tracker/truck-echo/interface/encoder tests were
ported before implementation; test fixture imports and DBC lookup are local.
The receiver, tracker and filter algorithms were not rewritten.

Tests validate code and synthetic frames. Actual new-plugin vehicle use and
full old-system feature equivalence require later integration acceptance.
