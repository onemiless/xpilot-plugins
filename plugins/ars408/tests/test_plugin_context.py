"""API wiring failures: no declared subscriptions, cold/stale samples emitting
motion, invalidation retaining an old yaw, wrong mount sign, or excessive TX rate.
Uses real capnp readers, PoseCalibrator and radar DBC with an isolated SubMaster.
"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from opendbc.car import structs
from openpilot import cereal
from openpilot.cereal import log

from .. import motion as motion_module
from ..plugin import ARS408
from .test_transmitter import decode

NOW = 3_000_000_000


def fixture(inverted=True, clock=None):
  params = SimpleNamespace(get_bool=lambda key: inverted if key == 'ExtARS408Inverted' else False)
  motion = log.DeviceMotion.new_message()
  motion.inputsOK = motion.sensorsOK = motion.posenetOK = True
  motion.timestamp = NOW
  motion.angularVelocityDevice = {'x': 0.1, 'y': 0.2, 'z': 0.3, 'valid': True}
  calibration = log.ExtrinsicsCalibration.new_message()
  calibration.rpyCalib = [0., 0., 0.]
  calibration.calStatus = 'calibrated'

  class Snapshot(dict):
    def update(self, timeout):
      assert timeout == 0

  sm = Snapshot(deviceMotion=motion.as_reader(), extrinsicsCalibration=calibration.as_reader())
  for key in ('seen', 'valid', 'logMonoTime'):
    setattr(sm, key, dict.fromkeys(sm, NOW if key == 'logMonoTime' else True))

  def submaster(services):
    assert services == ["deviceMotion", "extrinsicsCalibration"]
    return sm

  messaging = SimpleNamespace(SubMaster=submaster)
  with patch.object(cereal, "messaging", messaging, create=True), \
       patch.object(motion_module, "motion_clock", return_value=clock):
    plugin = ARS408(SimpleNamespace(brand='tesla'), params)
  cs = structs.CarState()
  cs.canValid = True
  cs.vEgoRaw = 10.
  cs.gearShifter = 'drive'
  return plugin, sm, cs


@pytest.mark.parametrize('inverted,sign', [(True, 1), (False, -1)])
def test_host_snapshot_reaches_calibrated_encoder_and_declared_sends(inverted, sign):
  plugin, sm, cs = fixture(inverted)
  assert plugin._motion._sm is sm
  assert plugin.motion_transmitter.update(0, cs, NOW) == []
  plugin.motion_transmitter.update_yaw_rate(*plugin._motion.poll(NOW))
  frames = plugin.motion_transmitter.update(0, cs, NOW)
  assert len(frames) == 2
  assert decode(frames[0], 'SpeedInformation')['RadarDevice_Speed'] == pytest.approx(10.)
  assert decode(frames[1], 'YawRateInformation')['RadarDevice_YawRate'] == pytest.approx(sign * 17.19, abs=.01)
  assert plugin.control_sends(cs, None, NOW) == frames
  assert plugin.motion_transmitter.update(5, cs, NOW + 150_000_001) == []


@pytest.mark.parametrize('failure', ['invalid', 'unseen', 'stale', 'uncalibrated'])
def test_api_invalidates_previous_sample(failure):
  plugin, sm, cs = fixture()
  plugin.motion_transmitter.update_yaw_rate(*plugin._motion.poll(NOW))
  assert plugin.motion_transmitter.yaw_rate_valid(NOW)
  if failure == 'invalid':
    sm.valid['deviceMotion'] = False
  elif failure == 'unseen':
    sm.seen['deviceMotion'] = False
  elif failure == 'stale':
    sm.logMonoTime['deviceMotion'] = NOW - 150_000_001
  else:
    calibration = log.ExtrinsicsCalibration.new_message()
    calibration.rpyCalib = [0., 0., 0.]
    calibration.calStatus = 'uncalibrated'
    sm['extrinsicsCalibration'] = calibration.as_reader()
  assert plugin.control_sends(cs, None, NOW + 1) == []
  assert plugin.motion_transmitter.update(5, cs, NOW + 1) == []


def test_send_scheduler_and_expired_motion():
  plugin, sm, cs = fixture()
  for delta, count in [(0, 2), (1, 0), (49_999_999, 0), (50_000_000, 2),
                       (50_000_001, 0), (100_000_000, 2)]:
    assert len(plugin.control_sends(cs, None, NOW + delta)) == count
  assert plugin.control_sends(cs, None, NOW + 200_000_000) == []


def test_host_manifest_and_sensor_input_rules():
  from openpilot.tesla import manifest as mf, panda_rules

  manifest_path = Path(__file__).parents[1] / 'plugin.json'
  parsed = mf.parse(manifest_path)
  ok, reason = mf.compatible(parsed, mf.HOST_CAPS)
  assert ok, reason
  assert set(parsed.claims) == {'source:radar', 'can.tx:0x300:1', 'can.tx:0x301:1'}
  assert parsed.requires == {'hooks': ['radar_interface', 'control_sends'], 'rule_abi': 1}
  rules = tuple(panda_rules.encode_rule(r) for r in parsed.rules)
  assert all(rule[43] == 1 for rule in rules)  # sensor_input flag
  assert [r['tx_address'] for r in parsed.rules] == [0x300, 0x301]
  assert len(panda_rules.encode_rules(parsed.rules)) > 0

  plugin, _sm, cs = fixture()
  frames = plugin.control_sends(cs, None, NOW)
  assert [(addr, len(dat), bus) for addr, dat, bus in frames] == [(0x300, 2, 1), (0x301, 2, 1)]
  by_addr = {r['tx_address']: r for r in parsed.rules}
  for addr, dat, _bus in frames:
    spec = by_addr[addr]
    assert len(dat) == spec['tx_length']
    raw = int.from_bytes(dat, 'little')
    for field in spec['fields']:
      val = (raw >> field['bit_offset']) & ((1 << field['width']) - 1)
      assert field['min'] <= val <= field['max'] or val in field['exempt_values']


@pytest.mark.parametrize("age", [0, 1, 149_999_999, 150_000_000, 150_000_001, -1])
def test_after_suspend_preserves_sample_age_and_fails_closed(age):
  card_now = 1_000_000_000
  plugin, sm, cs = fixture(clock=lambda: NOW + age)
  frames = plugin.control_sends(cs, None, card_now)
  valid = 0 <= age <= 150_000_000
  assert len(frames) == (2 if valid else 0)
  assert plugin.motion_transmitter.yaw_rate_timestamp_ns == (card_now - age if valid else 0)
  assert plugin.motion_transmitter.yaw_rate_valid(card_now) == valid
  if valid:
    sm.logMonoTime["deviceMotion"] = NOW + age + 1
    assert plugin.control_sends(cs, None, card_now + 1) == []
    assert not plugin.motion_transmitter.yaw_rate_valid(card_now + 1)


def test_cache_never_freezes_the_clock_offset():
  boot = NOW
  plugin, sm, cs = fixture(clock=lambda: boot)
  sm.logMonoTime["deviceMotion"] -= 7
  assert plugin._motion.poll(900_000_000)[1] == 899_999_993
  boot += 100_000_000
  assert plugin._motion.poll(900_000_001)[1] == 799_999_994
  boot += 50_000_000
  assert plugin._motion.poll(900_000_002) == (None, 0)


def test_live_clock_selection_and_replay(monkeypatch):
  fake = SimpleNamespace(CLOCK_BOOTTIME=7, clock_gettime_ns=lambda key: NOW if key == 7 else 0)
  monkeypatch.setattr(motion_module, "time", fake)
  monkeypatch.delenv("REPLAY", raising=False)
  assert motion_module.motion_clock()() == NOW
  monkeypatch.setenv("REPLAY", "1")
  assert motion_module.motion_clock() is None
  monkeypatch.delenv("REPLAY")
  monkeypatch.delattr(fake, "CLOCK_BOOTTIME")
  assert motion_module.motion_clock() is None
