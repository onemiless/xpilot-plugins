"""Plugin-owned nonblocking motion subscription; no authority or CAN writes."""
from .motion import radar_yaw_rate_context


class MotionSubscriber:
  def __init__(self, *, sm=None, calibrator=None, clock=None):
    if sm is None:
      from openpilot.cereal import messaging
      sm = messaging.SubMaster(['deviceMotion', 'extrinsicsCalibration'])
    if calibrator is None:
      from openpilot.selfdrive.locationd.helpers import PoseCalibrator
      calibrator = PoseCalibrator()
    self._sm = sm
    self._calibrator = calibrator
    self._cache = {}
    self._clock = clock

  def poll(self, now_ns):
    self._sm.update(0)
    sample_now = now_ns if self._clock is None else self._clock()
    yaw, stamp = radar_yaw_rate_context(self._sm, sample_now, self._calibrator, self._cache)
    # Keep the cache in cereal time. The sender and health check use card time.
    if not stamp:
      return None, 0
    return yaw, now_ns - (sample_now - stamp)
