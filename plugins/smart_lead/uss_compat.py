"""Optional park_uss v1 consumer. MONOTONIC receipt and BOOTTIME CAN stamps are distinct."""
import os
import time


def reader():
  from openpilot.tesla import plugins
  try:
    return plugins.PluginMsgs()
  except (AttributeError, ImportError, OSError, RuntimeError):
    return None


def valid_row(row):
  return isinstance(row, list) and len(row) == 6 and all(type(x) is int and 1 <= x <= 500 for x in row)


def read(msgs):
  if msgs is None:
    return None
  try:
    data = msgs.latest("uss.state", "park_uss")
  except (ValueError, TypeError, OSError, RuntimeError):
    return None
  if not isinstance(data, dict):
    return None
  p, raw, reverse, flags = (data.get(k) for k in ("front", "raw", "reversed", "flags"))
  stamp, receipt = data.get("front_ns"), data.get("front_rx")
  if not (valid_row(p) and valid_row(raw) and type(reverse) is bool and p == (raw[::-1] if reverse else raw)
          and type(stamp) is int and type(receipt) is int and 0 <= time.monotonic_ns() - receipt <= 150_000_000):
    return None
  if "REPLAY" not in os.environ and hasattr(time, "CLOCK_BOOTTIME"):
    if not 0 <= time.clock_gettime_ns(time.CLOCK_BOOTTIME) - stamp <= 150_000_000:
      return None
  allowed = {
    "center": (p[2] <= 80 and min(p[1], p[3]) <= 150) or (p[3] <= 80 and min(p[2], p[4]) <= 150),
    "launch": max(p[2], p[3]) <= 100,
    "corner_left": p[0] <= 60 and p[1] <= 150, "corner_right": p[5] <= 60 and p[4] <= 150,
    "left": p[0] <= 80 and p[1] <= 150, "right": p[5] <= 80 and p[4] <= 150,
  }
  if isinstance(flags, list) and all(isinstance(k, str) and allowed.get(k) for k in flags):
    return data
  return None


def hold(data, speed):
  return bool(data and speed < 25 / 3.6 and (data["flags"] or min(data["front"][1:5]) <= 120))
