"""Right-positive model coordinates. Never use line-of-sight pursuit of the current lead."""
from collections import deque
import math
import numpy as np
from . import uss_compat

STALE = 150_000_000


def move(x, y, speed, yaw, dt):
  """Apply the inverse constant-twist ego transform to a previously observed road point."""
  angle = yaw * dt
  s, c = math.sin(angle), math.cos(angle)
  dx, dy = (speed * s / yaw, speed * (1 - c) / yaw) if abs(yaw) > 1e-6 else (speed * dt, 0.)
  return c * (x - dx) + s * (y - dy), -s * (x - dx) + c * (y - dy)


def blocked(delta, cs, points, main_id, uss):
  if not delta:
    return None
  left = delta < 0
  if (cs.leftBlindspot if left else cs.rightBlindspot):
    return "blindspot"
  if uss:
    side = "left" if left else "right"
    if side in uss["flags"] or "corner_" + side in uss["flags"] or min(uss["front"][:2] if left else uss["front"][4:]) <= 120:
      return "uss_side"
  for pt in points:
    if pt.trackId != main_id and -3 <= pt.dRel <= 25 and .8 <= (pt.yRel if left else -pt.yRel) <= 3.8:
      return "side_radar"
  return None


def healthy(sm, k, now):
  return sm.seen[k] and sm.valid[k] and sm.alive[k] and 0 < sm.logMonoTime[k] and 0 <= now - sm.logMonoTime[k] <= STALE


def fault(errors):
  return errors.canError or errors.radarFault or errors.wrongConfig or errors.radarUnavailableTemporary


