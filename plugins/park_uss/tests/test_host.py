"""Exercise the public host interfaces without AF_UNIX, raylib or a vehicle."""
import ast
import importlib
import json
import os
import re
from pathlib import Path
import sys
from types import SimpleNamespace as NS, ModuleType

import pytest

if os.name == "nt":
  sys.modules.setdefault("fcntl", ModuleType("fcntl"))

from openpilot.cereal import log
from openpilot.cereal.services import SERVICE_LIST
from openpilot.tesla import manifest as mf, plugins, plugin_msgd
from openpilot.tesla.plugin_params import ParamsView
from opendbc.car.tesla.values import CANBUS

from .. import messages
from ..plugin import ParkUss
from .test_uss import CENTER, CLEAR, FRONT, REAR, MS, OFFSET, SPILL, car, frame

DIR = Path(__file__).resolve().parents[1]
HOST = Path(mf.__file__).resolve().parents[1]
MANIFEST = mf.parse(DIR / "plugin.json")


def test_contract():
  m = MANIFEST
  assert mf.compatible(m, mf.HOST_CAPS) == (True, "")
  assert m.stage in mf.STAGES and m.category == mf.category_of(m.claims) == "lateral"
  assert m.claims == ("msg:uss.state", "alert", "plan.filter", "lat.correction")
  assert not m.rules and not m.platform and all(mf.shared(c) for c in m.claims)
  assert m.requires == {"hooks": ["__init__", "observe_can", "publish_state", "alert_source", "plan_filter", "lat_correction"],
                        "msg": ["uss.state"]}
  assert not mf.layout_problems(DIR) and not mf.tile_problems(DIR / "ui.py", m.use)
  assert CANBUS.vehicle == 1 and ParkUss.processes() == []
  spec = json.loads((DIR / "plugin.json").read_text(encoding="utf-8"))
  for text in [spec["name"], spec["description"], *(row["label"] for row in spec["settings"])]:
    assert re.search(r"[一-鿿]", text) and not re.search("[A-Za-z]", text)
  names = ["traffic_light", "tesla_tlssc", "tesla_dynamic_acc", "nav_lane_change", "bms", "blindspot_edges", "park_uss"]
  others = [mf.parse(DIR.parent / n / "plugin.json") for n in names]
  items = [(p.id, p.priority, p.claims) for p in others]
  # ars408 is not part of the original store baseline. CI also exercises its
  # published claims when running without a sibling checkout.
  ars = Path(os.environ.get("ARS408_MANIFEST", DIR.parent / "ars408/plugin.json"))
  if ars.exists():
    a = mf.parse(ars)
    items.append((a.id, a.priority, a.claims))
  else:
    items.append(("ars408", 100, ("source:radar", "can.tx:0x300:1", "can.tx:0x301:1")))
  enabled = set(names + ["ars408"])
  assert mf.resolve(items, enabled) == (enabled, {})


def test_subscriptions():
  # Keep SERVICES empty so older hosts never put carState on ignore_alive/valid.
  assert ParkUss.SERVICES == ()
  for path, needed in [("controls/plannerd.py", {"carState", "carControl"}),
                       ("controls/controlsd.py", {"carState", "modelV2"})]:
    tree = ast.parse((HOST / "selfdrive" / path).read_text(encoding="utf-8"))
    subscribed = {s.value for call in ast.walk(tree) if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                  and call.func.attr in ("SubMaster", "submaster") for s in ast.walk(call.args[0]) if isinstance(s, ast.Constant)}
    assert needed <= SERVICE_LIST.keys()
    assert needed <= subscribed


class SM(dict):
  def __init__(self):
    super().__init__(carState=car(), carControl=NS(longActive=True), modelV2=NS(meta=NS(laneChangeState="off")))
    self.valid, self.alive, self.seen = (dict.fromkeys(self, True) for _ in range(3))

  def update(self, timeout=0):
    assert timeout == 0


