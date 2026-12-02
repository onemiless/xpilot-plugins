"""Nonblocking MineData route acquisition; caller owns source freshness and I/O policy."""
from concurrent.futures import ThreadPoolExecutor
import time

from .minedata_route import build_request, parse_response


class MineDataWorker:
  def __init__(self, fetch, *, executor=None, decode=parse_response, clock=time.monotonic):
    self.fetch, self.decode, self.clock = fetch, decode, clock
    self.executor = executor or ThreadPoolExecutor(max_workers=1, thread_name_prefix='navigation-route')
    self.identity = self.pending_identity = self.pending = self.route = None
    self.retry_at = 0.

  def _request(self, url):
    return self.decode(self.fetch(url))

  def step(self, snapshot, key, *, vehicle_destination=False):
    eligible = (snapshot is not None and
                (snapshot.route_active or vehicle_destination and snapshot.navigation_mode == 'realtime') and not snapshot.gps_weak and
                snapshot.location_present and snapshot.coordinate_system == 'gcj02' and
                snapshot.destination is not None and isinstance(key, str) and bool(key.strip()))
    identity = ((snapshot.session_id, snapshot.route_revision, snapshot.destination, key) if eligible else None)
    if identity != self.identity:
      self.identity, self.route, self.retry_at = identity, None, 0.
    if self.pending is not None and self.pending.done():
      try:
        result = self.pending.result()
        if self.identity is not None and self.pending_identity == self.identity:
          self.route = result
      except Exception:
        if self.pending_identity == self.identity:
          self.retry_at = self.clock() + 10.
      self.pending = self.pending_identity = None
    if self.identity is not None and self.route is None and self.pending is None and self.clock() >= self.retry_at:
      try:
        url = build_request(key, (snapshot.latitude, snapshot.longitude), snapshot.destination)
        self.pending = self.executor.submit(self._request, url)
        self.pending_identity = self.identity
      except (ValueError, RuntimeError):
        self.retry_at = self.clock() + 10.
    return self.route

  def reset(self):
    self.identity = self.pending_identity = self.pending = self.route = None
    self.retry_at = 0.

  def close(self):
    self.identity = self.route = None
    if hasattr(self.executor, 'shutdown'):
      self.executor.shutdown(wait=False, cancel_futures=True)
