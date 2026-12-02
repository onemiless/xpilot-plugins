"""Bounded advisory publication of parsed official-model blinker predictions."""
import math

KIND = 'nav_model.blinker.v1'
TTL_MS = 300
MIN_INTERVAL_NS = 100_000_000
MAX_FRAME_AGE_NS = 500_000_000


class BlinkerPublisher:
  def __init__(self, send):
    self.send = send
    self.last_send_ns = 0
    self.last_frame = None
    self.valid = False

  def update(self, outputs, *, frame_id, source_ns, now_ns, navigation_present, output_valid, navigation_identity=None):
    values = None
    try:
      meta = outputs['meta']
      if (type(frame_id) is int and frame_id >= 0 and type(source_ns) is int and source_ns > 0 and
          type(now_ns) is int and 0 <= now_ns - source_ns <= MAX_FRAME_AGE_NS and
          navigation_present is True and output_valid is True and tuple(meta.shape) == (1, 55)):
        left = [float(x) for x in meta[0, 33:55:4]]
        right = [float(x) for x in meta[0, 34:55:4]]
        if all(math.isfinite(x) and 0 <= x <= 1 for x in left + right):
          values = left, right
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
      pass
    if values is None:
      if self.valid:
        self.send({'version': 1, 'valid': False}, TTL_MS)
        self.valid = False
      return
    if frame_id == self.last_frame or (self.last_send_ns and now_ns - self.last_send_ns < MIN_INTERVAL_NS):
      return
    payload = {'version': 1, 'valid': True, 'frame_id': frame_id, 'source_ns': source_ns,
               'left': values[0], 'right': values[1]}
    if (isinstance(getattr(navigation_identity, 'provider', None), str) and navigation_identity.provider and
        isinstance(getattr(navigation_identity, 'session', None), str) and navigation_identity.session and
        type(getattr(navigation_identity, 'revision', None)) is int and navigation_identity.revision >= 0):
      payload.update(session=navigation_identity.session, revision=navigation_identity.revision)
    self.send(payload, TTL_MS)
    self.valid, self.last_frame, self.last_send_ns = True, frame_id, now_ns
