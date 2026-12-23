"""Synthetic observations in camera coordinates, with left-positive radar tracks."""
from pathlib import Path
from types import SimpleNamespace as NS

import math
import pytest

from openpilot.tesla import manifest
from .. import lat_track, uss_compat
from ..plugin import SmartLead


class Observations(dict):
  def update(self, timeout):
    assert timeout == 0


@pytest.fixture
def scene(monkeypatch):
  errors = NS(canError=False, radarFault=False, wrongConfig=False, radarUnavailableTemporary=False)
  cs = NS(canValid=True, gearShifter="drive", steeringPressed=False, brakePressed=False,
          leftBlinker=False, rightBlinker=False, leftBlindspot=False, rightBlindspot=False)
  model = NS(action=NS(desiredCurvature=0.), meta=NS(laneChangeState="off"), laneLineProbs=[0.] * 4,
             position=NS(x=list(range(51)), y=[0.] * 51), orientationRate=NS(z=[0.]),
             leadsV3=[NS(prob=.95, x=[15.], y=[.55])])
  lead = NS(present=True, modelProb=.95, dRel=13.48, yRel=-.55, radar=True, radarTrackId=7)
  point = NS(trackId=7, dRel=lead.dRel, yRel=lead.yRel)
  sm = Observations(carState=cs, modelV2=model, radarState=NS(leadOne=lead, radarErrors=errors),
                    radarTracks=NS(points=[point], errors=errors))
  sm.seen, sm.valid, sm.alive = (dict.fromkeys(sm, True) for _ in range(3))
  sm.logMonoTime = dict.fromkeys(sm, 3_000_000_000)
  monkeypatch.setattr(uss_compat, "reader", lambda: None)
  track = lat_track.LatTrack(sm)

  def tick(count=1, curvature=0., speed=10.):
    for _ in range(count):
      for key in sm:
        sm.logMonoTime[key] += 50_000_000
      sm["radarState"].mdMonoTime = sm.logMonoTime["modelV2"]
      value = track.update(sm, speed, curvature)
    return value

  return NS(sm=sm, cs=cs, model=model, lead=lead, point=point, track=track, tick=tick)


def test_lateral_only_and_both_switches(monkeypatch):
  root = Path(__file__).resolve().parents[1]
  m = manifest.parse(root / "plugin.json")
  assert manifest.compatible(m, manifest.HOST_CAPS) == (True, "")
  assert not manifest.layout_problems(root)
  assert tuple(m.claims) == ("lat.correction",)
  assert "long_planner" not in vars(SmartLead)
  assert {key: spec["default"] for key, spec in m.params.items()} == {"ExtSmartLead": "0", "ExtSmartLeadLatTrack": "0"}
  monkeypatch.setattr(lat_track, "LatTrack", lambda: True)
  for main in (False, True):
    for sub in (False, True):
      params = NS(get_bool={"ExtSmartLead": main, "ExtSmartLeadLatTrack": sub}.__getitem__)
      assert bool(SmartLead.lat_correction(None, params)) == (main and sub)


@pytest.mark.parametrize("sign", [-1, 1])
@pytest.mark.parametrize("marked", [False, True])
def test_ramp_limits_and_side_veto(scene, sign, marked):
  scene.model.laneLineProbs[1] = float(marked)
  scene.point.yRel = scene.lead.yRel = -sign * .55
  scene.model.leadsV3[0].y = [sign * .55]
  track = scene.track
  assert scene.tick(4) is None
  for _ in range(36):
    last = track.delta
    scene.tick()
    assert abs(track.delta - last) * 100 <= .02251
  assert 0 < track.delta * sign * 100 <= (.12001 if marked else .30001)
  points = scene.sm["radarTracks"].points
  points.append(NS(trackId=9, dRel=13., yRel=-sign * 2.))
  assert scene.tick() is None and track.reason == "side_radar"
  points.pop()
  assert scene.tick() is None and track.reason == "veto_cooldown"
  assert scene.tick(9) is not None


@pytest.mark.parametrize("sign", [-1, 1])
def test_follow_constant_radius_without_cutting_corner(scene, sign):
  radius = 100.
  x, y = radius * math.sin(.2), sign * radius * (1 - math.cos(.2))
  for _ in range(20):
    x, y = lat_track.move(x, y, 10., sign * .1, .05)
  assert (x, y) == pytest.approx((radius * math.sin(.1), sign * radius * (1 - math.cos(.1))))
  md = scene.model
  md.orientationRate.z = [sign * .1]
  md.position.y = [sign * (radius - math.sqrt(radius**2 - x**2)) for x in md.position.x]
  md.leadsV3[0].y = [md.position.y[15]]
  scene.point.yRel = scene.lead.yRel = -md.position.y[15]
  for _ in range(45):
    scene.tick(curvature=sign * .01)
    assert scene.track.delta == pytest.approx(0.)
  assert scene.track.reason == "deadband"


