"""MotionAwareRadar must report the radar's health, not the plugin's motion input.

Failure cases this check pins (it fails on 0.2.2):
F1 a receiver that delivers points must not be relabelled radarUnavailableTemporary
   just because ego-motion is missing, stale or uncalibrated;
F2 the wrapper must pass those points through untouched, not drop or rewrite them;
F3 the missing-motion note is rate limited instead of firing every radar cycle;
F4 the wrapper must not invent a RadarData when the receiver published nothing.
"""
import pytest

from opendbc.car import structs

from ..motion_health import MOTION_WARN_INTERVAL_NS, MotionAwareRadar

NOW = 10_000_000_000
HEALTHY_YAW = 0.05  # rad/s, ~2.9 deg/s


class FakeRadar:
  def __init__(self, healthy: bool) -> None:
    self.healthy = healthy
    self.calls = 0

  def update(self, can_packets):
    self.calls += 1
    if not self.healthy:
      return None
    ret = structs.RadarData()
    point = structs.RadarData.RadarPoint()
    point.trackId = 7
    point.dRel = 25.0
    point.yRel = 0.5
    point.vRel = -2.0
    ret.points = [point]
    return ret


class FakeMotion:
  def __init__(self, yaw: float | None) -> None:
    self.yaw = yaw

  def poll(self, now):
    return (self.yaw, NOW) if self.yaw is not None else (None, 0)


def wrap(radar_healthy: bool, yaw: float | None, now: int = NOW) -> MotionAwareRadar:
  return MotionAwareRadar(FakeRadar(radar_healthy), clock=lambda: now, subscriber=FakeMotion(yaw))


def test_missing_motion_does_not_mark_a_working_radar_unavailable() -> None:
  out = wrap(True, None).update([])
  assert out is not None
  assert out.errors.radarUnavailableTemporary is False


def test_points_pass_through_unchanged_when_motion_is_missing() -> None:
  out = wrap(True, None).update([])
  assert len(out.points) == 1
  assert out.points[0].trackId == 7
  assert out.points[0].dRel == 25.0


def test_healthy_radar_and_healthy_motion_stay_clean() -> None:
  out = wrap(True, HEALTHY_YAW).update([])
  assert out is not None and out.errors.radarUnavailableTemporary is False


def test_no_radar_data_is_not_invented() -> None:
  assert wrap(False, HEALTHY_YAW).update([]) is None
  assert wrap(False, None).update([]) is None


def test_missing_motion_note_is_rate_limited() -> None:
  wrapper = wrap(True, None)
  for _ in range(20):
    wrapper.update([])
  assert wrapper.motion_missing_warnings == 1

  later = MotionAwareRadar(FakeRadar(True), clock=lambda: NOW + MOTION_WARN_INTERVAL_NS,
                           subscriber=FakeMotion(None))
  for _ in range(20):
    later.update([])
  assert later.motion_missing_warnings == 1


def test_recovery_stops_the_note() -> None:
  wrapper = wrap(True, HEALTHY_YAW)
  for _ in range(5):
    wrapper.update([])
  assert wrapper.motion_missing_warnings == 0


@pytest.mark.parametrize("age,warnings", [(0, 0), (150_000_000, 0), (150_000_001, 1), (-1, 1)])
def test_live_health_after_suspend(monkeypatch, age, warnings):
  from types import SimpleNamespace
  from .. import motion_health
  from ..motion_subscriber import MotionSubscriber
  from .test_motion import Snapshot, Calibrator

  sm = Snapshot()
  sm.update = lambda timeout: None
  monkeypatch.setattr(motion_health, "time", SimpleNamespace(monotonic_ns=lambda: 1_000_000_000))
  monkeypatch.setattr(motion_health, "motion_clock", lambda: lambda: 3_000_000_000 + age)
  monkeypatch.setattr(motion_health, "MotionSubscriber",
                      lambda clock: MotionSubscriber(sm=sm, calibrator=Calibrator(), clock=clock))
  wrapper = MotionAwareRadar(FakeRadar(True))
  assert wrapper.update([]).points[0].trackId == 7
  assert wrapper.motion_missing_warnings == warnings
  injected = MotionAwareRadar(FakeRadar(True), clock=lambda: 3_000_000_000)
  assert injected.update([]).points[0].trackId == 7
  assert injected.motion_missing_warnings == 0
