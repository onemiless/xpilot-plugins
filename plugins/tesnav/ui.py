"""Navigation tile: the maneuver card (arrow, distance, remaining) from live navigation messages."""
import pyray as rl

from openpilot.system.ui.lib.application import FontWeight
from openpilot.tesla.ui.tile import Tile, text, text_w
from openpilot.tesla.ui.tiles import TileSpec

from .state import DIRECTION_TEXT

ARROW_PATH = {
  'straight': [(0, 0.62), (0, -0.55)],
  'left': [(0, 0.62), (0, -0.15), (-0.55, -0.15)],
  'slight left': [(0, 0.62), (0, -0.1), (-0.45, -0.5)],
  'sharp left': [(0, 0.62), (0, -0.3), (-0.55, -0.3)],
  'right': [(0, 0.62), (0, -0.15), (0.55, -0.15)],
  'slight right': [(0, 0.62), (0, -0.1), (0.45, -0.5)],
  'sharp right': [(0, 0.62), (0, -0.3), (0.55, -0.3)],
  'uturn': [(0, 0.62), (0, -0.05), (-0.45, -0.05), (-0.45, 0.5)],
}
DIM = (225, 230, 235, 200)


def _distance(m):
  return f'{round(m / 10) * 10} m' if m < 1000 else f'{m / 1000:.1f} km'


class TesNavTile(Tile):
  SPEC = TileSpec('tesnav', '手机导航', sizes=('small',), services=('navInstruction',),
                  show='always', hz=10, order=61)

  def state(self, sm):
    if not sm.valid['navInstruction'] or not sm.alive['navInstruction']:
      return None
    nav = sm['navInstruction']
    lanes = ''.join('●' if lane.active else '○' for lane in nav.lanes) if nav.lanes else ''
    return (round(nav.maneuverDistance), round(nav.distanceRemaining), round(nav.timeRemaining),
            nav.maneuverModifier, lanes)

  def _triangle(self, a, b, c):
    rl.draw_triangle(rl.Vector2(*a), rl.Vector2(*b), rl.Vector2(*c), rl.WHITE)
    rl.draw_triangle(rl.Vector2(*c), rl.Vector2(*b), rl.Vector2(*a), rl.WHITE)

  def _arrow(self, cx, cy, size, modifier):
    path = ARROW_PATH.get(modifier, ARROW_PATH['straight'])
    pts = [(cx + x * size, cy + y * size) for x, y in path]
    width = max(9.0, size * 0.22)
    for a, b in zip(pts, pts[1:]):
      rl.draw_line_ex(rl.Vector2(*a), rl.Vector2(*b), width, rl.WHITE)
    for p in pts[1:-1]:
      rl.draw_circle_v(rl.Vector2(*p), width / 2, rl.WHITE)
    x1, y1 = pts[-2]
    x2, y2 = pts[-1]
    dx, dy = x2 - x1, y2 - y1
    length = (dx * dx + dy * dy) ** 0.5 or 1.0
    ux, uy = dx / length, dy / length
    head = width * 1.2
    tip = (x2 + ux * head, y2 + uy * head)
    self._triangle(tip, (x2 - uy * width * 0.95, y2 + ux * width * 0.95),
                   (x2 + uy * width * 0.95, y2 - ux * width * 0.95))

  def draw(self, rect, size, state):
    rl.draw_rectangle_rec(rect, rl.Color(*self.COLOR, 255))
    if not state:
      text(FontWeight.SEMI_BOLD, '等待手机导航', rect.x + 14, rect.y + 14, 20)
      return
    maneuver, remain, eta_s, modifier, lanes = state
    side = min(rect.width, rect.height)
    label = DIRECTION_TEXT.get(modifier, '转向' if modifier else '')
    if label:
      text(FontWeight.SEMI_BOLD, label, rect.x + 14, rect.y + 8, max(18, int(side * 0.1)))
    self._arrow(rect.x + rect.width / 2, rect.y + rect.height * 0.45, side * 0.29, modifier)
    dist = _distance(maneuver)
    font = max(24, int(side * 0.19))
    while font > 16 and text_w(FontWeight.SEMI_BOLD, dist, font) > rect.width - 8:
      font -= 1
    text(FontWeight.SEMI_BOLD, dist, rect.x + (rect.width - text_w(FontWeight.SEMI_BOLD, dist, font)) / 2,
         rect.y + rect.height * 0.64, font)
    parts = []
    if remain > 0:
      parts.append('余' + _distance(remain))
    if eta_s > 0:
      parts.append(f'{max(1, round(eta_s / 60))}分钟')
    if lanes:
      parts.append(lanes)
    if parts:
      line = '  '.join(parts)
      font = max(13, int(side * 0.07))
      while font > 10 and text_w(FontWeight.SEMI_BOLD, line, font) > rect.width - 8:
        font -= 1
      if lanes and text_w(FontWeight.SEMI_BOLD, line, font) > rect.width - 8:
        line = '  '.join(parts[:-1])
        text(FontWeight.SEMI_BOLD, lanes, rect.x + (rect.width - text_w(FontWeight.SEMI_BOLD, lanes, font)) / 2,
             rect.y + rect.height * 0.92, font, rl.Color(*DIM))
      text(FontWeight.SEMI_BOLD, line, rect.x + (rect.width - text_w(FontWeight.SEMI_BOLD, line, font)) / 2,
           rect.y + rect.height * 0.86, font, rl.Color(*DIM))
