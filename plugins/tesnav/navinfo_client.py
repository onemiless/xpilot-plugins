"""Request encoding and response decoding for NavInfo's driving REST API.

Networking is deliberately supplied by the host; URLs contain a secret and must
never be logged. This module does not change routes, start threads or publish.
"""
import json
import math
from urllib.parse import urlencode

from .navinfo_route import parse_driving_route
from .protocol import _reject_duplicate_keys

ENDPOINT = 'https://lbs.navinfo.com/open-api/direction/v1/driving'
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


def _point(value):
  if not isinstance(value, (list, tuple)) or len(value) != 2:
    raise ValueError('Invalid location')
  lat, lon = value
  if (type(lat) not in (int, float) or type(lon) not in (int, float) or
      not math.isfinite(lat) or not math.isfinite(lon) or abs(lat) > 90 or abs(lon) > 180):
    raise ValueError('Invalid location')
  return f'{lon:.7f},{lat:.7f}'


def build_request(key, origin, destination, coordinate_system):
  if not isinstance(key, str) or not key.strip() or len(key) > 256:
    raise ValueError('Missing route API credential')
  if coordinate_system not in ('wgs84', 'gcj02'):
    raise ValueError('Unknown input coordinate system')
  query = urlencode({'ak': key, 'orig': _point(origin), 'dest': _point(destination),
                     'inGb': 'g84' if coordinate_system == 'wgs84' else 'g02',
                     'outGb': 'g02', 'num': 1})
  return f'{ENDPOINT}?{query}'


def parse_response(body):
  if not isinstance(body, bytes) or not 0 < len(body) <= MAX_RESPONSE_BYTES:
    raise ValueError('Invalid route response size')
  try:
    data = json.loads(body, object_pairs_hook=_reject_duplicate_keys)
  except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
    raise ValueError('Invalid route response') from error
  return parse_driving_route(data)
