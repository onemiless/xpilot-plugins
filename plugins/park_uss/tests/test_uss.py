"""Loss, corruption, clock skew, corner spill, overrides and unsafe plan edits."""
from types import SimpleNamespace as NS

import pytest

from ..decoder import FRONT, REAR, Stream, decode
from ..logic import AlertGate, Confirmations, alert, guard, nudge, tighten

MS = 1_000_000
OFFSET = 7200 * 1000 * MS
CLEAR = [500] * 6
CENTER = [500, 75, 65, 500, 500, 500]
CLOSE = [500, 75, 60, 500, 500, 500]
SPILL = [29, 41, 87, 500, 500, 377]
RAIN = [500, 500, 500, 61, 500, 500]


def frame(values, counter, addr=FRONT):
  bits = sum(cm << (9 * i) for i, cm in enumerate(values)) | ((counter % 4) << 54)
  data = bits.to_bytes(7, "little")
  return data + bytes([(sum(data) + (addr >> 8) + (addr & 255)) & 255])


def car(**kwargs):
  data = dict(vEgo=2., canValid=True, gearShifter="drive", gasPressed=False, brakePressed=False,
              steeringPressed=False, leftBlinker=False, rightBlinker=False, leftBlindspot=False, rightBlindspot=False)
  return NS(**(data | kwargs))


def held(values, ms=200):
  timer = Confirmations()
  for t in range(0, ms + 1, 40):
    flags = timer.update(values, t * MS)
  return flags


@pytest.mark.parametrize("addr", [FRONT, REAR])
def test_decode(addr):
  values = [1, 2, 499, 500, 265, 14]
  data = frame(values, 3, addr)
  assert decode(addr, data) == (values, 3)
  assert decode(addr, data[:-1]) is None
  assert decode(addr, data + b"x") is None
  assert decode(addr, data[:-1] + bytes([data[7] ^ 1])) is None
  assert decode(addr, frame(CLEAR, 0, addr)) == (CLEAR, 0)
  assert decode(0x123, frame(CLEAR, 2, 0x123)) is None


@pytest.mark.parametrize("bad", [0, 501, 510, 511, "dlc", "sum", "skip", "gap", "duplicate", "receipt"])
def test_continuity(bad):
  stream = Stream(FRONT)
  for i in range(7):
    stream.feed(frame(CENTER, i), OFFSET + i * 40 * MS, i * 40 * MS)
    assert stream.healthy == (i > 0)
    assert ("center" in stream.flags) == (i >= 5)
  data = frame(CENTER, 7)
  if isinstance(bad, int):
    data = frame(CENTER[:-1] + [bad], 7)
  elif bad == "dlc":
    data = data[:-1]
  elif bad == "sum":
    data = data[:-1] + bytes([data[7] ^ 1])
  elif bad == "skip":
    data = frame(CENTER, 8)
  stamp = {"gap": 371, "duplicate": 240}.get(bad, 280) * MS
  receipt = (391 if bad == "receipt" else 280) * MS
  stream.feed(data, OFFSET + stamp, receipt)
  assert not stream.healthy and not stream.flags and stream.raw is None
  stream.feed(frame(CENTER, 8), OFFSET + stamp + 40 * MS, receipt + 40 * MS)
  assert not stream.flags


def test_domains_and_stale():
  stream = Stream(FRONT, reverse=True)
  for i in range(3):
    stream.feed(frame(SPILL, i), OFFSET + i * 130 * MS, i * 130 * MS)
  assert stream.raw == SPILL and stream.values == SPILL[::-1] and stream.flags == ["corner_right", "right"]
  assert stream.fresh(410 * MS, OFFSET + 410 * MS)
  assert not stream.fresh(410 * MS + 1, None)
  assert not stream.healthy and not stream.flags
  for i in range(2):
    stream.feed(frame(SPILL, i), OFFSET + (500 + i * 40) * MS, (500 + i * 40) * MS)
  assert stream.healthy
  assert not stream.fresh(541 * MS, OFFSET * 2)  # resume, MONOTONIC hardly moved


def test_spill_and_rain():
  assert held(RAIN) == [] and held(CLEAR) == []
  assert held(SPILL) == ["corner_left", "left"]
  assert guard(car(vEgo=0.52), True, held(SPILL)) == "corner"
  # 61..80 cm still nudges but does not notify or brake.
  mid_corner = [70, 100, 500, 500, 500, 500]
  assert held(mid_corner) == ["left"]
  assert not alert(car(vEgo=2.0), held(mid_corner), mid_corner)
  assert nudge(car(vEgo=2.0), 2.0, 0.0, "off", mid_corner, held(mid_corner)) > 0
  assert guard(car(vEgo=2.0), True, held(mid_corner)) is None
  tight_corner = [60, 100, 500, 500, 500, 500]
  assert guard(car(vEgo=2.0), True, held(tight_corner)) == "corner"
  assert not guard(car(), True, held(RAIN))
  assert not alert(car(), held(RAIN), RAIN)
  assert nudge(car(), 2, 0, "off", RAIN, held(RAIN)) is None
  assert not held(CENTER, 160)
  assert "center" in held(CENTER)
  assert guard(car(), True, held(CENTER)) == "center"
  assert guard(car(vEgo=0), True, held(CENTER)) == "launch"
  assert guard(car(vEgo=0), True, held([500, 500, 95, 95, 500, 500])) == "launch"


