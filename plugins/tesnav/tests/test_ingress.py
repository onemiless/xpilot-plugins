"""Unit tests for TesNav's self-contained NavigationIngress, manifest compatibility, and ASCII UI strings."""
import ast
import socket
import struct
import time
from pathlib import Path

import pytest

from ..ingress import NavigationIngress, private_peer


class FakeSock:
  def __init__(self, packets=()):
    self.packets = list(packets)
    self.sent = []
    self.closed = False

  def fileno(self):
    return -1 if self.closed else 3

  def recvmsg(self, _bufsize, _ancbufsize):
    if not self.packets:
      raise TimeoutError
    return self.packets.pop(0)

  def recvfrom(self, _bufsize):
    if not self.packets:
      raise TimeoutError
    body, _anc, _flags, address = self.packets.pop(0)
    return body, address

  def sendto(self, data, address):
    self.sent.append((data, address))

  def close(self):
    self.closed = True


def pktinfo(ifindex: int) -> list:
  return [(socket.IPPROTO_IP, 8, struct.pack('=I4s4s', ifindex, bytes(4), bytes(4)))]


def test_private_peer_filter():
  assert private_peer('192.168.1.25')
  assert private_peer('10.42.0.2')
  assert private_peer('172.20.1.5')
  assert not private_peer('127.0.0.1')
  assert not private_peer('100.64.0.1')  # CGNAT must not pass RFC1918 filter
  assert not private_peer('8.8.8.8')
  assert not private_peer('::1')


def test_wlan0_pktinfo_rate_limits_and_ack():
  good = (b'{"ok":1}', pktinfo(7), 0, ('192.168.1.20', 50000))
  wrong_if = (b'{"ok":1}', pktinfo(2), 0, ('192.168.1.20', 50000))
  public_ip = (b'{"ok":1}', pktinfo(7), 0, ('8.8.8.8', 50000))
  sock = FakeSock([wrong_if, public_ip, good] + [good] * 25)
  calls = 0

  def auth():
    nonlocal calls
    calls += 1
    return True

  ingress = NavigationIngress('tesnav', authorize=auth, transport=sock, interface_index=7)
  assert ingress.receive() is None  # wrong interface dropped
  assert ingress.receive() is None  # public IP dropped
  assert ingress.receive() == (b'{"ok":1}', '192.168.1.20')
  assert calls == 1  # cached for 1 second

  ingress.ack({'messageType': 'navassist_udp_ack', 'schemaVersion': 3, 'sessionId': 's1', 'sequence': 1})
  assert len(sock.sent) == 1
  with pytest.raises(PermissionError):
    ingress.ack({'messageType': 'navassist_udp_ack', 'schemaVersion': 3, 'sessionId': 's1', 'sequence': 1})

  admitted = sum(1 for _ in range(25) if ingress.receive() is not None)
  assert admitted == 19  # 1 earlier + 19 = 20 per-peer cap in one 1s window


def test_ownership_loss_closes_transport_and_https_url_validation():
  allowed = True
  sock = FakeSock()
  ingress = NavigationIngress('tesnav', authorize=lambda: allowed, transport=sock, interface_index=7)
  for bad_url in ('http://example.com/a', 'https://user:pass@example.com/a', 'https://example.com:8443/a', 'https://example.com/a#frag'):
    with pytest.raises(ValueError):
      ingress.fetch_https(bad_url)
  allowed = False
  ingress._auth_checked_until = time.monotonic() - 2.0
  with pytest.raises(PermissionError):
    ingress.receive()
  assert sock.closed


def test_manifest_compatible_and_ui_ascii():
  from openpilot.tesla import manifest as mf
  root = Path(__file__).resolve().parents[1]
  parsed = mf.parse(root / 'plugin.json')
  ok, reason = mf.compatible(parsed, mf.HOST_CAPS)
  assert ok, reason
  assert not mf.layout_problems(root, 'plugin')
  assert not mf.tile_problems(root / 'ui.py', parsed.use)

  tree = ast.parse((root / 'ui.py').read_text(encoding='utf-8'))
  docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef))
          and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
  non_ascii = [(n.lineno, n.value) for n in ast.walk(tree)
               if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs and not n.value.isascii()]
  assert non_ascii == []


def test_live_packet_and_model_input_adapter_roundtrip():
  import numpy as np
  from ..live_packet import decode_packet, encode_packet
  from ..model_inputs import ModelInputAdapter, NavigationIdentity

  ident = NavigationIdentity('tesnav', 'sess-1', 1)
  pixels = np.full((256, 256), 96, dtype=np.uint8)
  vec = np.zeros((47,), dtype=np.float32)
  vec[15], vec[46] = 1.0, 0.8
  pkt = encode_packet(ident, 1_000_000_000, pixels, vec, generated_ns=1_050_000_000, expires_ns=1_450_000_000)
  map_frame, nav_frame = decode_packet(pkt)
  adapter = ModelInputAdapter({'nav_map': ((1, 1, 256, 256), np.float32), 'navigation': ((1, 47), np.float32)},
                              generation='tesnav-test')
  prepared = adapter.prepare(map_frame, nav_frame, expected_identity=ident, now_ns=1_100_000_000, authorized=True)
  assert prepared.valid and prepared.inputs['nav_map'].min() == 96.0 and prepared.inputs['navigation'][0, 15] == 1.0
  expired = adapter.prepare(map_frame, nav_frame, expected_identity=ident, now_ns=1_500_000_000, authorized=True)
  assert not expired.valid and expired.reset_required
