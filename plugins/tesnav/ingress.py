"""Unprivileged LAN UDP 4213 navigation ingress and bounded HTTPS fetch for TesNav.

Admits RFC1918 IPv4 UDP datagrams up to 8192 bytes arriving on wlan0 (Linux IP_PKTINFO),
with 100 pps global and 20 pps per-peer limits, 1 s cached source:navigation ownership
revalidation, and single-shot v3 unicast acknowledgement. No root, routing, DNS or shell.
"""
import ipaddress
import json
import socket
import struct
import time
import urllib.request
from urllib.parse import urlsplit

NETWORKS = tuple(ipaddress.ip_network(x) for x in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
PORT, MAX_BYTES, TIMEOUT_S = 4213, 8192, 15


def private_peer(host: str) -> bool:
  try:
    address = ipaddress.ip_address(host)
    return address.version == 4 and any(address in network for network in NETWORKS)
  except ValueError:
    return False


def authorized(provider: str) -> bool:
  from openpilot.common.params import Params
  from openpilot.tesla import plugins
  return plugins.owner(Params(), 'source:navigation') == provider


class NavigationIngress:
  ACK_TELEMETRY_ABI = 1
  HTTPS_FETCH_ABI = 1

  def __init__(self, provider: str = 'tesnav', *, authorize=None, transport=None,
               interface: str | None = 'wlan0', interface_index: int | None = None):
    self._raw_authorize = authorize or (lambda: authorized(provider))
    self._auth_checked_until = 0.
    self._auth_ok = False
    self._interface_checked_until = 0.
    self._interface = interface if interface_index is None else None
    self.sock, self.peer = transport, None
    if interface_index is not None:
      self.interface_index = interface_index
    elif interface is not None:
      self.interface_index = socket.if_nametoindex(interface)
    else:
      self.interface_index = None
    self.window, self.total, self.counts = int(time.monotonic()), 0, {}
    self._check(force_auth=(authorize is None))
    if self.sock is None:
      self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
      try:
        self.sock.settimeout(.05)
        if self.interface_index is not None:
          self.sock.setsockopt(socket.IPPROTO_IP, 8, 1)  # Linux IP_PKTINFO
        self.sock.bind(('0.0.0.0', PORT))
      except BaseException:
        self.close()
        raise

  def _authorized(self, now: float, force: bool = False) -> bool:
    if not force and self._auth_checked_until - 1. <= now < self._auth_checked_until:
      return self._auth_ok
    self._auth_ok = bool(self._raw_authorize())
    self._auth_checked_until = now + 1.
    return self._auth_ok

  def _check(self, *, force_auth: bool = False) -> None:
    now = time.monotonic()
    if not self._authorized(now, force=force_auth):
      self.close()
      raise PermissionError('Navigation provider is not the enabled source owner')
    if now >= self._interface_checked_until or now < self._interface_checked_until - 1.:
      if self._interface is not None:
        try:
          current = socket.if_nametoindex(self._interface)
        except OSError:
          current = 0
        if current != self.interface_index:
          self.close()
          raise OSError('Navigation interface changed')
      self._interface_checked_until = now + 1.

  def fetch_https(self, url: str) -> bytes:
    """Bounded HTTPS GET (<= 2 MiB) off the control thread with credential-safe errors."""
    self._check()
    if self.sock is None or self.sock.fileno() < 0:
      raise PermissionError('Navigation ingress is closed')
    if not isinstance(url, str) or not 1 <= len(url) <= 4096:
      raise ValueError('Invalid navigation URL')
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None or
        parsed.password is not None or parsed.port not in (None, 443) or parsed.fragment):
      raise ValueError('Navigation fetch requires HTTPS port 443')
    limit = 2 * 1024 * 1024
    try:
      with urllib.request.urlopen(url, timeout=TIMEOUT_S) as resp:
        body = resp.read(limit + 1)
      if len(body) > limit:
        raise ValueError('Navigation response exceeds limit')
    except Exception:
      raise OSError('Navigation HTTPS fetch failed') from None
    self._check(force_auth=True)
    if self.sock is None or self.sock.fileno() < 0:
      raise PermissionError('Navigation ingress is closed')
    return body

  def receive(self):
    self._check()
    self.peer = None
    try:
      if self.interface_index is not None:
        body, ancillary, flags, address = self.sock.recvmsg(MAX_BYTES + 1, socket.CMSG_SPACE(12))
      else:
        body, address = self.sock.recvfrom(MAX_BYTES + 1)
        ancillary, flags = (), 0
    except TimeoutError:
      self._check()
      return None
    self._check()
    if flags & getattr(socket, 'MSG_CTRUNC', 0):
      return None
    if self.interface_index is not None:
      info = [data for level, kind, data in ancillary if level == socket.IPPROTO_IP and kind == 8]
      if len(info) != 1 or len(info[0]) < 12 or struct.unpack('=I4s4s', info[0][:12])[0] != self.interface_index:
        return None
    now = time.monotonic()
    if int(now) != self.window:
      self.window, self.total, self.counts = int(now), 0, {}
    self.total += 1
    if self.total > 100 or not private_peer(address[0]) or not 0 < len(body) <= MAX_BYTES:
      return None
    count = self.counts.get(address[0], 0) + 1
    self.counts[address[0]] = count
    if count > 20:
      return None
    self.peer = (address, now)
    return body, address[0]

  def ack(self, value: dict) -> None:
    self._check()
    if self.peer is None or time.monotonic() - self.peer[1] > .5:
      raise PermissionError('No current navigation peer')
    required = {'messageType', 'schemaVersion', 'sessionId', 'sequence'}
    if (not required <= set(value) or set(value) - required - {'vehicleTelemetry'}
        or value['messageType'] != 'navassist_udp_ack' or value['schemaVersion'] != 3
        or not isinstance(value['sessionId'], str) or not 1 <= len(value['sessionId']) <= 64
        or type(value['sequence']) is not int or not 1 <= value['sequence'] < 2**63):
      raise ValueError('Invalid navigation acknowledgement')
    if 'vehicleTelemetry' in value and not isinstance(value['vehicleTelemetry'], dict):
      raise ValueError('Invalid vehicle telemetry')
    body = json.dumps(value, separators=(',', ':'), allow_nan=False).encode()
    if len(body) > 2048:
      raise ValueError('Navigation acknowledgement exceeds 2048 bytes')
    self.sock.sendto(body, self.peer[0])
    self.peer = None

  def close(self) -> None:
    if self.sock is not None:
      self.sock.close()
    self.peer = None

  def __enter__(self):
    return self

  def __exit__(self, *_args):
    self.close()
