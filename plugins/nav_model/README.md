# Navigation Model (experimental 0.3.3)

Owns the existing `role:perception.model` and manager process `nav_modeld`.
No listener, new port, routing service or model-manager modification.
Default off. Switching is parked-only and takes effect on the next process start.

Consumes TesNav `navigation.model.v1` packets through the existing pluginMsg
broker. Missing, expired or unauthorized inputs become zero; route/validity
changes reset navigation feature queues. Requires TesNav installed and enabled.
Network/rendering never block inference.

Packets contain a bounded lossless 256x256 map, complete-route 47-vector, session,
revision and original fix time. The consumer checks 500 ms map age independently.
This remains experimental: the reused frozen MineData style is a road-style
subset, not proven equivalent to every training-renderer bridge/tunnel/dash rule.

## Matched assets

- Official openpilot nav branch: `afbf2e547e9319e2eb9f515e1e4330af63705cec`.
- tinygrad: `d3f09c9bbd542fbfbe68c8569a1173550c408969`.
- ONNX SHA256: `1d18c42ea4cd95c8bffab4635844b78b8e2d4e25b9de44a9c5ac2e0961371a2e`.
- Compiled model and both camera warps are pinned in `assets.py`.
- Third-party source files are individually pinned in `runtime_files.json`.

The 20 MiB store limit excludes the approximately 815 MB model. A developer must
provision the matched assets offline in `<INSTALL_DIR>/.data/nav_model`; the plugin
does not download or execute remotely fetched code. The fixed runtime is imported
only in its managed child, never manager/UI. No host runtime/model is overwritten.
`prepare_install` checks all assets before activation. Missing or changed assets
reject preparation. Allow at least 1 GB additional persistent storage; temporary
RAM-disk validation does not survive reboot and is not a persistent deployment.

On the target ARM64/Python 3.12 environment:

```sh
python build_native.py --runtime /path/official-tinygrad.tar.gz \
  --model /path/official-nav-retargetable.pkl --warps /path/official-models
```

To rebuild instead, pass `--compile-onnx /path/big_driving_supercombo.onnx` with the
same runtime archive. Uses the pinned upstream compiler, `USB+AMD:LLVM`, 100 W
configured cap, out-of-band storage, retargetable exports and three benchmark
runs. Requires the device's Clang/LLVM and eGPU. A changed binary hash requires
review and a new package version; the script never silently accepts different assets.

## Runtime and failure behavior

The loop preserves the host model message publication and SP lane-change helpers,
including `modelDataV2SP`. Model inference failures exit the primary worker. The
existing manager lifecycle stops it and starts a fresh local-stock worker, latched
for the remainder of that run. Recovery has an output gap; the original stale-model
and communication checks apply. No CAN sender or new engagement mechanism is provided.

Stopping the manager process stops its status thread and removes status.json.
Assets are explicit persistent cache: uninstall leaves `.data/nav_model` for
reinstallation; they run no process. Upgrades must preserve/review the asset lock.

`tests/device_smoke.py` checks 25 recurrent synthetic frames, finite parsed output,
navigation input removal, and the real pinned artifact/runtime on parked hardware.
It creates no IPC publisher. This does not establish camera, onroad, sustained
20 Hz, real maps or driving qualification. Do not describe installation as such.

0.2.2 samples envelope freshness after socket drain, preventing a concurrent
new arrival from being rejected against an earlier clock. Original fix TTL remains unchanged.

The first nonfinite output saves bounded CPU-owned inputs and raw output locally
in `first-nonfinite`. It never reads GPU state after a failed execution: those reads
can stall and prevent fallback or evidence capture. `failure.json` records small
input/finite-value metadata first; `summary.json` commits only after the larger
snapshot exists. An interrupted snapshot can be retried, and the first complete
capture remains unchanged. No capture runs on successful frames. Previous recurrent
GPU state is not included, so this evidence alone may not permit exact recurrence replay.


### 0.3.0 model ownership and fallback

Uses existing `role_processes()` / `processes()` ManagerProcess APIs only.
The manager-owned NativeProcess execs a fresh Python interpreter; pinned tinygrad
never enters manager or the stock fallback. Before takeover it joins the supplied
SP process objects. On disable/offroad it finishes its own bounded shutdown before
SP can restart. There is exactly one model publisher at a time.

A crash, 60-second first-output timeout, or one second without valid model output
latches local fallback for the rest of this run. The existing host
`run_with_model_source(None)` entry forces the installed local stock model even
when the eGPU remains connected. It publishes all four original model messages.
No onroad-cycle request, CarParams rewrite, new port, host API, or safety override
is involved. Fallback runs in a fresh process after the old GPU owner is joined
(or killed after the existing five-second stop grace). If the local runner fails,
only the local runner is retried; the navigation/GPU runner stays latched off.
Stopping the process at the trip boundary or disabling the plugin resets the latch.

There is an output gap during failure recovery. Existing stale-model/no-entry and
disengagement checks remain active; no previous prediction is kept valid. C3 static
real-camera fault injection recovered in about 3.1 seconds after process death and
9.2 seconds after SIGSTOP (including forced teardown). These are observed samples,
not a worst-case bound or road qualification. Real CAN/GPS production and road
validation remain separate.


0.3.1 starts the installed package through the existing plugin loader and manager
`launcher()` in the fresh interpreter. The dynamic `xpilot_ext` namespace must be
registered before importing the worker; direct `python -m xpilot_ext...` is not a
valid store-package entry. No new host interface is used.

0.3.2 prevents post-failure GPU reads from blocking the existing nonfinite-output
guard, retries incomplete evidence writes, and exits a failed worker after logging
and readiness cleanup without running GPU USB finalizers. The numerical origin of the earlier
production NaN remains unconfirmed; capture reliability and automatic local fallback
are separate claims from a numerical root-cause fix.
