"""Cached online MineData road geometry, rendered independently of inference.

Reuses the supplied frozen road style and CPU raster primitives. fetch is the
existing host transport supplied by the service. No private socket or server.
"""
from collections import OrderedDict
import json
import math
from pathlib import Path
import struct
from urllib.parse import urlencode
import numpy as np
from .map_coordinates import to_wgs84
from .map_raster import ROUTE_INTENSITY, ROUTE_WIDTH, mercator, project, draw_segments, draw_vehicle
from .minedata_vector import decode, matches, width

ZOOM = 15


def unwrap(data):
  if not isinstance(data, bytes) or not 0 < len(data) <= 2*1024*1024:
    raise ValueError('Invalid tile size')
  if data[:4] == b'MEMM':
    if len(data) < 16:
      raise ValueError('Truncated tile metadata')
    offset = 16 + struct.unpack('<I', data[4:8])[0]
    if offset >= len(data):
      raise ValueError('Invalid tile metadata')
    data = data[offset:]
  if len(data) < 12 or data[:9].lower() != b'mineearth':
    raise ValueError('Unsupported tile framing')
  count, padding = data[9:11]
  payload = bytearray(data[11:])
  size = len(payload) - count*padding
  if not count or size < count:
    raise ValueError('Invalid tile padding')
  stride = size // count
  for i in range(count):
    start = stride*(i+1)
    del payload[start:start+padding]
  if len(payload) != size:
    raise ValueError('Invalid tile frame length')
  return bytes(payload)


class MineDataMap:
  def __init__(self, fetch):
    self.fetch, self.cache = fetch, OrderedDict()
    self.key = None
    self.style = json.loads(Path(__file__).with_name('minedata_style.json').read_text())

  def tile(self, x, y, key):
    if key != self.key:
      self.cache.clear()
      self.key = key
    ident = (x, y)
    if ident in self.cache:
      self.cache.move_to_end(ident)
      return self.cache[ident]
    path = f'/mvt-layer/merge/{ZOOM}/R{y//(1<<(ZOOM-5))}/C{x//(1<<(ZOOM-5))}/{ZOOM}_{x}_{y}.pbf'
    layers = decode(unwrap(self.fetch('https://ol-data.minedata.cn'+path+'?'+urlencode({'key': key}))))
    starts, ends, radii = [], [], []
    converted = {}
    for layer in self.style:
      if not layer.get('minzoom', 0) <= ZOOM < layer.get('maxzoom', 24):
        continue
      paint = layer['paint']
      radius = (width(paint.get('line-width', 1), ZOOM) + 2*width(paint.get('line-border-width', 0), ZOOM))/2
      for points, props in layers.get(layer['source-layer'], []):
        if not matches(layer.get('filter'), props):
          continue
        if id(points) not in converted:
          xy = (points + (x, y)) / (1 << ZOOM)
          gcj = np.column_stack((xy[:, 0]*360-180, np.degrees(np.arctan(np.sinh(np.pi*(1-2*xy[:, 1]))))))
          converted[id(points)] = mercator(np.array([to_wgs84(*p, 'gcj02') for p in gcj]))
        p = converted[id(points)]
        starts.extend(p[:-1])
        ends.extend(p[1:])
        radii.extend([radius]*(len(p)-1))
        if len(starts) > 50000:
          raise ValueError('Tile geometry exceeds budget')
    result = (np.asarray(starts).reshape(-1, 2), np.asarray(ends).reshape(-1, 2), np.asarray(radii))
    self.cache[ident] = result
    while len(self.cache) > 96:
      self.cache.popitem(last=False)
    return result

  def tiles_for(self, gcj_lon, gcj_lat):
    origin = mercator(np.array([[gcj_lon, gcj_lat]]))[0]
    radius = 270 / (40075016.68557849 * math.cos(math.radians(gcj_lat)))
    low, high = (np.floor((origin-radius)*(1<<ZOOM)).astype(int),
                 np.floor((origin+radius)*(1<<ZOOM)).astype(int))
    return [(x, y) for x in range(low[0], high[0]+1) for y in range(low[1], high[1]+1)]

  def prefetch(self, points, key, budget=120):
    """Fetch every tile the route can show, nearest first, so later renders are cache hits."""
    seen, count = set(), 0
    for lat, lon in points:
      for x, y in self.tiles_for(lon, lat):
        if (x, y) in seen:
          continue
        seen.add((x, y))
        if count >= budget:
          return count
        self.tile(x, y, key)
        count += 1
    return count

  def render(self, gcj_lon, gcj_lat, pose, route, key):
    # Cover every possible bearing and forward offset, including tile edges.
    origin = mercator(np.array([[gcj_lon, gcj_lat]]))[0]
    radius = 270 / (40075016.68557849 * math.cos(math.radians(gcj_lat)))
    low, high = np.floor((origin-radius)*(1<<ZOOM)).astype(int), np.floor((origin+radius)*(1<<ZOOM)).astype(int)
    if np.any(high-low > 3):
      raise ValueError('Map latitude outside supported tile budget')
    tiles = [self.tile(x, y, key) for x in range(low[0], high[0]+1) for y in range(low[1], high[1]+1)]
    starts, ends, radii = (np.concatenate(parts) for parts in zip(*tiles, strict=True))
    image = np.zeros((256, 256), dtype=np.uint8)
    draw_segments(image, project(starts, *pose), project(ends, *pose), radii, 255)
    if np.count_nonzero(image) < 100:
      raise ValueError('No road coverage at pose')
    screen = project(route, *pose)
    draw_segments(image, screen[:-1], screen[1:], ROUTE_WIDTH, ROUTE_INTENSITY, overlay=True)
    draw_vehicle(image)
    return image
