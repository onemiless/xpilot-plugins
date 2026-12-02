"""Self-contained navigation.model.v1 wire decoder and model input ABI adapter."""
import base64
import binascii
from dataclasses import dataclass
import hashlib
import zlib

import numpy as np

KIND = 'navigation.model.v1'
MAX_PAYLOAD = 64 * 1024


@dataclass(frozen=True)
class NavigationIdentity:
  provider: str
  session: str
  revision: int

  def __post_init__(self):
    if (any(not isinstance(s, str) or not 1 <= len(s) <= 128 for s in (self.provider, self.session))
        or type(self.revision) is not int or not 0 <= self.revision < 2**63):
      raise ValueError('Invalid navigation identity')


@dataclass(frozen=True)
class MapFrame:
  identity: NavigationIdentity
  source_ns: int
  pixels: np.ndarray
  valid: bool = True
  coordinate_system: str = 'wgs84'
  generated_ns: int | None = None
  expires_ns: int | None = None


@dataclass(frozen=True)
class NavigationFrame:
  identity: NavigationIdentity
  source_ns: int
  vector: np.ndarray
  valid: bool = True
  generated_ns: int | None = None
  expires_ns: int | None = None


@dataclass(frozen=True)
class PreparedInputs:
  valid: bool
  inputs: dict
  generation: str
  reset_required: bool
  reason: str


def decode_packet(payload, *, provider: str = 'tesnav'):
  if (not isinstance(payload, dict) or type(payload.get('version')) is not int or payload.get('version') not in (1, 2) or
      payload.get('coordinate_system') != 'wgs84' or
      type(payload.get('source_ns')) is not int or payload['source_ns'] <= 0):
    raise ValueError('Invalid navigation packet')
  generated = payload.get('generated_ns') if payload['version'] == 2 else None
  expiry = payload.get('expires_ns') if payload['version'] == 2 else None
  if payload['version'] == 2 and (type(generated) is not int or type(expiry) is not int or
                                  not payload['source_ns'] <= generated < expiry):
    raise ValueError('Invalid generation time')
  identity = NavigationIdentity(provider, payload.get('session'), payload.get('revision'))
  packed = payload.get('map')
  vector = payload.get('navigation')
  if not isinstance(packed, str) or len(packed) > MAX_PAYLOAD or not isinstance(vector, list) or len(vector) != 47:
    raise ValueError('Invalid packet size')
  try:
    inflater = zlib.decompressobj()
    raw = inflater.decompress(base64.b64decode(packed, validate=True), 65537)
    if len(raw) != 65536 or not inflater.eof or inflater.unused_data or inflater.unconsumed_tail:
      raise ValueError('Invalid map buffer')
    pixels = np.frombuffer(raw, dtype=np.uint8).reshape(256, 256).copy()
    values = np.asarray(vector, dtype=np.float32)
  except (zlib.error, binascii.Error, OverflowError) as error:
    raise ValueError('Invalid compressed map') from error
  return (MapFrame(identity, payload['source_ns'], pixels, generated_ns=generated, expires_ns=expiry),
          NavigationFrame(identity, payload['source_ns'], values, generated_ns=generated, expires_ns=expiry))


