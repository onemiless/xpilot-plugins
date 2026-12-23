import math
from functools import lru_cache

from opendbc.can import CANParser
from opendbc.car.can_definitions import CanData
from .constants import (
  ARS408_BUS, ARS408_DBC, ARS408_EXTENDED, ARS408_FILTER_STATE_CONFIG, ARS408_FILTER_STATE_HEADER,
  ARS408_GENERAL, ARS408_MOUNT_INVERTED, ARS408_QUALITY, ARS408_RADAR_STATE, ARS408_RX_DLC, ARS408_STATUS, ARS408_VERSION, FILTER_SIGNAL_SPECS,
)
from .models import (
  FilterStateHeader, FilterStateRecord, ObjectExtended, ObjectGeneral, ObjectQuality, ObjectStatus, ParsedFrame,
  RadarStateSnapshot, SoftwareVersion,
)


MESSAGE_NAMES: dict[int, str] = {
  ARS408_RADAR_STATE: "RadarState",
  ARS408_FILTER_STATE_HEADER: "FilterState_Header",
  ARS408_FILTER_STATE_CONFIG: "FilterState_Cfg",
  ARS408_STATUS: "Obj_0_Status",
  ARS408_GENERAL: "Obj_1_General",
  ARS408_QUALITY: "Obj_2_Quality",
  ARS408_EXTENDED: "Obj_3_Extended",
  ARS408_VERSION: "VersionID",
}


