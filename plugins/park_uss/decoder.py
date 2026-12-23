"""Separate CAN (BOOTTIME) and receipt (MONOTONIC) timelines."""
from .logic import Confirmations

FRONT, REAR = 0x20E, 0x22E
GAP_NS = 130_000_000
STALE_NS = 150_000_000


def decode(address, data):
  if address not in (FRONT, REAR) or len(data) != 8:
    return None
  if (sum(data[:7]) + (address >> 8) + (address & 255)) % 256 != data[7]:
    return None
  bits = int.from_bytes(data, "little")
  probes = [(bits >> (9 * i)) & 511 for i in range(6)]
  if not all(1 <= cm <= 500 for cm in probes):
    return None
  return probes, (bits >> 54) & 3


def fresh_times(stamp, receipt, now, boot):
  return (type(receipt) is int and type(stamp) is int and 0 <= now - receipt <= STALE_NS
          and (boot is None or 0 <= boot - stamp <= STALE_NS))


class Stream:
  def __init__(self, address, reverse=False):
    self.address = address
    self.reverse = reverse and address == FRONT
    self.reset()

  def reset(self):
    self.counter = self.stamp = self.receipt = None
    self.raw = self.values = None
    self.flags = []
    self.timer = Confirmations()
    self.healthy = False

  def feed(self, data, stamp, receipt):
    decoded = decode(self.address, data)
    if decoded is None:
      self.reset()
      return
    raw, counter = decoded
    if not (self.counter is not None and counter == (self.counter + 1) % 4
            and 0 < stamp - self.stamp <= GAP_NS and 0 <= receipt - self.receipt <= STALE_NS):
      self.reset()
    # A first good frame seeds the next pair and the hold, never an output.
    self.healthy = self.counter is not None
    self.counter, self.stamp, self.receipt = counter, stamp, receipt
    values = raw[::-1] if self.reverse else raw
    flags = self.timer.update(values, stamp) if self.address == FRONT else []
    if self.healthy:
      self.raw, self.values, self.flags = raw, values, flags

  def fresh(self, now, boot):
    if self.counter is not None and not fresh_times(self.stamp, self.receipt, now, boot):
      self.reset()
    return self.healthy