def test_no_real_turn_reversal(scene):
  for _ in range(35):
    value = scene.tick(curvature=-.002)
    assert value is None or value < 0.
  assert scene.tick(curvature=-.0001) > 0.


def test_target_change_and_vision_only(scene):
  assert scene.tick(30) > 0.
  scene.lead.radarTrackId = scene.point.trackId = 9
  assert scene.tick() is None and scene.track.reason == "id_change"
  scene.sm.seen["radarState"] = scene.sm.seen["radarTracks"] = False
  assert scene.tick(30) > 0. and scene.track.key == -1
  scene.model.leadsV3[0].y = [1.2]
  assert scene.tick() is None and scene.track.reason == "lead_offset"


@pytest.mark.parametrize("key,reason", [("radarTracks", "tracks_stale"), ("radarState", "radar_stale"),
                                        ("carState", "driver_or_bounds"), ("modelV2", "driver_or_bounds")])
def test_stale_data_clears_path(scene, key, reason):
  assert scene.tick(30) > 0.
  scene.sm.logMonoTime[key] -= 150_000_001
  assert scene.track.update(scene.sm, 10., 0.) is None
  assert scene.track.reason == reason and not scene.track.points


@pytest.mark.parametrize("key", ["leftBlinker", "rightBlinker", "steeringPressed", "brakePressed"])
def test_driver_override(scene, key):
  assert scene.tick(30) > 0.
  setattr(scene.cs, key, True)
  assert scene.tick() is None and not scene.track.points


def test_jitter_and_discontinuity(scene):
  scene.tick(30)
  count = len(scene.track.points)
  scene.point.dRel -= .65
  scene.tick()
  assert len(scene.track.points) >= count - 1
  scene.point.dRel += .65
  scene.point.yRel -= .38
  assert scene.tick() is None and scene.track.reason == "lateral_speed"
  scene.tick()
  scene.point.dRel -= 1.
  assert scene.tick() is None and scene.track.reason == "discontinuity"


def test_radar_fault_and_mismatched_target(scene):
  scene.point.trackId = 10
  assert scene.tick() is None and scene.track.reason == "association"
  scene.sm["radarTracks"].errors.canError = True
  assert scene.tick() is None and scene.track.reason == "tracks_stale"


@pytest.mark.parametrize("sign", [-1, 1])
def test_blindspot_and_side_probes(scene, sign):
  side = "leftBlindspot" if sign < 0 else "rightBlindspot"
  setattr(scene.cs, side, True)
  assert lat_track.blocked(sign, scene.cs, [], 7, None) == "blindspot"
  setattr(scene.cs, side, False)
  front = [500] * 6
  front[0 if sign < 0 else 5] = 120
  data = {"front": front, "flags": []}
  assert lat_track.blocked(sign, scene.cs, [], 7, data) == "uss_side"
  assert lat_track.blocked(-sign, scene.cs, [], 7, data) is None
  data["front"] = [500, 500, 60, 60, 500, 500]
  assert lat_track.blocked(sign, scene.cs, [], 7, data) is None


def test_uss_clocks_payload_and_low_speed_priority(scene, monkeypatch):
  monkeypatch.delenv("REPLAY", raising=False)
  monkeypatch.setattr(uss_compat, "time", NS(monotonic_ns=lambda: 3_000_000_000, CLOCK_BOOTTIME=7,
                                             clock_gettime_ns=lambda clock: 8_000_000_000))
  front = [55, 110, 500, 500, 500, 500]
  data = dict(front=front, raw=front[:], reversed=False, flags=["left"], front_rx=3_000_000_000, front_ns=8_000_000_000)

  def latest(kind, source):
    assert (kind, source) == ("uss.state", "park_uss")
    return data

  scene.track.msgs = NS(latest=latest)
  assert scene.tick(speed=5.) is None and scene.track.reason == "uss_yield"
  for change in [dict(front_rx=3_000_000_001), dict(front_ns=7_849_999_999), dict(flags=["right"]),
                 dict(front=[True] * 6), dict(raw=[1] * 6), dict(reversed=1), dict(front_ns=None)]:
    with monkeypatch.context() as patch:
      for key, value in change.items():
        patch.setitem(data, key, value)
      assert uss_compat.read(scene.track.msgs) is None
  assert uss_compat.read(None) is None
