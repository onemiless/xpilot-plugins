"""Existing card CAN hook -> broker -> existing phone UDP telemetry field.

Decoder reused from juyun86/openpilot 8866077cdb0bff471a6904bd0ecb4b02d2f0f498.
Receive ages are preserved across the broker; no CAN sender or new listener.
"""
import math
import time
from dataclasses import replace
from types import SimpleNamespace
from .oem_navigation_feedback import OemNavigationFeedback

KIND = 'navigation.vehicle.v1'
PHONE_MAX_AGE_NS = 2_000_000_000
AGES = ('gpsTimeAgeMs', 'gpsPositionAgeMs', 'gpsMotionAgeMs', 'gpsAccuracyAgeMs')


class VehicleGps:
  def __init__(self):
    self.decoder = OemNavigationFeedback()
    self.next_ns = 0

  def observe(self, can_list, now_ns):
    for stamp, frames in can_list:
      values = (SimpleNamespace(address=a, dat=d, src=s) for a, d, s in frames)
      self.decoder.ingest(values, now_ns=stamp, received_ns=now_ns)

  def packet(self, now_ns):
    if now_ns < self.next_ns:
      return None
    self.next_ns = now_ns + 100_000_000
    return {'version': 1, 'source_ns': now_ns, 'telemetry': self.decoder.snapshot(now_ns)}


def telemetry(messages):
  packet = messages.fresh(KIND).get('tesnav')
  if not isinstance(packet, dict) or packet.get('version') != 1:
    return None
  stamp = packet.get('source_ns')
  now = time.monotonic_ns()
  if type(stamp) is not int or not 0 <= now-stamp <= 250_000_000:
    return None
  value = packet.get('telemetry')
  if not isinstance(value, dict):
    return None
  value = dict(value)
  elapsed = (now-stamp+999_999)//1_000_000
  for field in AGES:
    age = value.get(field)
    if age is not None:
      if type(age) is not int or age < 0:
        return None
      value[field] = age+elapsed if age+elapsed < 2500 else None
  if value.get('gpsTimeAgeMs') is None:
    value['gpsTimeMs'] = None
  if value.get('gpsAccuracyAgeMs') is None:
    value['gpsAccuracyRaw'] = None
  if any(value.get(k) is None for k in ('gpsPositionAgeMs', 'gpsMotionAgeMs')):
    value.update(gpsStatus='stale', latitude=None, longitude=None, accuracyValue=None)
  return value


def model_observation(snapshot, messages, now_ns=None):
  """Use existing destination intent and original vehicle observation ages.

  Position reception time is used for extrapolation; the oldest required CAN
  observation separately bounds freshness. These are reception, not GNSS fix times.
  """
  if snapshot is None or snapshot.navigation_mode != 'realtime' or snapshot.destination is None:
    return None, None, None
  packet = messages.fresh(KIND).get('tesnav')
  now = time.monotonic_ns() if now_ns is None else now_ns
  if not isinstance(packet, dict) or packet.get('version') != 1:
    return None, None, None
  stamp, value = packet.get('source_ns'), packet.get('telemetry', {})
  if type(stamp) is not int or not 0 <= now-stamp <= 250_000_000 or value.get('gpsStatus') != 'observed':
    return None, None, None
  ages = [value.get(k) for k in ('gpsTimeAgeMs', 'gpsPositionAgeMs', 'gpsMotionAgeMs')]
  if any(type(a) is not int or not 0 <= a < 2500 for a in ages) or value.get('gpsTimeMs') is None:
    return None, None, None
  # Ages were floored to milliseconds; use the earliest possible observation.
  position_stamp = stamp-(ages[1]+1)*1_000_000
  oldest_stamp = stamp-(max(ages)+1)*1_000_000
  try:
    latitude, longitude = float(value['latitude']), float(value['longitude'])
    accuracy = float(value['accuracyValue'])
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180 and 0 < accuracy <= 30):
      return None, None, None
  except (TypeError, KeyError, ValueError):
    return None, None, None
  return replace(snapshot, latitude=latitude, longitude=longitude, accuracy_m=accuracy,
                 coordinate_system='gcj02', location_present=True, gps_weak=False), position_stamp, oldest_stamp


CAR_SPEED_MAX_AGE_NS = 500_000_000


def with_car_speed(snapshot, speed_mps, *, stamp_ns, now_ns, valid):
  """Use a fresh, valid carState speed for map extrapolation, regardless of GPS source."""
  if (snapshot is None or valid is not True or type(stamp_ns) is not int or
      type(now_ns) is not int or not 0 <= now_ns - stamp_ns <= CAR_SPEED_MAX_AGE_NS or
      type(speed_mps) not in (int, float) or not math.isfinite(speed_mps) or not 0 <= speed_mps <= 300 / 3.6):
    return None
  return replace(snapshot, speed_kph=float(speed_mps) * 3.6)


def phone_observation(snapshot, clock, now_ns):
  """Phone fix fallback when the vehicle GPS is missing: calibrated timestamp, caller dead-reckons the rest."""
  if snapshot is None or snapshot.navigation_mode != 'realtime' or not snapshot.location_present:
    return None, None
  if snapshot.gps_weak or snapshot.accuracy_m <= 0 or snapshot.accuracy_m > 30 or snapshot.coordinate_system != 'gcj02':
    return None, None
  stamp = clock.stamp(snapshot)
  if not 0 < now_ns - stamp <= PHONE_MAX_AGE_NS:
    return None, None
  return snapshot, stamp
