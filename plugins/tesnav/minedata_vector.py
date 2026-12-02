"""MineData MVT decoding and frozen style evaluation, without network I/O."""
import struct
import numpy as np
from .map_vector import fields, integers, decode_lines

def value(data):
  for n, w, v in fields(data):
    if n == 1 and w == 2:
      return v.decode()
    if n in (4, 5, 7) and w == 0:
      return v
    if n == 6 and w == 0:
      return (v >> 1) ^ -(v & 1)
    if (n, w) in ((2, 5), (3, 1)):
      return struct.unpack('<f' if n == 2 else '<d', v)[0]
  raise ValueError('Unsupported tile property')

def decode(data):
  layers = {}
  for n, w, body in fields(data):
    if (n, w) != (3, 2):
      continue
    fs = list(fields(body))
    name = next((v.decode() for n, w, v in fs if (n, w) == (1, 2)), '')
    extent = next((v for n, w, v in fs if (n, w) == (5, 0)), 4096)
    if not name or not 0 < extent <= 65536:
      raise ValueError('Invalid MVT layer')
    keys = [v.decode() for n, w, v in fs if (n, w) == (3, 2)]
    values = [value(v) for n, w, v in fs if (n, w) == (4, 2)]
    features = []
    for n, w, f in fs:
      if (n, w) != (2, 2):
        continue
      feature = {n: v for n, w, v in fields(f)}
      if feature.get(3) != 2:
        continue
      tags = integers(feature.get(2, b''))
      if len(tags) % 2:
        raise ValueError('Unpaired MVT tags')
      props = {keys[tags[i]]: values[tags[i+1]] for i in range(0, len(tags), 2)}
      features.extend((points / extent, props) for points in decode_lines(integers(feature[4])))
    layers[name] = features
  return layers

def matches(expr, props):
  if expr is None:
    return True
  if expr[0] == 'all':
    return all(matches(x, props) for x in expr[1:])
  lhs, rhs = str(props.get(expr[1], '')), str(expr[2])
  if expr[0] == '==':
    return lhs == rhs
  if expr[0] == '>=':
    return lhs >= rhs
  if expr[0] == '>':
    return lhs > rhs
  raise ValueError('Unsupported filter')

def width(v, zoom):
  if isinstance(v, (int, float)):
    return v
  stops = v['stops']
  if v.get('type') == 'interval':
    return next((y for x, y in reversed(stops) if zoom >= x), stops[0][1])
  raise ValueError('Unsupported width interpolation')

