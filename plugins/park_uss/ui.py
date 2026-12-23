"""Compact onroad HUD. Labels always name physical CAN slots, even after reversal."""
import pyray as rl

from openpilot.system.ui.lib.application import FontWeight
from openpilot.tesla.ui.tile import text
from openpilot.tesla import plugins
from openpilot.tesla.ui.plugin_ui import HudOverlay

from .messages import read


def color(cm):
  if cm is None:
    return rl.Color(139, 150, 162, 255)
  if cm <= 80:
    return rl.Color(255, 87, 81, 255)
  if cm <= 150:
    return rl.Color(255, 191, 62, 255)
  return rl.Color(92, 226, 147, 255)


class ParkHud(HudOverlay):
  def __init__(self):
    super().__init__()
    self.msgs = plugins.PluginMsgs()
    self.data = {}

  def default_rect(self, view):
    return rl.Rectangle(view.x + view.width - 260, view.y + 8, 252, 44)

  def update(self):
    self.data = read(self.msgs)

  def state(self):
    data = self.data
    slots = [(f"前{5-i if data.get('reversed') else i}", cm) for i, cm in enumerate(data.get("front", [None] * 6))]
    slots.append(("后", min(data["rear"]) if "rear" in data else None))
    return slots, data.get("guard", False)

  def _render(self, rect):
    x, y = int(rect.x), int(rect.y)
    slots, enabled = self.state()
    rl.draw_rectangle(x, y, 252, 44, rl.Color(11, 18, 26, 211))
    for i, (label, cm) in enumerate(slots):
      left = x + 4 + i * 32
      tint = color(cm)
      rl.draw_rectangle(left, y + 2, 28, 3, tint)
      text(FontWeight.MEDIUM, label, left + 2, y + 7, 12, rl.WHITE)
      text(FontWeight.MEDIUM, "--" if cm in (None, 500) else str(cm), left, y + 23, 14, tint)
    if enabled:
      text(FontWeight.MEDIUM, "纵", x + 232, y + 15, 16, rl.SKYBLUE)
