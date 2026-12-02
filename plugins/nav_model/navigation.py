"""Nonblocking consumer of the existing broker's atomic navigation.model.v1 packet."""
import time
import numpy as np
from openpilot.tesla.plugins import PluginMsgs, active

from .packet import KIND, ModelInputAdapter, decode_packet

MAP_TTL_NS = 500_000_000  # same 0.5 s map hold as official modeld


class NavigationReader:
  def __init__(self, params):
    self.adapter = ModelInputAdapter({'nav_map': ((1, 1, 256, 256), np.float32),
                                      'navigation': ((1, 47), np.float32)}, generation='nav-model-0.2')
    self.params, self.messages = params, PluginMsgs()
    self.owner_until, self.owner_name = 0, None
    self.cache = None  # last (map_frame, nav_frame, identity, first_seen_ns, payload)
    self.identity = None

  def read(self):
    now = time.monotonic_ns()
    if now >= self.owner_until:
      owner_cls = next((p for p in active(self.params) if 'source:navigation' in p.CLAIMS), None)
      self.owner_name = owner_cls.NAME if owner_cls is not None else None
      self.owner_until = now + 200_000_000
    map_frame = nav_frame = identity = None
    try:
      payload = self.messages.fresh(KIND).get(self.owner_name) if self.owner_name else None
      stamp = time.monotonic_ns()
      if payload is not None and (self.cache is None or payload != self.cache[4]):
        self.cache = None
        map_frame, nav_frame = decode_packet(payload, provider=self.owner_name)
        identity = map_frame.identity
        self.cache = (map_frame, nav_frame, identity, stamp, payload)
      if self.cache is not None:
        if stamp - self.cache[3] <= MAP_TTL_NS:
          map_frame, nav_frame, identity, _, _ = self.cache
        else:
          map_frame = nav_frame = identity = None
    except (ValueError, TypeError, KeyError, OverflowError):
      pass
    result = self.adapter.prepare(map_frame, nav_frame, expected_identity=identity,
                                  authorized=self.owner_name is not None, now_ns=time.monotonic_ns())
    self.identity = identity if result.valid else None
    values = result.inputs if result.valid else {}
    values['nav_reset'] = result.reset_required
    return values