class ARS408Parser:
  def __init__(self, *, mount_inverted: bool = ARS408_MOUNT_INVERTED, diagnostic_fields: bool = True) -> None:
    # RadarPoint yRel/yvRel are left-positive, unlike the model's right-positive y.
    self.lateral_sign = -1.0 if mount_inverted else 1.0
    self.diagnostic_fields = diagnostic_fields
    self._can_parser = CANParser(ARS408_DBC, [(name, math.nan) for name in MESSAGE_NAMES.values()], ARS408_BUS)
    if not diagnostic_fields:
      # Restrict only this parser's message states; the shared DBC stays complete
      # for offline diagnostics. These metadata fields are not used by tracking.
      for address, required in (
        (ARS408_QUALITY, {"Obj_ID", "Obj_ProbOfExist", "Obj_MeasState"}),
        (ARS408_EXTENDED, {"Obj_ID", "Obj_ArelLong", "Obj_Class", "Obj_Length", "Obj_Width"}),
      ):
        state = self._can_parser.message_states[address]
        state.signals = [signal for signal in state.signals if signal.name in required]
        for values in (self._can_parser.vl[address], self._can_parser.ts_nanos[address]):
          for name in list(values):
            if name not in required:
              del values[name]
    self.rejected_frames = 0
    # No ARS408 counters, checksums or alive checks. Keep the last wire frame
    # per address until a diagnostic consumer requests the generic DBC views.
    self._pending: dict[int, tuple[int, CanData]] | None = {}

  @property
  def can_parser(self) -> CANParser:
    if self._pending is not None:
      for timestamp, frame in self._pending.values():
        self._can_parser.update([(timestamp, [frame])])
      self._pending = None
    return self._can_parser

  @property
  def can_valid(self) -> bool:
    return bool(self._can_parser.can_valid)

  def parse(self, timestamp: int, frame: CanData) -> ParsedFrame | None:
    address, data, bus = frame
    if bus != ARS408_BUS or ARS408_RX_DLC.get(address) != len(data):
      self.rejected_frames += 1
      return None

    if type(data) is not bytes:
      data = bytes(data)
      frame = (address, data, bus)
    try:
      parsed = self._decode(address, data, self.lateral_sign, self.diagnostic_fields)
    except ValueError:
      self.rejected_frames += 1
      return None

    if self._pending is None:
      # Once exposed, even a retained reference must see fresh vl/ts_nanos.
      self._can_parser.update([(timestamp, [frame])])
    else:
      self._pending.pop(address, None)
      self._pending[address] = timestamp, frame

    return parsed

  # Identical object payloads recur across cycles. Parsed values are frozen,
  # and only the wire data and these two settings affect their interpretation.
  @staticmethod
  @lru_cache(maxsize=512)
  def _decode(address: int, b: bytes, lateral_sign: float, diagnostic_fields: bool) -> ParsedFrame | None:
    # Motorola fields in ARS408.dbc.
    if address == ARS408_GENERAL:
      x = ((b[1] << 5) | (b[2] >> 3)) * .2 - 500.
      y = (((b[2] & 7) << 8) | b[3]) * .2 - 204.6
      vx = ((b[4] << 2) | (b[5] >> 6)) * .25 - 128.
      vy = (((b[5] & 63) << 3) | (b[6] >> 5)) * .25 - 64.
      prop, rcs = b[6] & 7, b[7] * .5 - 64.
      return ObjectGeneral(b[0], x, lateral_sign * y, vx, lateral_sign * vy, rcs, prop)
    if address == ARS408_QUALITY:
      probability, state = b[6] >> 5, (b[6] >> 2) & 7
      if not diagnostic_fields:
        return ObjectQuality(b[0], probability, state)
      rms = (b[1] >> 3, ((b[1] & 7) << 2) | (b[2] >> 6), (b[2] >> 1) & 31,
             ((b[2] & 1) << 4) | (b[3] >> 4), ((b[3] & 15) << 1) | (b[4] >> 7),
             (b[4] >> 2) & 31, ((b[4] & 3) << 3) | (b[5] >> 5))
      return ObjectQuality(b[0], probability, state, *rms)
    if address == ARS408_EXTENDED:
      ax = ((b[1] << 3) | (b[2] >> 5)) * .01 - 10.
      cls, length, width = b[3] & 7, b[6] * .2, b[7] * .2
      if not diagnostic_fields:
        return ObjectExtended(b[0], ax, cls, length_m=length, width_m=width)
      ay = (((b[2] & 31) << 4) | (b[3] >> 4)) * .01 - 2.5
      angle = ((b[4] << 2) | (b[5] >> 6)) * .4 - 180.
      return ObjectExtended(b[0], ax, cls, ay, angle, length, width)
    if address == ARS408_STATUS:
      count, counter, version = b[0], (b[1] << 8) | b[2], b[3] >> 4
      return ObjectStatus(count, counter, version)
    if address == ARS408_VERSION:
      return SoftwareVersion(b[0], b[1], b[2], bool(b[3] & 2), b[3] & 1)
    if address == ARS408_RADAR_STATE:
      read, write = (b[0] >> 6) & 1, b[0] >> 7
      distance = ((b[1] << 2) | (b[2] >> 6)) * 2
      voltage, temporary, temperature, interference, persistent = ((b[2] >> i) & 1 for i in range(1, 6))
      sensor, sort, relay = b[4] & 7, (b[4] >> 4) & 7, (b[5] >> 1) & 1
      output, quality, extended = (b[5] >> 2) & 3, (b[5] >> 4) & 1, (b[5] >> 5) & 1
      motion, threshold = b[5] >> 6, (b[7] >> 2) & 7
      return RadarStateSnapshot(bool(interference), bool(voltage), bool(temporary), bool(temperature), bool(persistent),
                                sensor, output, bool(quality), bool(extended), motion, distance, read, write, sort, bool(relay), threshold)
    if address == ARS408_FILTER_STATE_HEADER:
      return FilterStateHeader(b[0] >> 3, b[1] >> 3)
    return ARS408Parser._parse_filter_state(b)

  @staticmethod
  def _parse_filter_state(data: bytes) -> FilterStateRecord | None:
    filter_type = data[0] >> 7
    index = (data[0] >> 3) & 0xF
    if filter_type != 1 or index not in FILTER_SIGNAL_SPECS:
      return None
    spec = FILTER_SIGNAL_SPECS[index]
    # The 12/13-bit fields are right-aligned; the upper bits are reserved.
    mask = (1 << spec.bits) - 1
    raw_min = ((data[1] << 8) | data[2]) & mask
    raw_max = ((data[3] << 8) | data[4]) & mask
    minimum = raw_min * spec.resolution + spec.offset
    maximum = raw_max * spec.resolution + spec.offset
    if index == 0:
      minimum = 0.0
    if not (spec.lower <= minimum <= spec.upper and spec.lower <= maximum <= spec.upper and minimum <= maximum):
      return None
    return FilterStateRecord(index, bool(data[0] & 0x4), minimum, maximum)