class LatTrack:
  def __init__(self, radar=None):
    if radar is None:
      from openpilot.cereal import messaging
      radar = messaging.SubMaster(['radarState', 'radarTracks'])
    self.radar, self.msgs = radar, uss_compat.reader()
    self.last = 0
    self._clear("startup")

  def _clear(self, reason):
    self.reason = reason
    self.key, self.stamp = None, 0
    self.points = deque(maxlen=128)
    self.errors = deque(maxlen=20)
    self.delta = 0.
    self.veto_until = 0
    return None

  def update(self, sm, v_ego, curvature):
    from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA
    radar = self.radar
    radar.update(0)
    uss = uss_compat.read(self.msgs)
    cs, md = sm['carState'], sm['modelV2']
    now = max(sm.logMonoTime['carState'], sm.logMonoTime['modelV2'])
    # Private sockets can be drained shortly after the host snapshot.
    now = max(now, *(radar.logMonoTime[k] for k in ('radarState', 'radarTracks')))
    dt = (now - self.last) * 1e-9
    self.last = now
    if dt < 0 or dt > .15:
      self._clear("gap")
      dt = 0.
    if (not healthy(sm, 'carState', now) or not healthy(sm, 'modelV2', now) or not cs.canValid
        or not 2. <= v_ego <= 22. or str(cs.gearShifter) != "drive" or str(md.meta.laneChangeState) != "off"
        or cs.leftBlinker or cs.rightBlinker or cs.steeringPressed or cs.brakePressed
        or not abs(curvature) < .015 or not abs(md.action.desiredCurvature) < .015):
      return self._clear("driver_or_bounds")
    if v_ego < 30 / 3.6 and uss and uss["flags"]:
      return self._clear("uss_yield")
    if (len(md.laneLineProbs) < 3 or not len(md.orientationRate.z) or not len(md.leadsV3)
        or len(md.position.x) != len(md.position.y) or len(md.position.x) < 3):
      return self._clear("model")
    # Tesla carState.yawRate is unpopulated. orientationRate.z is right-positive.
    yaw = md.orientationRate.z[0]
    lane = (md.laneLineProbs[1], md.laneLineProbs[2])
    xs, ys = list(md.position.x), list(md.position.y)
    if (not abs(yaw) < .45 or not all(0 <= p <= 1 for p in lane)
        or not all(math.isfinite(z) for z in xs + ys) or any(b <= a for a, b in zip(xs, xs[1:]))):
      return self._clear("model")
    marked = max(lane) >= .5
    limit = .12 if marked else .30
    envelope = .68 if marked else .95
    look = min(18., max(6., .9 * v_ego))
    pred = md.leadsV3[0]
    if not (pred.prob > .75 and len(pred.x) and len(pred.y) and math.isfinite(pred.y[0]) and math.isfinite(pred.x[0])):
      return self._clear("vision")
    tracks = ()
    if radar.seen['radarTracks']:
      if not healthy(radar, 'radarTracks', now) or fault(radar['radarTracks'].errors):
        return self._clear("tracks_stale")
      tracks = radar['radarTracks'].points
      if any(not (math.isfinite(p.dRel) and math.isfinite(p.yRel)) for p in tracks):
        return self._clear("tracks_invalid")
    lead = None
    if radar.seen['radarState']:
      rs = radar['radarState']
      if not healthy(radar, 'radarState', now) or not 0 < rs.mdMonoTime <= now or now - rs.mdMonoTime > STALE or fault(rs.radarErrors):
        return self._clear("radar_stale")
      lead = rs.leadOne
      if not lead.present or not lead.modelProb > .65:
        return self._clear("no_lead")
    if lead is not None and lead.radar:
      key = lead.radarTrackId
      pt = next((p for p in tracks if p.trackId == key), None)
      if pt is None or key < 0 or not abs(pt.dRel - lead.dRel) < 3. or not abs(pt.yRel - lead.yRel) < .8:
        return self._clear("association")
      x, y, stamp = pt.dRel + RADAR_TO_CAMERA, -pt.yRel, radar.logMonoTime['radarTracks']
      if abs(x - pred.x[0]) > max(3., .15*x) or abs(y - pred.y[0]) > .85:
        return self._clear("association")
    else:
      key, x, y, stamp = -1, pred.x[0], pred.y[0], sm.logMonoTime['modelV2']
    if self.key is not None and self.key != key:
      return self._clear("id_change")
    self.key = key
    if not (xs[0] <= look <= x <= min(45., xs[-1]) and xs[0] <= pred.x[0] <= xs[-1]):
      return self._clear("range")
    if abs(pred.y[0] - np.interp(pred.x[0], xs, ys)) > envelope:
      return self._clear("lead_offset")
    if dt:
      self.points = deque((move(px, py, v_ego, yaw, dt) for px, py in self.points), maxlen=128)
    while self.points and self.points[0][0] < look - 4.:
      self.points.popleft()
    if stamp != self.stamp:
      if self.stamp and not 0 < stamp - self.stamp <= STALE:
        return self._clear("sample_gap")
      self.stamp = stamp
      x, y = move(x, y, v_ego, yaw, (now-stamp)*1e-9)
      err = y - np.interp(x, xs, ys)
      if abs(err) > envelope:
        return self._clear("lead_offset")
      while self.errors and stamp - self.errors[0][0] > 600_000_000:
        self.errors.popleft()
      if self.errors:
        t0, old = self.errors[0]
        if abs(err-old) > .16 + .6 * (stamp-t0)*1e-9 or abs(err-self.errors[-1][1]) > .32:
          return self._clear("lateral_speed")
      self.errors.append((stamp, err))
      append = True
      if self.points:
        dx = x - self.points[-1][0]
        if dx <= -.35 or dx > 4.5 or abs(y-self.points[-1][1]) > .45:
          return self._clear("discontinuity")
        if dx < .15:
          append = False
      if append:
        self.points.append((x, y))
    if (len(self.points) < 5 or self.points[-1][0] - self.points[0][0] < 2.
        or not self.points[0][0] <= look <= self.points[-1][0]):
      self.reason, self.delta = "span", 0.
      return None
    xx, yy = zip(*self.points)
    if any(b <= a for a, b in zip(xx, xx[1:])):
      return self._clear("nonmonotone")
    error = float(np.interp(look, xx, yy) - np.interp(look, xs, ys))
    if abs(error) > envelope:
      return self._clear("crumb_offset")
    if now < self.veto_until:
      self.reason, self.delta = "veto_cooldown", 0.
      return None
    cap = min(.003, limit / max(5., v_ego)**2)
    goal = max(-cap, min(cap, .45 * error / look**2))
    if abs(error) < .06:
      goal = 0.
    step = .45 * dt / max(5., v_ego)**2
    delta = max(-cap, min(cap, max(self.delta-step, min(self.delta+step, goal))))
    # Do not reverse a real turn; allow gentle left/right avoidance on near-straight roads.
    if abs(curvature) >= .0015 and curvature * delta < 0 and abs(delta) > .8 * abs(curvature):
      delta = -.8 * curvature
    why = blocked(delta, cs, tracks, key, uss)
    if why:
      self.reason, self.delta = why, 0.
      self.veto_until = now + 400_000_000
      return None
    self.reason, self.delta = "tracking" if delta else "deadband", delta
    return curvature + delta