@pytest.fixture
def env(monkeypatch, tmp_path):
  from openpilot import cereal
  monkeypatch.setattr(mf, "INSTALL_DIR", tmp_path)
  params = ParamsView(None, MANIFEST.params)
  clock = NS(now=0, offset=OFFSET)
  monkeypatch.setattr(messages.time, "monotonic_ns", lambda: clock.now)
  monkeypatch.setattr(messages, "boot_ns", lambda: clock.now + clock.offset)
  sm = SM()
  def submaster(services):
    assert services == ["carState"]
    return sm
  monkeypatch.setattr(cereal, "messaging", NS(SubMaster=submaster), raising=False)
  store = NS(data=None, sent=[])
  def send(plugin, kind, payload, valid_for_ms):
    assert kind == "uss.state" and 0 < valid_for_ms <= 150
    store.sent.append((payload, valid_for_ms))
    store.data = json.loads(json.dumps(payload))
    return True
  def latest(kind, source):
    assert kind == "uss.state" and source == "park_uss"
    return store.data
  monkeypatch.setattr(plugins, "send_msg", send)
  monkeypatch.setattr(plugins, "PluginMsgs", lambda: NS(latest=latest))
  return NS(params=params, clock=clock, store=store, sm=sm)


def feed(env, probes, reverse=False):
  env.params.put_bool("ExtParkUssFrontReversed", reverse)
  env.params.put_bool("ExtParkUssLongGuard", True)
  obj = ParkUss(None, env.params)
  for i in range(6):
    env.clock.now = i * 40 * MS
    frames = [(FRONT, frame(probes, i), 1), (REAR, frame([150] + CLEAR[1:], i, REAR), 1)]
    assert obj.observe_can([(OFFSET + env.clock.now, frames)], env.clock.now) == []
    obj.publish_state(None)
  return obj


def test_defaults_alerts_and_stale(env):
  p = env.params
  assert not p.get_bool(MANIFEST.enable_param) and not p.get_bool("ExtParkUssFrontReversed")
  assert not ParkUss.plan_filter(None, p) and not ParkUss.lat_correction(None, p)
  assert ParkUss.alert_source(None, p) is None
  p.put_bool("ExtParkUssAlerts", True)
  source = ParkUss.alert_source(None, p)
  assert not source.update(env.sm)
  feed(env, [500, 75, 60, 500, 500, 500])
  a, = source.update(env.sm)
  assert a.severity == "warning" and a.title == "前方障碍物" and len(a.title) <= 60 and len(a.body) <= 80
  assert not source.update(env.sm)
  source = ParkUss.alert_source(None, p)
  env.sm["carState"].gearShifter = "reverse"
  assert not source.update(env.sm)
  env.sm["carState"].gearShifter = "drive"
  env.sm.valid["carState"] = False
  assert not source.update(env.sm)
  env.sm.valid["carState"] = True
  env.clock.offset *= 2
  assert not source.update(env.sm)
  p.put_bool("ExtParkUssAlerts", False)
  assert ParkUss.alert_source(None, p) is None


def test_bus_errors_and_expiry(env):
  obj = feed(env, SPILL)
  assert env.store.data["flags"] == ["corner_left", "left"]
  t = env.clock.now = 205 * MS
  obj.observe_can([(OFFSET + t, [(FRONT, b"", 0), (REAR, b"", 2), (0x123, b"", 1)])], t)
  obj.publish_state(None)
  assert obj.rows[FRONT].healthy and obj.rows[REAR].healthy
  obj.observe_can([(OFFSET + t, [(FRONT, b"", 1)])], t)
  obj.publish_state(None)
  assert "front" not in env.store.data and "rear" in env.store.data
  assert env.store.sent[-1][1] == 145
  env.clock.now = 351 * MS
  assert not messages.read(plugins.PluginMsgs())
  obj.publish_state(None)
  assert not obj.rows[REAR].healthy


def test_wire_budget(env):
  feed(env, SPILL, True)
  data, ttl = env.store.sent[-1]
  assert data["front"] == SPILL[::-1] and data["raw"] == SPILL and data["flags"] == ["corner_right", "right"]
  body = json.dumps(data)
  msg = log.Event.new_message(logMonoTime=env.clock.now, valid=True)
  msg.init("pluginMsg")
  msg.pluginMsg = dict(source="park_uss", kind="uss.state", payload=body, validForMs=ttl, seq=1)
  wire = msg.to_bytes()
  with log.Event.from_bytes(wire) as event:
    assert json.loads(event.pluginMsg.payload) == data and event.pluginMsg.validForMs == 150
  assert len(body.encode()) < plugin_msgd.MAX_PAYLOAD
  assert len(wire) * plugin_msgd.SOURCE_HZ < plugin_msgd.SOURCE_BYTES
  assert len(wire) * 50 < plugin_msgd.TOTAL_BYTES // 24


