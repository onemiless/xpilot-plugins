"""Normalize NavInfo driving responses without networking or inventing maneuvers.

Reference: https://lbs.navinfo.com/docs/webapi/drivingrouting.html
Coordinates returned by this API are explicitly GCJ-02 when requested as g02.
"""
from dataclasses import dataclass
import math

from .route import MAX_ROUTE_POINTS

MAX_STEPS = 2000
MAX_COORDINATE_TEXT = 2 * 1024 * 1024


@dataclass(frozen=True)
class RouteStep:
  distance_m: float
  action: str
  instruction: str
  points: tuple
  auxiliary_action: int = 0


@dataclass(frozen=True)
class DrivingRoute:
  coordinate_system: str
  points: tuple
  steps: tuple


def parse_driving_route(response):
  """Parse the first route requested with outGb=g02; no route identity is implied."""
  if not isinstance(response, dict) or type(response.get('status')) is not int or response['status'] != 200:
    raise ValueError('Route service failed')
  data = response.get('data')
  routes = data.get('routes') if isinstance(data, dict) else None
  if not isinstance(routes, list) or not routes or not isinstance(routes[0], dict):
    raise ValueError('Missing route')
  steps = routes[0].get('steps')
  if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
    raise ValueError('Invalid steps')
  all_points, result, size = [], [], 0
  for step in steps:
    if not isinstance(step, dict):
      raise ValueError('Invalid step')
    coords, distance = step.get('lonlats'), step.get('dis')
    action, instruction = step.get('ttype', ''), step.get('rinfo', '')
    if (not isinstance(coords, str) or type(distance) not in (int, float) or
        not math.isfinite(distance) or not 0 <= distance <= 10_000_000 or
        not isinstance(action, str) or not isinstance(instruction, str) or
        len(action) > 256 or len(instruction) > 1024):
      raise ValueError('Invalid step fields')
    size += len(coords)
    if size > MAX_COORDINATE_TEXT:
      raise ValueError('Route too large')
    points = []
    for pair in coords.split(';'):
      fields = pair.split(',')
      if len(fields) != 2:
        raise ValueError('Invalid coordinate')
      try:
        lon, lat = map(float, fields)
      except (ValueError, OverflowError) as error:
        raise ValueError('Invalid coordinate') from error
      if not math.isfinite(lat) or not math.isfinite(lon) or abs(lat) > 90 or abs(lon) > 180:
        raise ValueError('Invalid coordinate')
      point = (lat, lon)
      points.append(point)
      if not all_points or point != all_points[-1]:
        all_points.append(point)
      if len(all_points) > MAX_ROUTE_POINTS:
        raise ValueError('Too many route points')
    if not points:
      raise ValueError('Empty step')
    result.append(RouteStep(float(distance), action, instruction, tuple(points)))
  if len(set(all_points)) < 2:
    raise ValueError('Route has no distinct points')
  return DrivingRoute('gcj02', tuple(all_points), tuple(result))
