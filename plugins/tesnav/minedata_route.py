"""MineData V1 driving request and response adapter; no network or publishing.

Default MineData products output GCJ-02 (official development FAQ):
https://minedata.cn/nce-static/support/MarkdowmText/helpAndSupport/Common-Questions/development.md
This adapter is for the default service, not a custom WGS84 tenant. Consumers
must convert the geometry before passing it to a WGS84 model-map contract.
URLs contain credentials and must not be logged.
"""
from dataclasses import replace
import json
from urllib.parse import urlencode

from .navinfo_client import MAX_RESPONSE_BYTES, _point
from .navinfo_route import MAX_STEPS, parse_driving_route
from .protocol import _reject_duplicate_keys

ENDPOINT = 'https://service.minedata.cn/service/lbs/route/v1/driving'


def build_request(key, origin, destination):
  if not isinstance(key, str) or not key.strip() or len(key) > 256:
    raise ValueError('Missing route API credential')
  return ENDPOINT + '?' + urlencode({'key': key, 'origin': _point(origin), 'destination': _point(destination)})


def parse_response(body):
  if not isinstance(body, bytes) or not 0 < len(body) <= MAX_RESPONSE_BYTES:
    raise ValueError('Invalid route response size')
  try:
    response = json.loads(body, object_pairs_hook=_reject_duplicate_keys)
  except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
    raise ValueError('Invalid route response') from error
  if not isinstance(response, dict) or type(response.get('status')) is not int or response['status'] != 0:
    raise ValueError('Route service failed')
  result = response.get('result')
  routes = result.get('routes') if isinstance(result, dict) else None
  if not isinstance(routes, list) or not routes or not isinstance(routes[0], dict):
    raise ValueError('Missing route')
  steps = routes[0].get('steps')
  if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
    raise ValueError('Invalid steps')
  adapted, auxiliary = [], []
  for step in steps:
    if not isinstance(step, dict):
      raise ValueError('Invalid step')
    # The live API returns a localized label in action; action_type is its
    # language-independent enum. Preserve unknown numeric values for the
    # maneuver encoder to reject, never reinterpret them as straight ahead.
    action = step.get('action_type', step.get('action', ''))
    aux = step.get('assistant_action_type', 0)
    if type(aux) is not int or not 0 <= aux <= 255:
      raise ValueError('Invalid auxiliary action')
    if 'action_type' in step and (type(action) is not int or not 0 <= action <= 255):
      raise ValueError('Invalid action type')
    if type(action) is int:
      action = str(action)
    auxiliary.append(aux)
    adapted.append({'lonlats': step.get('polyline'), 'dis': step.get('distance'),
                    'ttype': action, 'rinfo': step.get('instruction', '')})
  route = parse_driving_route({'status': 200, 'data': {'routes': [{'steps': adapted}]}})
  return replace(route, steps=tuple(replace(step, auxiliary_action=aux)
                                    for step, aux in zip(route.steps, auxiliary, strict=True)))
