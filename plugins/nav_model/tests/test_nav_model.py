"""Host-safe tests for nav_model manifest, version sync, fallback support, failover lifecycle, and packet decoding."""
import base64
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import zlib

import numpy as np

from .. import assets, navigation as nav_mod
from ..blinker_publisher import BlinkerPublisher
from ..failover import NavigationProcess
from ..fallback import supported
from ..navigation import NavigationReader
from ..plugin import NavigationModel


class FakeStockProc:
  def __init__(self, name: str):
    self.name = name
    self.stopped = 0

  def stop(self, block=True):
    assert block is True
    self.stopped += 1


class FakeReader:
  def __init__(self):
    self.updated = {'modelV2': False}
    self.valid = {'modelV2': False}
    self.logMonoTime = {'modelV2': 0}

  def update(self, timeout):
    assert timeout == 0


def test_manifest_version_sync_and_host_fallback_entry():
  from openpilot.tesla import manifest as mf
  root = Path(__file__).resolve().parents[1]
  parsed = mf.parse(root / 'plugin.json')
  assert assets.VERSION == parsed.version
  caps = {**mf.HOST_CAPS, 'native': {'machine': 'aarch64', 'python': 'cpython-312'}}
  ok, reason = mf.compatible(parsed, caps)
  assert ok, reason
  assert not mf.layout_problems(root, 'plugin')
  assert supported() is True


def test_role_takeover_and_failover_lifecycle():
  stock = FakeStockProc('modeld')
  assert NavigationModel.role_processes('role:perception.model', {'modeld': stock}) == []
  now = [10.0]
  reader = FakeReader()
  proc = NavigationProcess('xpilot_ext.nav_model.runner', [stock], clock=lambda: now[0], reader=reader)
  proc._retry_requested = lambda: False

  started_cmds = []

  def fake_start(self):
    started_cmds.append(list(self.cmdline))
    self.proc = SimpleNamespace(exitcode=None)

  def fake_stop(self, retry=True, block=True, sig=None):
    assert block is True
    self.proc = None

  with patch('openpilot.system.manager.process.NativeProcess.start', fake_start), \
       patch('openpilot.system.manager.process.NativeProcess.stop', fake_stop):
    proc.start()
    assert stock.stopped == 1
    assert started_cmds[-1][-1] == 'xpilot_ext.nav_model.runner'

    proc.proc.exitcode = 1
    now[0] = 12.0
    proc.start()
    assert proc.fallback_reason == 'primary_exited'
    assert started_cmds[-1][-1] == 'xpilot_ext.nav_model.fallback'

    proc.stop()
    assert proc.fallback_reason is None
    assert proc.module == 'xpilot_ext.nav_model.runner'


def test_blinker_publisher_bounds_and_invalidation():
  sent = []
  pub = BlinkerPublisher(lambda payload, ttl: sent.append((payload, ttl)))
  meta = np.full((1, 55), 0.25, dtype=np.float32)
  ident = SimpleNamespace(provider='tesnav', session='s1', revision=3)

  pub.update({'meta': meta}, frame_id=10, source_ns=1_000_000_000, now_ns=1_100_000_000,
             navigation_present=True, output_valid=True, navigation_identity=ident)
  assert len(sent) == 1
  assert sent[-1][0]['valid'] is True and sent[-1][0]['session'] == 's1' and sent[-1][1] == 300

  pub.update({'meta': meta}, frame_id=11, source_ns=1_050_000_000, now_ns=1_150_000_000,
             navigation_present=True, output_valid=True, navigation_identity=ident)
  assert len(sent) == 1

  pub.update({'meta': meta}, frame_id=12, source_ns=1_050_000_000, now_ns=1_300_000_000,
             navigation_present=False, output_valid=True, navigation_identity=ident)
  assert len(sent) == 2 and sent[-1][0] == {'version': 1, 'valid': False}


def test_navigation_reader_decodes_self_contained_packet_and_fails_closed():
  import time
  now_ns = time.monotonic_ns()
  pixels = np.full((256, 256), 72, dtype=np.uint8)
  vector = [0.0] * 47
  vector[15], vector[46] = 1.0, 0.75
  pkt = {
    'version': 2,
    'session': 's1',
    'revision': 1,
    'source_ns': now_ns - 50_000_000,
    'generated_ns': now_ns - 10_000_000,
    'expires_ns': now_ns + 400_000_000,
    'coordinate_system': 'wgs84',
    'map': base64.b64encode(zlib.compress(pixels.tobytes(), 1)).decode('ascii'),
    'navigation': vector,
  }
  owner = SimpleNamespace(NAME='tesnav', CLAIMS=('source:navigation',))
  fake_msgs = SimpleNamespace(fresh=lambda _kind: {'tesnav': pkt})

  with patch.object(nav_mod, 'PluginMsgs', return_value=fake_msgs), \
       patch.object(nav_mod, 'active', return_value=[owner]):
    reader = NavigationReader(SimpleNamespace())
    out = reader.read()
    assert out['nav_reset'] is True
    assert out['nav_map'].min() == 72.0
    assert out['navigation'][0, 15] == 1.0

  # Unauthorized (no active source:navigation owner) fails closed
  with patch.object(nav_mod, 'PluginMsgs', return_value=fake_msgs), \
       patch.object(nav_mod, 'active', return_value=[]):
    reader2 = NavigationReader(SimpleNamespace())
    assert reader2.read() == {'nav_reset': True}
