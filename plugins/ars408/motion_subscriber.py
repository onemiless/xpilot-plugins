"""Plugin-owned nonblocking motion subscription; no authority or CAN writes."""
from .motion import radar_yaw_rate_context


class MotionSubscriber:
  def __init__(self, *, sm=None, calibrator=None):
    if sm is None:
      from openpilot.cereal import messaging
      sm = messaging.SubMaster(['deviceMotion', 'extrinsicsCalibration'])
    if calibrator is None:
      from openpilot.selfdrive.locationd.helpers import PoseCalibrator
      calibrator = PoseCalibrator()
    self._sm = sm
    self._calibrator = calibrator
    self._cache = {}

  def poll(self, now_ns):
    self._sm.update(0)
    return radar_yaw_rate_context(self._sm, now_ns, self._calibrator, self._cache)
