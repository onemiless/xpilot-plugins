"""Failure cases frozen before the +5/-5 implementation:

- a difference of exactly 5 still sends a +1/-1 frame;
- a large move aligns to a multiple of five instead of adding five to the current value;
- -5 is not encoded as signed six-bit 59;
- another frame is sent before the instrument reports the previous step;
- feedback timeout retries forever instead of pausing after a bounded count;
- km/h and mph choose different display-unit steps;
- disabling the plugin still permits a synthetic wheel frame.
"""
import unittest
import sys
from typing import NamedTuple
from types import SimpleNamespace as N

try:
  import numpy  # noqa: F401  # normal paired-host test environment
except ModuleNotFoundError:
  # Keep this controller regression runnable on the deployment Mac without
  # installing project dependencies; controller.py only needs this tuple.
  import opendbc
  import types
  car = types.ModuleType("opendbc.car")
  can_definitions = types.ModuleType("opendbc.car.can_definitions")

  class CanData(NamedTuple):
    address: int
    dat: bytes
    src: int

  can_definitions.CanData = CanData
  car.can_definitions = can_definitions
  sys.modules["opendbc.car"] = car
  sys.modules["opendbc.car.can_definitions"] = can_definitions

from auto_speed.controller import (AutoSpeedController, FEEDBACK_RETRY_COOLDOWN_NS,
                                   FEEDBACK_TIMEOUT_NS, create_speed_wheel_frame)


KPH_TO_MS = 1 / 3.6
MPH_TO_MS = 0.44704
IDLE = bytes((1, 2, 3, 0, 4, 5, 6, 7))


def state(current, target, now, *, units="KPH", enabled=True):
  unit = MPH_TO_MS if units == "MPH" else KPH_TO_MS
  return N(out=N(cruiseState=N(enabled=True, speedCluster=current * unit), brakePressed=False),
           tesla_speed_limit_assist_enabled=enabled, tesla_speed_limit_target_valid=True,
           tesla_speed_limit_target=target * unit, tesla_speed_units=units,
           tesla_autopilot_active=False, tesla_fused_limit_fresh=True, tesla_map_conflict=False,
           tesla_speed_button_template=IDLE, tesla_speed_button_template_nanos=now,
           tesla_manual_speed_adjustment_counter=0, tesla_speed_auto_resume_gesture_counter=0)


CC = N(enabled=True, cruiseControl=N(cancel=False))


def raw_step(frame):
  raw = frame.dat[3] & 0x3F
  return raw - 0x40 if raw & 0x20 else raw


class TestAutoSpeedStepSizes(unittest.TestCase):
  def armed(self, current, target, *, units="KPH"):
    controller = AutoSpeedController(configured=True)
    self.assertEqual(controller.update(CC, state(current, target, 1, units=units), 1), [])
    now = 500_000_001
    frames = controller.update(CC, state(current, target, now, units=units), now)
    self.assertEqual(len(frames), 1)
    return controller, now, frames[0]

  def test_frame_encodes_only_one_or_five(self):
    self.assertEqual(raw_step(N(dat=create_speed_wheel_frame(IDLE, 5))), 5)
    self.assertEqual(raw_step(N(dat=create_speed_wheel_frame(IDLE, -5))), -5)
    for invalid in (0, 2, -2, 6, -6):
      with self.assertRaises(ValueError):
        create_speed_wheel_frame(IDLE, invalid)

  def test_82_to_90_is_current_plus_five_then_ones(self):
    controller, now, first = self.armed(82, 90)
    steps = [raw_step(first)]
    self.assertEqual(steps, [5])
    self.assertEqual(controller.update(CC, state(82, 90, now + 100_000_000), now + 100_000_000), [])
    current = 87
    for _ in range(3):
      now += 500_000_000
      frame = controller.update(CC, state(current, 90, now), now)
      self.assertEqual(len(frame), 1)
      steps.append(raw_step(frame[0]))
      current += 1
    self.assertEqual(steps, [5, 1, 1, 1])

  def test_thresholds_and_units(self):
    for units in ("KPH", "MPH"):
      for current, target, expected in ((82, 86, 1), (82, 87, 5), (90, 86, -1), (90, 85, -5)):
        with self.subTest(units=units, current=current, target=target):
          _, _, frame = self.armed(current, target, units=units)
          self.assertEqual(raw_step(frame), expected)

  def test_timeout_retries_are_bounded(self):
    controller, now, frame = self.armed(82, 90)
    self.assertEqual(raw_step(frame), 5)
    for retry in range(2):
      now += FEEDBACK_TIMEOUT_NS
      self.assertEqual(controller.update(CC, state(82, 90, now), now), [])
      now += FEEDBACK_RETRY_COOLDOWN_NS
      frames = controller.update(CC, state(82, 90, now), now)
      self.assertEqual([raw_step(f) for f in frames], [5], retry)
    now += FEEDBACK_TIMEOUT_NS
    self.assertEqual(controller.update(CC, state(82, 90, now), now), [])
    now += FEEDBACK_RETRY_COOLDOWN_NS
    self.assertEqual(controller.update(CC, state(82, 90, now), now), [])

  def test_opposite_feedback_is_treated_as_driver_override(self):
    controller, now, frame = self.armed(82, 90)
    self.assertEqual(raw_step(frame), 5)
    now += 500_000_000
    self.assertEqual(controller.update(CC, state(81, 90, now), now), [])
    self.assertTrue(controller.manual_override_active)
    now += 500_000_000
    self.assertEqual(controller.update(CC, state(81, 90, now), now), [])

  def test_disabled_sends_nothing(self):
    controller = AutoSpeedController(configured=True)
    for now in (1, 500_000_001, 1_000_000_001):
      self.assertEqual(controller.update(CC, state(82, 90, now, enabled=False), now), [])


if __name__ == "__main__":
  unittest.main()