def test_hold_breaks_and_switches_sides():
  timer = Confirmations()
  for i in range(5):
    assert not timer.update(SPILL, i * 40 * MS)
  assert not timer.update(SPILL[::-1], 200 * MS)
  assert not timer.update(CLEAR, 240 * MS)
  assert not timer.update(SPILL, 280 * MS)


@pytest.mark.parametrize("kwargs", [{"gearShifter": "reverse"}, {"canValid": False}, {"gasPressed": True},
                                    {"brakePressed": True}, {"vEgo": 25 / 3.6}, {"vEgo": -1}, {"vEgo": float("nan")}])
def test_guard_veto(kwargs):
  assert not guard(car(**kwargs), True, held(CENTER))


def test_thresholds():
  assert not guard(car(), False, held(CENTER))
  assert not guard(car(vEgo=12 / 3.6), True, held(SPILL))
  assert guard(car(vEgo=1.5), True, held(CENTER)) == "center"
  assert not alert(car(vEgo=12 / 3.6), held(CLOSE), CLOSE)
  assert not alert(car(gearShifter="park"), held(CLOSE), CLOSE)


@pytest.mark.parametrize("reason,cap,stop", [("launch", -0.5, True), ("center", -1.6, False), ("corner", -0.8, False)])
@pytest.mark.parametrize("base", [-3., -0.6, 1.])
def test_tighten_only(reason, cap, stop, base):
  p = NS(aTarget=base, speeds=[1., 0.], accels=[base, -4.], jerks=[-1., 1.], shouldStop=False, allowThrottle=True)
  tighten(p, reason)
  assert p.aTarget == min(base, cap) and p.shouldStop == stop and not p.allowThrottle
  assert p.speeds == [1., 0.] and p.accels == [base, -4.] and p.jerks == [-1., 1.]
  p.shouldStop = True
  tighten(p, "corner")
  assert p.shouldStop and not p.allowThrottle


@pytest.mark.parametrize("left", [True, False])
def test_right_positive_curvature(left):
  values = SPILL if left else SPILL[::-1]
  flags = held(values)
  for speed in [2 / 3.6, 2., 8.3]:
    result = nudge(car(vEgo=speed), speed, 0.001, "off", values, flags)
    delta = result - 0.001
    assert (delta > 0 if left else delta < 0) and abs(delta) * max(5, speed)**2 < 0.5
  for key in ("steeringPressed", "leftBlinker", "rightBlinker", "rightBlindspot" if left else "leftBlindspot"):
    assert nudge(car(**{key: True}), 2, 0, "off", values, flags) is None
  for cs, speed, curve, lane in [(car(), 0.5, 0, "off"), (car(), 30 / 3.6, 0, "off"), (car(), 2, -0.004, "off"),
                                 (car(), 2, 0, "preLaneChange"), (car(canValid=False), 2, 0, "off"),
                                 (car(gearShifter="reverse"), 2, 0, "off")]:
    assert nudge(cs, speed, curve, lane, values, flags) is None
  blocked = values.copy()
  blocked[5 if left else 0] = 149
  assert nudge(car(), 2, 0, "off", blocked, flags) is None


def test_alert_limits_and_priority():
  assert not alert(car(), held(CENTER), CENTER)
  assert not alert(car(vEgo=8 / 3.6), held(SPILL), SPILL)
  assert not alert(car(canValid=False), held(CLOSE), CLOSE)
  assert not alert(car(), held(CLOSE, 160), CLOSE)
  assert alert(car(), held(CLOSE), CLOSE) == ("warning", "前方障碍物")
  launch = [500, 500, 95, 95, 500, 500]
  assert not alert(car(vEgo=1.5), held(launch), launch)
  assert alert(car(vEgo=0), held(launch), launch)[0] == "warning"
  both = [40, 70, 500, 500, 80, 30]
  assert alert(car(), held(both), both) == ("info", "右前角近距")
  both[2] = 55
  assert alert(car(), held(both), both)[0] == "warning"


def test_rearm_requires_clearance_and_new_entry():
  gate = AlertGate()
  def step(t, p, speed=2.):
    data = {"front": p, "flags": held(p)} if p else {}
    return gate.update(car(vEgo=speed), data, t * MS)
  assert step(0, SPILL)[0] == "info"
  assert step(10, CLOSE)[0] == "warning"  # corner must not block escalation
  for t in range(100, 9100, 100):
    assert not step(t, CLOSE, 10. if t < 5000 else 2.)
  for t in range(9100, 10000, 100):
    assert not step(t, CLEAR)
  assert not step(10000, None)
  assert not step(10100, CLEAR)
  assert not step(10200, CLOSE)
  for t in range(10300, 11400, 100):
    assert not step(t, CLEAR)
  assert step(11400, CLOSE)[0] == "warning"
  for t in range(11500, 12600, 100):
    assert not step(t, CLEAR)
  assert not step(12600, CLOSE)  # entered during cooldown
  assert not step(21000, CLOSE)  # cooldown expiry alone cannot retrigger
