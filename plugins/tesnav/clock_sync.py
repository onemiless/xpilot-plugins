"""Bounded clock probe over the existing navigation ingress; never admit navigation."""
import json
import re


def _unique(pairs):
  result = {}
  for key, value in pairs:
    if key in result:
      raise ValueError('Duplicate clock probe field')
    result[key] = value
  return result


def clock_probe(body, peer, store, *, wall_ms, mono, parked):
  if not isinstance(body, bytes) or not 0 < len(body) <= 1024:
    return None
  try:
    value = json.loads(body, object_pairs_hook=_unique)
  except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
    return None
  if not isinstance(value, dict) or value.get('messageType') != 'navassist_clock_probe':
    return None
  if (set(value) != {'messageType', 'schemaVersion', 'sessionId', 'sequence', 'nonce'} or
      type(value['schemaVersion']) is not int or value['schemaVersion'] != 3 or
      not isinstance(value['sessionId'], str) or re.fullmatch(r'[A-Za-z0-9._:-]{1,64}', value['sessionId']) is None or
      type(value['sequence']) is not int or not 1 <= value['sequence'] < 2**63 or
      not isinstance(value['nonce'], str) or re.fullmatch(r'[0-9a-f]{32}', value['nonce']) is None or
      type(wall_ms) is not int or wall_ms <= 0):
    raise ValueError('Invalid clock probe')
  if store.owner and peer != store.owner and (not parked or mono <= store.expires):
    raise ValueError('Clock probe from a non-owner')
  if not store.owner and not parked:
    raise ValueError('Park to establish the navigation source')
  return {'messageType': 'navassist_udp_ack', 'schemaVersion': 3,
          'sessionId': value['sessionId'], 'sequence': value['sequence'],
          'vehicleTelemetry': {'clockNonce': value['nonce'], 'clockServerTimeMs': wall_ms}}