class ModelInputAdapter:
  def __init__(self, input_specs, *, generation):
    if not isinstance(generation, str) or not generation:
      raise ValueError('Model generation is required')
    try:
      map_shape, map_dtype = input_specs['nav_map']
      nav_shape, nav_dtype = input_specs['navigation']
      pair = np.dtype(map_dtype), tuple(nav_shape)
      if (tuple(map_shape) != (1, 1, 256, 256) or np.dtype(nav_dtype) != np.dtype('float32')
          or pair not in ((np.dtype('uint8'), (47,)), (np.dtype('float32'), (1, 47)))):
        raise ValueError('Unsupported navigation model ABI')
    except (KeyError, TypeError) as error:
      raise ValueError('Missing or invalid navigation model ABI') from error
    self.generation = generation
    self.specs = {'nav_map': (tuple(map_shape), np.dtype(map_dtype)),
                  'navigation': (tuple(nav_shape), np.dtype(nav_dtype))}
    self.identity, self.last, self.previous = None, {}, None

  def _result(self, arrays, valid, reason):
    state = self.identity, valid
    reset = state != self.previous
    self.previous = state
    return PreparedInputs(valid, arrays, self.generation, reset, reason)

  def prepare(self, map_frame, navigation_frame, *, expected_identity, now_ns, authorized):
    arrays = {name: np.zeros(shape, dtype=dtype) for name, (shape, dtype) in self.specs.items()}
    if expected_identity != self.identity:
      self.identity, self.last = expected_identity, {}
    if authorized is not True or not isinstance(expected_identity, NavigationIdentity):
      return self._result(arrays, False, 'not_authorized')
    if type(now_ns) is not int or now_ns <= 0:
      return self._result(arrays, False, 'invalid_clock')
    if not isinstance(map_frame, MapFrame) or not isinstance(navigation_frame, NavigationFrame):
      return self._result(arrays, False, 'missing_input')
    frames = (('nav_map', map_frame, 2_500_000_000), ('navigation', navigation_frame, 2_000_000_000))
    for _, frame, ttl in frames:
      if frame.valid is not True or frame.identity != expected_identity:
        return self._result(arrays, False, 'invalid_identity_or_frame')
      if type(frame.source_ns) is not int or frame.source_ns <= 0 or not 0 <= now_ns - frame.source_ns <= ttl:
        return self._result(arrays, False, 'expired_input')
      if frame.expires_ns is not None and (type(frame.expires_ns) is not int or not frame.source_ns < frame.expires_ns or now_ns > frame.expires_ns):
        return self._result(arrays, False, 'expired_input')
    if map_frame.coordinate_system != 'wgs84':
      return self._result(arrays, False, 'coordinate_system')
    if (not isinstance(map_frame.pixels, np.ndarray) or map_frame.pixels.shape != (256, 256)
        or map_frame.pixels.dtype != np.uint8 or not isinstance(navigation_frame.vector, np.ndarray)
        or navigation_frame.vector.shape != (47,) or navigation_frame.vector.dtype != np.float32):
      return self._result(arrays, False, 'invalid_shape_or_dtype')
    pixels, vector = map_frame.pixels.copy(), navigation_frame.vector.copy()
    if (not np.isfinite(vector).all() or not np.isin(vector[:46], (0., 1.)).all()
        or vector[:46].sum() > 1 or not 0 <= vector[46] <= 100000
        or (vector[:46].sum() == 0 and vector[46] != 0)):
      return self._result(arrays, False, 'invalid_vector')
    accepted = {}
    for (name, frame, _), data in zip(frames, (pixels, vector), strict=True):
      digest = hashlib.sha256(data.tobytes()).digest()
      previous = self.last.get(name)
      generated = frame.generated_ns
      if generated is not None and (type(generated) is not int or not frame.source_ns <= generated <= now_ns):
        return self._result(arrays, False, 'invalid_generation_time')
      if previous:
        old_source, old_digest, old_generated, high_source, old_expiry = previous
        if generated is None or old_generated is None:
          reordered = frame.source_ns < old_source or (frame.source_ns == old_source and digest != old_digest)
        else:
          reordered = (frame.source_ns + 999_999 < high_source or generated < old_generated or
                       (generated == old_generated and (digest != old_digest or frame.source_ns != old_source or frame.expires_ns != old_expiry)))
        if reordered:
          return self._result(arrays, False, 'reordered_or_mutated_input')
      accepted[name] = frame.source_ns, digest, generated, max(frame.source_ns, previous[3] if previous else frame.source_ns), frame.expires_ns
    arrays['nav_map'][:] = pixels
    arrays['navigation'][:] = vector
    self.last.update(accepted)
    return self._result(arrays, True, '')
