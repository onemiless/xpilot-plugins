"""Conservative route-relative classification from already decoded Mapbox road segments."""
import math
import numpy as np

PROVIDER = 'mapbox-streets-v8'
MAX_MATCH_M = 8.0
CORRIDOR_HALF_WIDTH_M = 10.0
LOOK_AHEAD_M = 40.0
LOOK_BEHIND_M = 8.0
MIN_ALIGNMENT = math.cos(math.radians(30))
STRUCTURES = frozenset(('none', 'bridge', 'tunnel', 'ford'))
MIN_FORWARD_COVERAGE_M = 30.0
MAX_SEGMENT_GAP_M = 2.0


def fix_confirms_route(snapshot, fix, route_pose, *, align_seconds=0.0, vehicle_fix=None, vehicle_speed_kph=None):
  """Compare phone and vehicle positions at the vehicle observation time."""
  try:
    lon, lat = fix
    route_lon, route_lat, route_bearing = route_pose
    accuracy, heading, speed = snapshot.accuracy_m, snapshot.bearing_deg, snapshot.speed_kph
    values = (lon, lat, route_lon, route_lat, route_bearing, accuracy, heading, speed, align_seconds)
    if (not all(math.isfinite(v) for v in values) or snapshot.route_active is not True or
        snapshot.route_matched is not True or snapshot.gps_weak is not False or snapshot.location_present is not True or
        snapshot.location_source != 'phone' or not 0 < accuracy <= 10 or speed < 30 or
        abs(align_seconds) > 1.4 or abs(lat) > 85):
      return False
    if vehicle_speed_kph is not None and (not math.isfinite(vehicle_speed_kph) or
                                          abs(speed-vehicle_speed_kph) > 8):
      return False
    # Preserve both observation times; this constant-velocity approximation is
    # an offline candidate, not evidence of real-world interpolation accuracy.
    distance = speed / 3.6 * align_seconds
    lat += math.cos(math.radians(heading)) * distance / 110540
    lon += math.sin(math.radians(heading)) * distance / (111320 * math.cos(math.radians(lat)))
    offset = math.hypot((lon-route_lon)*111320*math.cos(math.radians(lat)), (lat-route_lat)*110540)
    angle = abs((heading-route_bearing+180) % 360 - 180)
    if vehicle_fix is not None:
      vlon, vlat = vehicle_fix
      if not all(math.isfinite(v) for v in (vlon, vlat)):
        return False
      vehicle_offset = math.hypot((vlon-route_lon)*111320*math.cos(math.radians(vlat)), (vlat-route_lat)*110540)
      separation = math.hypot((lon-vlon)*111320*math.cos(math.radians(lat)), (lat-vlat)*110540)
      if vehicle_offset > 12 or separation > 12:
        return False
    return offset <= 12 and angle <= 30
  except (AttributeError, TypeError, ValueError):
    return False


def _intersects_corridor(start, end, ego):
  """Clip a segment to the vehicle-aligned rectangular safety corridor."""
  start, end = np.asarray(start, dtype=float) - ego, np.asarray(end, dtype=float) - ego
  lo, hi = 0., 1.
  for a, delta, low, high in ((start[0], end[0]-start[0], -CORRIDOR_HALF_WIDTH_M, CORRIDOR_HALF_WIDTH_M),
                               (start[1], end[1]-start[1], -LOOK_AHEAD_M, LOOK_BEHIND_M)):
    if abs(delta) < 1e-9:
      if not low <= a <= high:
        return False
    else:
      t0, t1 = sorted(((low-a)/delta, (high-a)/delta))
      lo, hi = max(lo, t0), min(hi, t1)
      if lo > hi:
        return False
  return True


def match_mapbox_road(roads, ego, *, complete):
  """Return the matching class/structure, or None when missing or ambiguous.

  Segments are 1-metre screen pixels aligned with the route heading. Nearby
  conflicting geometry anywhere in the forward corridor vetoes the result.
  """
  if complete is not True:
    return None
  ego = np.asarray(ego, dtype=float)
  if ego.shape != (2,) or not np.isfinite(ego).all():
    return None
  matches, corridor, intervals, seeds = set(), set(), [], []
  for start, end, kind, structure in roads:
    start, end = np.asarray(start, dtype=float), np.asarray(end, dtype=float)
    if start.shape != (2,) or end.shape != (2,) or not np.isfinite(start).all() or not np.isfinite(end).all():
      return None
    if not isinstance(kind, str) or not kind or structure not in STRUCTURES:
      if _intersects_corridor(start, end, ego):
        return None
      continue
    delta = end-start
    length2 = float(delta @ delta)
    if length2 < 1e-6:
      continue
    in_corridor = _intersects_corridor(start, end, ego)
    alignment = abs(delta[1]) / math.sqrt(length2)
    if in_corridor:
      corridor.add((kind, structure))
      if alignment >= MIN_ALIGNMENT:
        first, last = (start, end) if start[1] >= end[1] else (end, start)
        intervals.append((kind, structure, ego[1]-first[1], ego[1]-last[1], first[0], last[0]))
    t = np.clip(float((ego-start) @ delta) / length2, 0., 1.)
    distance = float(np.linalg.norm(start+t*delta-ego))
    if distance <= MAX_MATCH_M and alignment >= MIN_ALIGNMENT:
      matches.add((kind, structure))
      if in_corridor:
        seeds.append((distance, intervals[-1]))
  if len(matches) != 1 or corridor != matches:
    return None
  kind, structure = next(iter(matches))
  def lateral(segment, forward):
    _, _, start, end, start_x, end_x = segment
    return start_x + (end_x-start_x) * (forward-start) / (end-start)

  seeds = sorted((distance, seg) for distance, seg in seeds if seg[2] <= MAX_SEGMENT_GAP_M and seg[3] >= 0)
  if not seeds:
    return None
  if len(seeds) > 1 and seeds[1][0] - seeds[0][0] < 1.0 and abs(lateral(seeds[1][1], 0) - lateral(seeds[0][1], 0)) > MAX_SEGMENT_GAP_M:
    return None
  current = seeds[0][1]
  coverage = current[3]
  if abs(lateral(current, min(coverage, MIN_FORWARD_COVERAGE_M))-ego[0]) > CORRIDOR_HALF_WIDTH_M:
    return None
  while coverage < MIN_FORWARD_COVERAGE_M:
    connected = []
    for seg in intervals:
      if (seg[0],seg[1]) != (kind,structure) or seg[2] > coverage + MAX_SEGMENT_GAP_M or seg[3] <= coverage:
        continue
      join = max(coverage, seg[2])
      if abs(lateral(current, join) - lateral(seg, join)) <= MAX_SEGMENT_GAP_M:
        connected.append(seg)
    if not connected:
      return None
    current = max(connected, key=lambda seg: seg[3])
    coverage = current[3]
    if abs(lateral(current, min(coverage, MIN_FORWARD_COVERAGE_M))-ego[0]) > CORRIDOR_HALF_WIDTH_M:
      return None
  return {'provider': PROVIDER, 'matched': True, 'class': kind, 'structure': structure}
