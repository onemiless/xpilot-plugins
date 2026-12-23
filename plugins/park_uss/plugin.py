"""Host hooks. Settings are sampled once per drive."""
import time

from opendbc.car.tesla.values import CANBUS
from openpilot.tesla import plugins
from openpilot.tesla.plugin import Plugin, PluginAlert

from . import logic, messages
from .decoder import FRONT, REAR, STALE_NS, Stream, fresh_times


def healthy(sm, *names):
  return all(sm.seen[k] and sm.alive[k] and sm.valid[k] for k in names)


class _Alerts:
  def __init__(self, *, cs_sm=None):
    self.msgs = plugins.PluginMsgs()
    if cs_sm is None:
      from openpilot.cereal import messaging
      cs_sm = messaging.SubMaster(["carState"])
    self._cs = cs_sm
    self.gate = logic.AlertGate()

  def update(self, sm):
    self._cs.update(0)
    data = messages.read(self.msgs)
    cs = self._cs["carState"] if healthy(self._cs, "carState") else None
    event = self.gate.update(cs, data, time.monotonic_ns())
    return [PluginAlert(*event)] if event else []


class _Lateral:
  def __init__(self):
    self.msgs = plugins.PluginMsgs()

  def update(self, sm, v_ego, curvature):
    data = messages.read(self.msgs)
    if data.get("flags") and healthy(sm, "carState", "modelV2"):
      return logic.nudge(sm["carState"], v_ego, curvature, sm["modelV2"].meta.laneChangeState,
                         data["front"], data["flags"])
    return None


class _Sink:
  def __init__(self, pm, sm, msgs):
    self.pm, self.sm, self.msgs = pm, sm, msgs

  def __getattr__(self, name):
    return getattr(self.pm, name)

  def send(self, service, message):
    if service == "longitudinalPlan":
      data = messages.read(self.msgs)
      if data.get("flags") and data["guard"] and healthy(self.sm, "carState", "carControl"):
        reason = logic.guard(self.sm["carState"], self.sm["carControl"].longActive, data["flags"])
        if reason:
          logic.tighten(message.longitudinalPlan, reason)
    self.pm.send(service, message)


class _Plan:
  def __init__(self):
    self.msgs = plugins.PluginMsgs()

  def publisher(self, pm, sm):
    return _Sink(pm, sm, self.msgs)


class ParkUss(Plugin):
  # Keep SERVICES empty so hosts that ignore plugin services never relax core
  # carState checks in plannerd or controlsd. Alerts use a private SubMaster.
  SERVICES = ()

  def __init__(self, CP, params):
    super().__init__(CP, params)
    self.rows = {FRONT: Stream(FRONT, params.get_bool("ExtParkUssFrontReversed")), REAR: Stream(REAR)}
    self.guard = params.get_bool("ExtParkUssLongGuard")
    self.dirty = self.sent_front = False
    self.last_send = -20_000_000

  def observe_can(self, can_list, now_ns):
    boot = messages.boot_ns()
    for stamp, frames in can_list:
      for address, data, bus in frames:
        if bus == CANBUS.vehicle and address in self.rows:
          row = self.rows[address]
          if fresh_times(stamp, now_ns, now_ns, boot):
            row.feed(data, stamp, now_ns)
          else:
            row.reset()
          self.dirty = True
    return []

  def publish_state(self, CS_SP):
    now, boot = time.monotonic_ns(), messages.boot_ns()
    front, rear = self.rows[FRONT], self.rows[REAR]
    lost = self.sent_front and not front.fresh(now, boot)
    rear.fresh(now, boot)
    if not lost and (not self.dirty or now - self.last_send < 20_000_000):
      return
    payload = messages.snapshot(front, rear, self.guard, now, boot)
    # The newest row bounds the envelope; readers check each row's original
    # clocks too. Never refresh a row's lifetime on traffic from its peer.
    latest = max((r.receipt for r in (front, rear) if r.healthy), default=now)
    ttl = max(1, (STALE_NS - (now - latest)) // 1_000_000)
    self.dirty = not plugins.send_msg(self, messages.KIND, payload, valid_for_ms=ttl)
    self.last_send, self.sent_front = now, front.healthy

  @classmethod
  def alert_source(cls, CP, params):
    return _Alerts() if params.get_bool("ExtParkUssAlerts") else None

  @classmethod
  def plan_filter(cls, CP, params):
    return _Plan() if params.get_bool("ExtParkUssLongGuard") else None

  @classmethod
  def lat_correction(cls, CP, params):
    return _Lateral() if params.get_bool("ExtParkUssLatNudge") else None
