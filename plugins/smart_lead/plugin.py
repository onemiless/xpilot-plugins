from openpilot.tesla.plugin import Plugin


class SmartLead(Plugin):
  SERVICES = ()

  @classmethod
  def lat_correction(cls, CP, params):
    if params.get_bool("ExtSmartLead") and params.get_bool("ExtSmartLeadLatTrack"):
      from .lat_track import LatTrack
      return LatTrack()
    return None
