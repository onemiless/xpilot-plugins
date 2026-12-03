import math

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
    self.can_parser = CANParser(ARS408_DBC, [(name, math.nan) for name in MESSAGE_NAMES.values()], ARS408_BUS)
    if not diagnostic_fields:
      # Restrict only this parser's message states; the shared DBC stays complete
      # for offline diagnostics. These metadata fields are not used by tracking.
      for address, required in (
        (ARS408_QUALITY, {"Obj_ID", "Obj_ProbOfExist", "Obj_MeasState"}),
        (ARS408_EXTENDED, {"Obj_ID", "Obj_ArelLong", "Obj_Class", "Obj_Length", "Obj_Width"}),
      ):
        state = self.can_parser.message_states[address]
        state.signals = [signal for signal in state.signals if signal.name in required]
        for values in (self.can_parser.vl[address], self.can_parser.ts_nanos[address]):
          for name in list(values):
            if name not in required:
              del values[name]
    self.rejected_frames = 0
    self._primed = False

  @property
  def can_valid(self) -> bool:
    return bool(self.can_parser.can_valid)

  def parse(self, timestamp: int, frame: CanData) -> ParsedFrame | None:
    address, data, bus = frame
    if bus != ARS408_BUS or ARS408_RX_DLC.get(address) != len(data):
      self.rejected_frames += 1
      return None

    if not self._primed:
      self.can_parser.update([(timestamp, [frame])])
      self._primed = True

    # Decode high-rate object cycle frames (0x60A..0x60D) and 0x204 directly from
    # big-endian wire bytes to avoid per-frame Cython CANParser timeout sweeps in card.
    if address == ARS408_STATUS:
      return ObjectStatus(data[0], (data[1] << 8) | data[2], (data[3] >> 4) & 0xF)
    if address == ARS408_GENERAL:
      v = int.from_bytes(data, "big")
      sign = self.lateral_sign
      return ObjectGeneral(
        raw_id=data[0],
        d_rel=((v >> 43) & 0x1FFF) * 0.2 - 500.0,
        y_rel=sign * (((v >> 32) & 0x7FF) * 0.2 - 204.6),
        v_rel=((v >> 22) & 0x3FF) * 0.25 - 128.0,
        yv_rel=sign * (((v >> 13) & 0x1FF) * 0.25 - 64.0),
        rcs=data[7] * 0.5 - 64.0,
        dynamic_property=data[6] & 0x7,
      )
    if address == ARS408_QUALITY:
      prob = (data[6] >> 5) & 0x7
      mstate = (data[6] >> 2) & 0x7
      if not self.diagnostic_fields:
        return ObjectQuality(data[0], prob, mstate)
      v = int.from_bytes(data, "big")
      return ObjectQuality(
        data[0], prob, mstate,
        dist_long_rms=(data[1] >> 3) & 0x1F, dist_lat_rms=(v >> 38) & 0x1F,
        vrel_long_rms=(data[2] >> 1) & 0x1F, vrel_lat_rms=(v >> 28) & 0x1F,
        arel_long_rms=(v >> 23) & 0x1F, arel_lat_rms=(data[4] >> 2) & 0x1F,
        orientation_rms=(v >> 13) & 0x1F,
      )
    if address == ARS408_EXTENDED:
      v = int.from_bytes(data, "big")
      a_rel = ((v >> 45) & 0x7FF) * 0.01 - 10.0
      obj_cls = data[3] & 0x7
      length_m = data[6] * 0.2
      width_m = data[7] * 0.2
      if not self.diagnostic_fields:
        return ObjectExtended(data[0], a_rel, obj_cls, length_m=length_m, width_m=width_m)
      return ObjectExtended(
        data[0], a_rel, obj_cls,
        sensor_a_rel_lat=((v >> 36) & 0x1FF) * 0.01 - 2.5,
        sensor_orientation_deg=((v >> 22) & 0x3FF) * 0.4 - 180.0,
        length_m=length_m, width_m=width_m,
      )
    if address == ARS408_FILTER_STATE_CONFIG:
      return self._parse_filter_state(data)

    self.can_parser.update([(timestamp, [frame])])
    values = self.can_parser.vl[MESSAGE_NAMES[address]]
    if address == ARS408_VERSION:
      return SoftwareVersion(
        int(values["Version_MajorRelease"]), int(values["Version_MinorRelease"]), int(values["Version_PatchLevel"]),
        bool(values["Version_ExtendedRange"]), int(values["Version_CountryCode"]),
      )
    if address == ARS408_RADAR_STATE:
      return RadarStateSnapshot(
        interference=bool(values["RadarState_Interference"]), voltage_error=bool(values["RadarState_Voltage_Error"]),
        temporary_error=bool(values["RadarState_Temporary_Error"]), temperature_error=bool(values["RadarState_Temperature_Error"]),
        persistent_error=bool(values["RadarState_Persistent_Error"]), sensor_id=int(values["RadarState_SensorID"]),
        output_type=int(values["RadarState_OutputTypeCfg"]), quality_enabled=bool(values["RadarState_SendQualityCfg"]),
        extended_enabled=bool(values["RadarState_SendExtInfoCfg"]), motion_rx_state=int(values["RadarState_MotionRxState"]),
        max_distance_m=int(values["RadarState_MaxDistanceCfg"]), nvm_read_status=int(values["RadarState_NVMReadStatus"]),
        nvm_write_status=int(values["RadarState_NVMwriteStatus"]), sort_index=int(values["RadarState_SortIndex"]),
        ctrl_relay_enabled=bool(values["RadarState_CtrlRelayCfg"]), rcs_threshold=int(values["RadarState_RCS_Threshold"]),
      )
    return FilterStateHeader(int(values["FilterState_NofClusterFilterCfg"]), int(values["FilterState_NofObjectFilterCfg"]))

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
