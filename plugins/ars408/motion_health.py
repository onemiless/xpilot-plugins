"""Report the radar's own health; never relabel missing ego-motion as a radar fault.

The receiver's diagnostics own ``radarUnavailableTemporary``. A missing deviceMotion,
a stale sample or an invalid extrinsic calibration is a plugin-side input problem, so it
only produces a rate-limited note instead of marking a working radar unavailable.
"""
import math
import time

from opendbc.car.carlog import carlog

from .constants import MOTION_MAX_AGE_NS
from .motion import motion_clock
from .motion_subscriber import MotionSubscriber
from .transmitter import MAX_ABS_YAW_RATE_DEG_S

MOTION_WARN_INTERVAL_NS = 5_000_000_000


class MotionAwareRadar:
  def __init__(self, radar, *, clock=None, subscriber=None):
    self._radar = radar
    self._clock = time.monotonic_ns if clock is None else clock
    self._subscriber = subscriber if subscriber is not None else MotionSubscriber(
      clock=motion_clock() if clock is None else None)
    self._last_warn_ns = None
    self.motion_missing_warnings = 0

  def __getattr__(self, name):
    return getattr(self._radar, name)

  def update(self, can_packets):
    result = self._radar.update(can_packets)
    now = self._clock()
    yaw, timestamp = self._subscriber.poll(now)
    if not self._motion_usable(yaw, timestamp, now):
      self._warn(now, yaw, timestamp)
    return result

  @staticmethod
  def _motion_usable(yaw, timestamp, now):
    return (yaw is not None and math.isfinite(yaw) and
            abs(math.degrees(yaw)) <= MAX_ABS_YAW_RATE_DEG_S and timestamp > 0 and
            0 <= now - timestamp <= MOTION_MAX_AGE_NS)

  def _warn(self, now, yaw, timestamp):
    if self._last_warn_ns is not None and now - self._last_warn_ns < MOTION_WARN_INTERVAL_NS:
      return
    self._last_warn_ns = now
    self.motion_missing_warnings += 1
    try:
      carlog.warning({
        "event": "ars408MotionMissing",
        "hasYaw": yaw is not None,
        "sampleAgeMs": int((now - timestamp) / 1e6) if timestamp > 0 else None,
      })
    except Exception:
      pass
