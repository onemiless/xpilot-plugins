# TesNav Navigation

Version 0.6.0 combines phone destination/guidance over a self-contained `wlan0`
LAN UDP 4213 receiver (`ingress.py`) with asynchronous MineData online route/map
inputs for the separate `nav_model` plugin. It does not itself steer, change
lanes, send CAN frames or control indicators, and requires zero host-specific
navigation hooks (`requires.hooks` uses only standard `processes`, `long_target`,
`observe_can`, and `publish_state`).

## Security & LAN UDP 4213 boundary (`ingress.py`)

- **Interface & peer filtering**: Admits IPv4 UDP datagrams on port 4213 only when
  Linux `IP_PKTINFO` identifies `wlan0` as the incoming interface and the source
  address is RFC1918 (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`); CGNAT
  (`100.64.0.0/10`), loopback and cellular/WAN interfaces are dropped. Interface
  index and active `source:navigation` ownership (`plugins.owner`) are rechecked
  once per second; losing ownership immediately closes the socket.
- **Rate & size caps**: Datagrams are capped at 8192 bytes, 100 packets/s total,
  and 20 packets/s per peer. Outgoing v3 acknowledgements (`<= 2048` bytes) reply
  at most once within 0.5 s to the latest admitted peer.
- **Authentication & pairing model**: Private IP and `wlan0` interface filtering
  are not cryptographic phone authentication. Use a trusted Wi-Fi/hotspot LAN.
  New peers or foreign sessions can pair only while parked (`host_api.parked`);
  strict session ID, monotonic sequence, freshness and replay checkpoints (metadata
  only, never coordinates) are persisted under `host_api.data_dir(TesNav)`.
- **Bounded HTTPS fetch**: `ingress.fetch_https()` performs stdlib `urllib.request`
  GETs on HTTPS port 443 (`<= 2 MiB`, 15 s timeout, no embedded credentials or URL
  fragments) on a background worker thread, masking credential-bearing URLs on error.

## Live route, map & `navigation.model.v1` publication

- `ExtMineDataKey` holds the optional MineData route key; `MapboxPublicKey` (when
  present in `Params`) supplies optional Mapbox Streets v8 vector road context.
- GCJ-02 responses are converted to WGS84 locally; `msg:navigation.model.v1`
  carries `version`, `session`, `revision`, `source_ns`, lossless zlib/base64
  256x256 grayscale map pixels and the 47-element maneuver vector (`<= 16 KiB`),
  expiring under the 500 ms fix budget.
- Read-only OEM CAN observations (`observe_can` / `publish_state`) publish
  `msg:navigation.vehicle.v1` at 10 Hz (`valid_for_ms=250`) and forward bounded
  `vehicleTelemetry` in UDP acknowledgements without opening a raw CAN reader in
  `tesnavd`.
- `tesnavd` publishes `navInstruction` and `navRoute`, clearing both when data
  expires or the process exits. UI strings in `ui.py` are pure ASCII wrapped in
  `tr(...)` for localization.

## Optional turn slowdown

`ExtTesNavSlowdown` defaults off. When enabled on Tesla openpilot longitudinal
control, `long_target` only proposes a lower cruise speed ceiling within 2 km of
an active turn (`sqrt(turn_speed^2 + 2*1.2*max(distance-10, 0))`); stock lead
following, MPC, collision checks and Panda limits remain authoritative, and user
override or route/authority loss latches slowdown off until offroad.

## Verification scope

Run `pytest plugins/tesnav` and `python3 plugins/tesnav/tests/receiver_e2e.py`
(isolated Linux UDP -> admission -> ACK -> cereal -> expiry/rebind), followed by
`tools/build_index.py --check` and `store_e2e.py`. Host/CI and parked C3 process
checks do not substitute for live phone interoperability or on-road validation.
