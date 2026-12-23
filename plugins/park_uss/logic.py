"""Pure front-probe decisions. All distances are cm in logical left-to-right order."""
HOLD_NS = 200_000_000


def conditions(p):
  # Only a close center slot can anchor a moving center guard. In particular,
  # neither corner can qualify slot 1 or 4, even with spill into a third slot.
  # Longitudinal corner ease-off uses a tighter 60 cm gate than the 80 cm lateral nudge.
  return {
    "center": (p[2] <= 80 and min(p[1], p[3]) <= 150) or (p[3] <= 80 and min(p[2], p[4]) <= 150),
    "launch": max(p[2], p[3]) <= 100,
    "corner_left": p[0] <= 60 and p[1] <= 150,
    "corner_right": p[5] <= 60 and p[4] <= 150,
    "left": p[0] <= 80 and p[1] <= 150,
    "right": p[5] <= 80 and p[4] <= 150,
  }


class Confirmations:
  def __init__(self):
    self.since = {}

  def update(self, probes, stamp):
    self.since = {k: self.since.get(k, stamp) for k, present in conditions(probes).items() if present}
    return [k for k, start in self.since.items() if stamp - start >= HOLD_NS]


def driving(cs):
  return cs.canValid and str(cs.gearShifter) == "drive"


def alert(cs, flags, p):
  if not driving(cs) or not 0 <= cs.vEgo < 12 / 3.6:
    return None
  close = (p[2] <= 60 and min(p[1], p[3]) <= 150) or (p[3] <= 60 and min(p[2], p[4]) <= 150)
  if ("center" in flags and close) or ("launch" in flags and cs.vEgo < 1.5):
    return "warning", "前方障碍物"
  if cs.vEgo < 8 / 3.6:
    left, right = "corner_left" in flags, "corner_right" in flags
    if left or right:
      return "info", "左前角近距" if left and (not right or p[0] <= p[5]) else "右前角近距"
  return None


class AlertGate:
  """One event per encounter. Missing data and speed changes are not clearance."""
  def __init__(self):
    self.latched = set()
    self.last = {}
    self.clear_since = {}
    self.previous = None

  def update(self, cs, data, now):
    if self.previous is None or not 0 <= now - self.previous <= 150_000_000:
      self.clear_since.clear()
    self.previous = now
    if cs is None or not driving(cs) or "front" not in data:
      self.clear_since.clear()
      return None
    p = data["front"]
    raw = conditions(p)
    for level in tuple(self.latched):
      occupied = (raw["center"] or raw["launch"]) if level == "warning" else (raw["left"] or raw["right"])
      if occupied:
        self.clear_since.pop(level, None)
      elif now - self.clear_since.setdefault(level, now) >= 1_000_000_000:
        self.latched.remove(level)
        del self.clear_since[level]
    candidate = alert(cs, data["flags"], p)
    if candidate:
      level, title = candidate
      if level not in self.latched:
        self.latched.add(level)
        if now - self.last.get(level, -8_000_000_000) >= 8_000_000_000:
          self.last[level] = now
          return level, title
    return None


def guard(cs, long_active, flags):
  if not (long_active and driving(cs) and not cs.gasPressed and not cs.brakePressed and 0 <= cs.vEgo < 25 / 3.6):
    return None
  if cs.vEgo < 1.5 and ("launch" in flags or "center" in flags):
    return "launch"
  if "center" in flags:
    return "center"
  if cs.vEgo < 12 / 3.6 and ("corner_left" in flags or "corner_right" in flags):
    return "corner"
  return None


def tighten(plan, reason):
  # LongControl consumes aTarget and shouldStop. Leave the planner's entire
  # trajectory intact and never release a stop imposed by another filter.
  cap = {"launch": -0.5, "center": -1.6, "corner": -0.8}[reason]
  plan.aTarget = min(plan.aTarget, cap)
  plan.allowThrottle = False
  if reason == "launch":
    plan.shouldStop = True


def nudge(cs, speed, curvature, lane_change, probes, flags):
  # controlsd calls corrections only with CC.latActive. Device-frame curvature
  # is right-positive: LatControlAngle converts -desired_curvature to steering.
  if not (driving(cs) and 2 / 3.6 <= speed < 30 / 3.6 and abs(curvature) < 0.004
          and str(lane_change) == "off" and not (cs.leftBlinker or cs.rightBlinker or cs.steeringPressed)):
    return None
  bias = min(0.001, 0.05 / max(5., speed)**2)
  if "left" in flags and probes[5] >= 150 and not cs.rightBlindspot:
    return curvature + bias
  if "right" in flags and probes[0] >= 150 and not cs.leftBlindspot:
    return curvature - bias
  return None
