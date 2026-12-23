"""TesNav glue. The Android/iOS App supplies observations, never actuator commands."""
from openpilot.tesla.plugin import Plugin


def always(started, params, CP):
  return True


class TesNav(Plugin):
  SERVICES = ('navInstruction', 'carControl', 'carState', 'deviceState')

  def __init__(self, CP, params):
    super().__init__(CP, params)
    from .vehicle_gps import VehicleGps
    self.vehicle_gps = VehicleGps() if CP.brand == 'tesla' else None

  def observe_can(self, can_list, now_ns):
    if self.vehicle_gps is not None:
      self.vehicle_gps.observe(can_list, now_ns)
    return []

  def publish_state(self, CS_SP):
    import time
    from openpilot.tesla.plugins import send_msg
    from .vehicle_gps import KIND
    if self.vehicle_gps is not None:
      packet = self.vehicle_gps.packet(time.monotonic_ns())
      if packet is not None:
        send_msg(self, KIND, packet, valid_for_ms=250)

  @classmethod
  def processes(cls):
    from openpilot.system.manager.process import PythonProcess
    return [PythonProcess('tesnavd', f'{__package__}.service', always)]

  @classmethod
  def long_target(cls, CP, params):
    if CP.brand != 'tesla' or not CP.openpilotLongitudinalControl:
      return None
    from .speed import NavigationSpeed
    return NavigationSpeed(params)