def test_real_plan_sink(env):
  feed(env, CENTER)
  filters = [ParkUss.plan_filter(None, env.params)]
  sent = []
  pm = NS(send=lambda name, msg: sent.append((name, msg)))
  sink = plugins.plan_sink(filters, pm, env.sm)
  event = log.Event.new_message()
  plan = event.init("longitudinalPlan")
  plan.aTarget, plan.allowThrottle = 1., True
  plan.speeds, plan.accels, plan.jerks = [0., 2.], [1., -3.], [-2., 0.]
  sink.send("longitudinalPlanSP", event)
  assert plan.aTarget == 1.
  sink.send("longitudinalPlan", event)
  assert plan.aTarget == pytest.approx(-1.6) and not plan.allowThrottle
  assert list(plan.speeds) == [0., 2.] and list(plan.accels) == [1., -3.] and list(plan.jerks) == [-2., 0.]
  assert len(sent) == 2 and filters
  env.sm["carState"].vEgo = 0.
  plan.aTarget = 1.
  env.sm["carControl"].longActive = False
  sink.send("longitudinalPlan", event)
  assert plan.aTarget == 1. and not plan.shouldStop
  env.sm["carControl"].longActive = True
  sink.send("longitudinalPlan", event)
  assert plan.aTarget == -0.5 and plan.shouldStop
  env.clock.now += 151 * MS
  plan.aTarget = 1.
  sink.send("longitudinalPlan", event)
  assert plan.aTarget == 1. and len(sent) == 5 and filters


def test_host_lateral_gate(env):
  feed(env, SPILL)
  env.params.put_bool("ExtParkUssLatNudge", True)
  corrections = [ParkUss.lat_correction(None, env.params)]
  apply = plugins.apply_lat_corrections
  assert apply(corrections, env.sm, 2., 0., False) == 0.
  assert apply(corrections, env.sm, 2., 0., True) == 0.001
  env.sm.alive["modelV2"] = False
  assert apply(corrections, env.sm, 2., 0., True) == 0.
  assert corrections


def test_hud(env, monkeypatch):
  from openpilot.tesla.ui import tiles
  texts = []
  rl = NS(Color=lambda *a: a, Rectangle=lambda x, y, w, h: NS(x=x, y=y, width=w, height=h),
          WHITE=1, SKYBLUE=2, draw_rectangle=lambda *a: None)
  def draw(weight, label, x, y, size, color):
    assert weight == "medium" and 0 <= y <= 44 - size
    assert 0 <= x <= 252 - sum(size if ord(c) > 127 else size * 0.6 for c in label)
    texts.append(label)
  monkeypatch.setitem(sys.modules, "openpilot.system.ui.lib.application", NS(FontWeight=NS(MEDIUM="medium")))
  monkeypatch.setitem(sys.modules, "openpilot.tesla.ui.tile", NS(text=draw))
  monkeypatch.setitem(sys.modules, "pyray", rl)
  monkeypatch.setitem(sys.modules, "openpilot.tesla.ui.plugin_ui", NS(HudOverlay=object))
  ui = importlib.import_module("..ui", __package__)
  hud = ui.ParkHud()
  # Default box must stay inside MICI view and never overlap any built-in HUD box.
  view = rl.Rectangle(0, 0, *tiles.MICI)
  box = hud.default_rect(view)
  assert 0 <= box.x and box.x + box.width <= view.width and 0 <= box.y and box.y + box.height <= view.height
  for name, (bx, by, bw, bh) in tiles.builtin_hud_boxes((0, 0, *tiles.MICI)).items():
    assert box.x + box.width <= bx or bx + bw <= box.x or box.y + box.height <= by or by + bh <= box.y, name
  for bad in [None, {}, 1, {"front": [0] * 6}, {"front": CLEAR, "flags": 1}]:
    env.store.data = bad
    hud.update()
    assert hud.state()[0][0] == ("前0", None)
  feed(env, SPILL, True)
  hud.update()
  slots, badge = hud.state()
  assert slots[0] == ("前5", 377) and slots[5] == ("前0", 29) and slots[-1] == ("后", 150) and badge
  hud._render(NS(x=0, y=0))
  assert {"前5", "前0", "纵", "后", "29", "--"} <= set(texts)
  env.clock.now += 151 * MS
  hud.update()
  assert all(cm is None for _, cm in hud.state()[0]) and not hud.state()[1]


