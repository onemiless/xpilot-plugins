"""Short-lived uss.state snapshots. Validate each row independently, even across suspend."""
import os
import time

from .decoder import fresh_times
from .logic import conditions

KIND = "uss.state"
SOURCE = "park_uss"


def boot_ns():
  # Linux pandad uses CLOCK_BOOTTIME. Replay and Windows have no matching live clock.
  if "REPLAY" not in os.environ and hasattr(time, "CLOCK_BOOTTIME"):
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME)
  return None


def snapshot(front, rear, guard_enabled, now, boot):
  out = {"guard": guard_enabled, "reversed": front.reverse}
  for key, row in (("front", front), ("rear", rear)):
    if row.fresh(now, boot):
      out[key] = row.values
      out[key + "_ns"] = row.stamp
      out[key + "_rx"] = row.receipt
  if front.healthy:
    out.update(raw=front.raw, flags=front.flags)
  return out


def valid_row(row):
  return isinstance(row, list) and len(row) == 6 and all(type(x) is int and 1 <= x <= 500 for x in row)


def read(msgs):
  data = msgs.latest(KIND, SOURCE)
  if not isinstance(data, dict):
    return {}
  now, boot = time.monotonic_ns(), boot_ns()
  out = {}
  for key in ("front", "rear"):
    if valid_row(data.get(key)) and fresh_times(data.get(key + "_ns"), data.get(key + "_rx"), now, boot):
      out[key] = data[key]
  if "front" in out:
    p, flags = out["front"], data.get("flags")
    reverse = data.get("reversed")
    raw = data.get("raw")
    if not (valid_row(raw) and type(reverse) is bool and all(p[i] == raw[5-i if reverse else i] for i in range(6))
            and isinstance(flags, list) and all(isinstance(k, str) and conditions(p).get(k) for k in flags)):
      del out["front"]
    else:
      out.update(raw=raw, reversed=reverse, flags=flags, guard=data.get("guard") is True)
  return out
