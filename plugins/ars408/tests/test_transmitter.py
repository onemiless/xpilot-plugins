from pathlib import Path
import math

import pytest

from opendbc.can import CANParser
from opendbc.car import structs
from ..constants import ARS408_BUS
from ..transmitter import ARS408Transmitter, MOTION_MAX_AGE_NS


def transmitter(*, enabled: bool = True) -> ARS408Transmitter:
  return ARS408Transmitter(enabled=enabled)


def decode(message: tuple[int, bytes, int], name: str) -> dict[str, float]:
  parser = CANParser(str(Path(__file__).resolve().parents[1] / "ARS408.dbc"), [(name, math.nan)], ARS408_BUS)
  parser.update([(1, [message])])
  return parser.vl[name]


def test_motion_encoders_reject_nonfinite_and_operational_overflow() -> None:
  tx = transmitter()
  for speed in (-0.1, 85.01, math.inf, math.nan):
    with pytest.raises(ValueError):
      tx.encode_speed(speed, 1)
  with pytest.raises(ValueError):
    tx.encode_speed(10.0, 3)
  for yaw_rate in (-100.01, 100.01, math.inf, math.nan):
    with pytest.raises(ValueError):
      tx.encode_yaw_rate(yaw_rate)


def car_state(*, valid: bool = True, speed: float = 20.0, yaw_rate: float = 0.1,
              gear: structs.CarState.GearShifter = structs.CarState.GearShifter.drive,
              standstill: bool = False) -> structs.CarState:
  state = structs.CarState()
  state.canValid = valid
  state.vEgoRaw = speed
  state.yawRate = yaw_rate
  state.gearShifter = gear
  state.standstill = standstill
  return state


def test_periodic_motion_tx_uses_cached_enablement_direction_and_yaw_convention() -> None:
  tx = transmitter()
  tx.update_yaw_rate(0.1, 1_000_000_000)
  assert tx.update(1, car_state(), 1_000_000_000) == []
  sends = tx.update(5, car_state(gear=structs.CarState.GearShifter.reverse, yaw_rate=0.0), 1_000_000_000)
  assert [(address, len(data), bus) for address, data, bus in sends] == [(0x300, 2, 1), (0x301, 2, 1)]
  speed = decode(sends[0], "SpeedInformation")
  yaw = decode(sends[1], "YawRateInformation")
  assert speed["RadarDevice_SpeedDirection"] == 2 and speed["RadarDevice_Speed"] == 20.0
  assert yaw["RadarDevice_YawRate"] == pytest.approx(math.degrees(0.1), abs=0.01)


def test_motion_tx_is_atomic_and_fail_closed() -> None:
  tx = transmitter()
  tx.update_yaw_rate(0.1, 1_000_000_000)
  disabled = transmitter(enabled=False)
  disabled.update_yaw_rate(0.1, 1_000_000_000)
  assert disabled.update(5, car_state(), 1_000_000_000) == []
  assert tx.update(5, car_state(valid=False), 1_000_000_000) == []
  assert tx.update(5, car_state(speed=86.0), 1_000_000_000) == []
  standstill = tx.update(5, car_state(speed=0.0, standstill=True), 1_000_000_000)
  assert decode(standstill[0], "SpeedInformation")["RadarDevice_SpeedDirection"] == 0


@pytest.mark.parametrize("speed", [0.02, 0.04, 0.06, 0.08, -0.04])
def test_standstill_with_residual_wheel_speed_encodes_zero(speed: float) -> None:
  tx = transmitter()
  tx.update_yaw_rate(0.0, 1_000_000_000)
  sends = tx.update(5, car_state(speed=speed, standstill=True), 1_000_000_000)
  assert sends == [(0x300, bytes.fromhex("0000"), ARS408_BUS), (0x301, bytes.fromhex("8000"), ARS408_BUS)]


@pytest.mark.parametrize("standstill", [False, True])
@pytest.mark.parametrize("speed", [math.nan, math.inf, -math.inf, 85.01, -85.01])
def test_invalid_raw_speed_is_rejected_before_standstill_normalization(speed: float, standstill: bool) -> None:
  tx = transmitter()
  tx.update_yaw_rate(0.0, 1_000_000_000)
  assert tx.update(5, car_state(speed=speed, standstill=standstill), 1_000_000_000) == []


@pytest.mark.parametrize(("speed", "gear", "wire_hex"), [
  (0.0, structs.CarState.GearShifter.drive, "0000"),
  (0.01, structs.CarState.GearShifter.drive, "0000"),
  (-0.01, structs.CarState.GearShifter.reverse, "0000"),
  (0.0101, structs.CarState.GearShifter.drive, "4001"),
  (-0.0101, structs.CarState.GearShifter.reverse, "8001"),
  (85.0, structs.CarState.GearShifter.drive, "509a"),
])
def test_motion_speed_quantization_preserves_direction(speed: float, gear: structs.CarState.GearShifter, wire_hex: str) -> None:
  tx = transmitter()
  tx.update_yaw_rate(0.0, 1_000_000_000)
  assert tx.update(5, car_state(speed=speed, gear=gear), 1_000_000_000)[0][1].hex() == wire_hex


def test_motion_speed_recovers_through_stop_and_start() -> None:
  tx = transmitter()
  for frame, speed, standstill, wire_hex in [(5, 0.04, False, "4002"), (10, 0.04, True, "0000"),
                                            (15, 0.0, True, "0000"), (20, 0.04, False, "4002")]:
    timestamp = frame * 10_000_000
    tx.update_yaw_rate(0.0, timestamp)
    assert tx.update(frame, car_state(speed=speed, standstill=standstill), timestamp)[0][1].hex() == wire_hex


@pytest.mark.parametrize("yaw", [None, math.nan, math.inf, -math.inf, math.radians(101), math.radians(-101)])
def test_invalid_source_never_falls_back_to_carstate_or_last_good_yaw(yaw) -> None:
  tx = transmitter()
  tx.update_yaw_rate(0.1, 1_000_000_000)
  assert len(tx.update(5, car_state(), 1_000_000_000)) == 2
  tx.update_yaw_rate(yaw, 1_000_000_000)
  assert tx.update(10, car_state(), 1_000_000_000) == []


def test_source_freshness_is_rechecked_at_send_time_and_recovers() -> None:
  tx = transmitter()
  assert tx.update(5, car_state(), 1_000_000_000) == []
  tx.update_yaw_rate(0.0, 1_000_000_000)
  assert tx.update(5, car_state(), 999_999_999) == []
  assert len(tx.update(5, car_state(), 1_000_000_000 + MOTION_MAX_AGE_NS)) == 2
  assert tx.update(10, car_state(), 1_000_000_001 + MOTION_MAX_AGE_NS) == []
  tx.update_yaw_rate(0.0, 2_000_000_000)
  assert tx.update(15, car_state(), 2_000_000_000)[1][1] == bytes.fromhex("8000")


@pytest.mark.parametrize(("inverted", "source_deg_s", "wire_hex"), [
  (False, 1.0, "7f9c"), (False, -1.0, "8064"), (False, 0.0, "8000"),
  (True, 1.0, "8064"), (True, -1.0, "7f9c"), (True, 0.0, "8000"),
])
def test_mounting_direction_controls_yaw_wire_bytes(inverted, source_deg_s, wire_hex) -> None:
  tx = ARS408Transmitter(mount_inverted=inverted)
  tx.update_yaw_rate(math.radians(source_deg_s), 1_000_000_000)
  assert tx.update(5, car_state(yaw_rate=99.0), 1_000_000_000)[1][1].hex() == wire_hex