@pytest.mark.parametrize("reverse, expected", [(False, 1), (True, -1)])
def test_steering_conversion(env, reverse, expected):
  from openpilot.selfdrive.controls.lib.latcontrol_angle import LatControlAngle
  from opendbc.car.vehicle_model import VehicleModel

  feed(env, SPILL, reverse)
  env.params.put_bool("ExtParkUssLatNudge", True)
  corr = ParkUss.lat_correction(None, env.params)
  curv = plugins.apply_lat_corrections([corr], env.sm, 2., 0., True)
  cp = NS(brand="tesla", steerLimitTimer=1., rotationalInertiaPerMass=1., wheelbase=2.89, centerToFront=1.4,
          tireStiffnessFrontPerMass=50., tireStiffnessRearPerMass=55., steerRatio=14.)
  ctrl = LatControlAngle(cp, None, None, 0.01)
  _, angle, _ = ctrl.update(True, car(steeringAngleDeg=0.), VehicleModel(cp), NS(roll=0., angleOffsetDeg=0.),
                            False, curv, None, False, 0.)
  assert expected * curv > 0 and expected * angle < 0


def test_backlog_and_independent_rows(env):
  obj = feed(env, SPILL)
  # A rear refresh must not keep old front evidence alive in any reader.
  env.clock.now = 340 * MS
  for i in (6, 7):
    t = (240 + (i-6)*40) * MS
    obj.observe_can([(OFFSET + t, [(REAR, frame(CLEAR, i, REAR), 1)])], env.clock.now)
  obj.publish_state(None)
  assert "front" in env.store.data
  env.clock.now = 351 * MS
  assert messages.read(plugins.PluginMsgs()) == {"rear": CLEAR}
  env.clock.offset += OFFSET
  # Even six queued frames with valid counters cannot confirm after resume.
  obj.observe_can([(OFFSET + i*40*MS, [(FRONT, frame(CENTER, i), 1)]) for i in range(6)], env.clock.now)
  obj.publish_state(None)
  assert not obj.rows[FRONT].healthy and not messages.read(plugins.PluginMsgs())


def test_real_send_and_expiry(monkeypatch):
  datagrams = []
  monkeypatch.setattr(plugins, "_msg_socket", NS(sendto=lambda data, addr: datagrams.append(data)))
  sender = NS(NAME=MANIFEST.id, CLAIMS=MANIFEST.claims)
  payload = {"front": CENTER, "flags": ["center"]}
  assert plugins.send_msg(sender, "uss.state", payload, valid_for_ms=120)
  record = json.loads(datagrams[0])
  stamp = record["logMonoTime"]
  assert len(datagrams[0]) < plugin_msgd.MAX_DATAGRAM
  assert record["kind"] == "uss.state" and record["source"] == MANIFEST.id
  assert record["validForMs"] == 120 and json.loads(record["payload"]) == payload
  from openpilot import cereal
  transport = NS(drain_sock=lambda sock: [NS(pluginMsg=NS(**record), logMonoTime=stamp)])
  monkeypatch.setattr(cereal, "messaging", transport, raising=False)
  reader = plugins.PluginMsgs(sock=object())
  assert reader.fresh("uss.state", stamp + 120 * MS) == {"park_uss": payload}
  assert not reader.fresh("uss.state", stamp + 120 * MS + 1)


def test_boot_ns_live_and_replay(monkeypatch):
  fake = NS(CLOCK_BOOTTIME=7, clock_gettime_ns=lambda key: OFFSET if key == 7 else 0)
  monkeypatch.setattr(messages, "time", fake)
  monkeypatch.delenv("REPLAY", raising=False)
  assert messages.boot_ns() == OFFSET
  monkeypatch.setenv("REPLAY", "1")
  assert messages.boot_ns() is None
  monkeypatch.delenv("REPLAY")
  monkeypatch.delattr(fake, "CLOCK_BOOTTIME")
  assert messages.boot_ns() is None


@pytest.mark.parametrize("reverse, title", [(False, "左前角近距"), (True, "右前角近距")])
def test_corner_once(env, reverse, title):
  env.params.put_bool("ExtParkUssAlerts", True)
  source = ParkUss.alert_source(None, env.params)
  feed(env, SPILL, reverse)
  event, = source.update(env.sm)
  assert (event.severity, event.title) == ("info", title)
  assert not source.update(env.sm)
