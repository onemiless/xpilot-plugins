import math

from opendbc.can import CANPacker
from opendbc.car import structs
from opendbc.car.can_definitions import CanData
from .constants import ARS408_BUS, ARS408_DBC, ARS408_MOUNT_INVERTED, MOTION_MAX_AGE_NS


MOTION_TX_INTERVAL_FRAMES = 5
MAX_SPEED_MPS = 85.0
MAX_ABS_YAW_RATE_DEG_S = 100.0


class ARS408Transmitter:
  def __init__(self, *, mount_inverted: bool = ARS408_MOUNT_INVERTED, enabled: bool = True) -> None:
    self.enabled = bool(enabled)
    self.yaw_sign = 1.0 if mount_inverted else -1.0
    self.packer = CANPacker(ARS408_DBC)
    self.yaw_rate_rad_s: float | None = None
    self.yaw_rate_timestamp_ns = 0

  def update_yaw_rate(self, yaw_rate_rad_s: float | None, timestamp_ns: int) -> None:
    # Calibrated deviceMotion input; CarState.yawRate has no source on Tesla.
    # None explicitly invalidates a previously good sample.
    self.yaw_rate_rad_s = yaw_rate_rad_s
    self.yaw_rate_timestamp_ns = timestamp_ns

  def yaw_rate_valid(self, now_nanos: int) -> bool:
    return (self.yaw_rate_rad_s is not None and math.isfinite(self.yaw_rate_rad_s) and
            abs(math.degrees(self.yaw_rate_rad_s)) <= MAX_ABS_YAW_RATE_DEG_S and self.yaw_rate_timestamp_ns > 0 and
            0 <= now_nanos - self.yaw_rate_timestamp_ns <= MOTION_MAX_AGE_NS)

  def encode_speed(self, speed_mps: float, direction: int) -> CanData:
    speed_mps = float(speed_mps)
    if not math.isfinite(speed_mps) or not 0.0 <= speed_mps <= MAX_SPEED_MPS:
      raise ValueError(f"ARS408 speed is outside 0..{MAX_SPEED_MPS} m/s")
    if direction not in (0, 1, 2):
      raise ValueError("ARS408 speed direction must be standstill, forward, or reverse")
    return self.packer.make_can_msg("SpeedInformation", ARS408_BUS, {
      "RadarDevice_SpeedDirection": direction, "RadarDevice_Speed": speed_mps,
    })

  def encode_yaw_rate(self, yaw_rate_deg_s: float) -> CanData:
    yaw_rate_deg_s = float(yaw_rate_deg_s)
    if not math.isfinite(yaw_rate_deg_s) or abs(yaw_rate_deg_s) > MAX_ABS_YAW_RATE_DEG_S:
      raise ValueError(f"ARS408 yaw rate is outside +/-{MAX_ABS_YAW_RATE_DEG_S} deg/s")
    return self.packer.make_can_msg("YawRateInformation", ARS408_BUS, {"RadarDevice_YawRate": yaw_rate_deg_s})

  def update(self, frame: int, car_state: structs.CarState, now_nanos: int) -> list[CanData]:
    if not self.enabled or frame < 0 or frame % MOTION_TX_INTERVAL_FRAMES or not car_state.canValid:
      return []
    if not self.yaw_rate_valid(now_nanos):
      return []
    speed_mps = abs(float(car_state.vEgoRaw))
    if not math.isfinite(speed_mps) or speed_mps > MAX_SPEED_MPS:
      return []
    if car_state.standstill or speed_mps <= 0.01:
      speed_mps = 0.0
      direction = 0
    elif car_state.gearShifter == structs.CarState.GearShifter.reverse:
      direction = 2
    else:
      direction = 1
    try:
      return [self.encode_speed(speed_mps, direction), self.encode_yaw_rate(self.yaw_sign * math.degrees(self.yaw_rate_rad_s))]
    except ValueError:
      return []
