"""Independent GPS sidecar bound to an already admitted navigation snapshot."""
import json
import math
from dataclasses import replace

from .protocol import _reject_duplicate_keys

CLOCK_RESERVE_NS = 100_000_000


class PhoneFixStore:
  def __init__(self):
    self.value = None

  def accept(self, body, peer, store, wall_ms, mono):
    if not isinstance(body, bytes) or not 0 < len(body) <= 1024:
      return False
    try:
      value = json.loads(body, object_pairs_hook=_reject_duplicate_keys)
    except (ValueError, UnicodeDecodeError, RecursionError):
      return False
    if not isinstance(value, dict) or value.get('messageType') != 'navassist_phone_fix':
      return False
    keys = {'messageType', 'schemaVersion', 'sessionId', 'sequence', 'routeRevision', 'sourceWallTimeMs',
            'observedAtMs', 'fixElapsedMs', 'latitude', 'longitude', 'accuracyM', 'bearingDeg', 'speedKph', 'routeMatchSource'}
    snap = store.current(wall_ms, mono)
    if (set(value) != keys or type(value['schemaVersion']) is not int or value['schemaVersion'] != 3 or
        snap is None or peer != store.owner or value['sessionId'] != snap.session_id or
        type(value['sequence']) is not int or value['sequence'] != snap.sequence or
        type(value['routeRevision']) is not int or value['routeRevision'] != snap.route_revision or
        type(value['sourceWallTimeMs']) is not int or value['sourceWallTimeMs'] != snap.source_wall_time_ms or
        type(value['observedAtMs']) is not int or not 0 <= snap.source_wall_time_ms-value['observedAtMs'] <= 2000 or
        type(wall_ms) is not int or not 0 <= wall_ms-value['observedAtMs'] <= 2000 or
        type(mono) not in (float, int) or not math.isfinite(mono) or mono <= 0 or
        type(value['fixElapsedMs']) is not int or not 0 < value['fixElapsedMs'] < 2**63 or
        value['routeMatchSource'] != 'sdk' or snap.route_matched is not True or not snap.route_active):
      raise ValueError('Invalid phone fix binding')
    limits = {'latitude': (-90, 90), 'longitude': (-180, 180), 'accuracyM': (0.01, 30),
              'bearingDeg': (0, 359.999999), 'speedKph': (0, 300)}
    if any(type(value[k]) not in (int, float) or not math.isfinite(value[k]) or not lo <= value[k] <= hi
           for k, (lo, hi) in limits.items()):
      raise ValueError('Invalid phone fix')
    previous = self.value
    if previous is not None and previous[0:2] == (snap.session_id, snap.route_revision):
      if value['fixElapsedMs'] < previous[3]['fixElapsedMs']:
        raise ValueError('Phone monotonic fix time reversed')
      if value['fixElapsedMs'] > previous[3]['fixElapsedMs'] and value['observedAtMs'] <= previous[2]:
        raise ValueError('Phone wall fix time reversed')
    if previous is not None and previous[0:2] == (snap.session_id, snap.route_revision) and value['fixElapsedMs'] == previous[3]['fixElapsedMs']:
      fields = ('latitude', 'longitude', 'accuracyM', 'bearingDeg', 'speedKph')
      if any(value[k] != previous[3][k] for k in fields):
        raise ValueError('Phone fix changed without a new observation')
      # Clock recalibration cannot turn a repeated GNSS sample into a new fix.
      value['observedAtMs'] = min(value['observedAtMs'], previous[2])
    # The client only sends this message after a bounded clock handshake.
    # Anchor the original fix against the receiver's wall/monotonic pair;
    # do not subtract the minimum network latency from the fix's real age.
    stamp = int(mono*1_000_000_000) - (wall_ms-value['observedAtMs'])*1_000_000 - CLOCK_RESERVE_NS
    if previous is not None and previous[0:2] == (snap.session_id, snap.route_revision) and value['fixElapsedMs'] == previous[3]['fixElapsedMs']:
      stamp = min(stamp, previous[4])
    if stamp <= 0:
      raise ValueError('Invalid phone monotonic fix time')
    self.value = (snap.session_id, snap.route_revision, value['observedAtMs'], dict(value), stamp)
    return True

  def current(self, snapshot, now_ns, *, vehicle_fix_available):
    if (vehicle_fix_available is not True or snapshot is None or self.value is None or
        self.value[:2] != (snapshot.session_id, snapshot.route_revision)):
      return None, None
    v = self.value[3]
    fix = replace(snapshot, location_present=True, coordinate_system='gcj02', location_source='phone',
                  latitude=v['latitude'], longitude=v['longitude'], accuracy_m=v['accuracyM'],
                  bearing_deg=v['bearingDeg'], speed_kph=v['speedKph'], location_observed_at_ms=v['observedAtMs'])
    stamp = self.value[4]
    if not 0 < now_ns-stamp <= 2_000_000_000:
      return None, None
    return fix, stamp
