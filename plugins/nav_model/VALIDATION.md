# 2026-10-30 validation

Device: `comma-4a408d77`, parked and not engaged; active host
`9b1ecdf4c2570a1d3f912dddfae34e262d09f3ac`, USB eGPU `3801:0001`.
Plugin tested under `/dev/shm/nav-model-validation-20261030`, with
`XPILOT_PLUGINS_DIR` pointing there. Production selection was not changed.

| Check | Result |
| --- | --- |
| Pinned official compiler, retargetable model and both warps | exit 0 |
| Official ModelState, 5 recurrent synthetic NV12 frames | exit 0, finite |
| Plugin `tests/device_smoke.py`, 25 recurrent frames | exit 0, finite; absent navigation inputs cleared |
| `tests/lifecycle_e2e.py` | exit 0: manifest/layout/host compatibility, preparation, missing-warp rejection, no tinygrad import in manager, actual runner imports and SIGTERM exit |
| Host `tools/sp_tesla_e2e/store_e2e.py --repo <isolated package snapshot>` | exit 0; installed/discovered nav_model; errors=[] |
| Official `tools/build_index.py` then `--check` on Linux snapshot | exit 0 |

The first synthetic frame took 7.580 s, including JIT work. The first test
navigation transition took 3.270 s, including previously unused queue-reset work;
the synthetic check did not invoke production warmup. Remaining samples ranged
from 50.674 to 91.523 ms. No stable 20 Hz claim is made. Warmup includes clearing
all recurrent queues, but eliminating every transition compilation stall has not
been demonstrated with a real camera stream.

The official compiled model cannot be loaded using the current host tinygrad:
cross-runtime test fails when C source is interpreted as LLVM IR. This establishes
incompatibility of that pairing; it does not isolate the cause of every earlier
GPU failure. The plugin keeps the proven runtime/compiled-asset pairing together.

Not verified: live camera publication through the complete loop, real route/map
identity and coordinate alignment, onroad lifecycle, sustained timing, restart
activation, or driving behavior. Missing live navigation transport is intentional
in 0.1.0, not replaced with fabricated routes. The package is not production
qualified. No firmware, CAN, control limits, network port or host source changed.

Persistent device storage cannot currently accommodate another complete model
asset set. RAM-disk provisioning is temporary and disappears on reboot. All large
original assets and the compiled model remain backed up on the development PC.
No remote push or GitHub CI run was performed for this local package.

## 2026-10-31 failure handling, 0.3.2

Same C3/host base and pinned assets; no model, warp, runtime source, CAN or safety change.

- Healthy numerical checks: 664 real-image fixture runs covering command, desire,
  delay and navigation-validity transitions; four retained camera segments, 2651
  frames with retained scalar/calibration inputs. The replayed MineData packet is
  from a different retained App observation, not the historical route of those videos.
- Four identical-input comparisons between independent and aliased recurrent output
  buffers matched. The zero-calibration probe also stayed finite. None of these
  observations establishes the numerical source of the historical production failure.
- Old capture code: three relevant regressions failed (GPU access after failure,
  empty-directory suppression, premature summary commit). Candidate: five passed.
- Old fatal runner remained in a synthetic stalled atexit finalizer; candidate
  subprocess exited with code 1, preserved the traceback and cleared readiness.
- Real-camera manager E2E with candidate capture/runner: 60 primary frames, induced
  NaN in recurrent state through the actual model/finite-output guard, 60 local
  frames; next run 60 primary frames, SIGSTOP, 60 local frames. No overlapping
  SP/navigation owner. Observed recovery 3.383 s and 9.186 s respectively.
- An earlier long run reached 1500 primary frames before explicit NaN injection;
  its old capture was interrupted and left an empty directory. That test is a
  reproduction of the evidence-loss defect, not a complete passing test.

Bench tests temporarily kept the required big CPU cores online because the real
device remained offroad and screen sleep can otherwise offline them. Original
power-save state was restored. No fake ignition or production message injection.

The historical NaN remains unconfirmed and post-fix driving acceptance is pending.
These are failure-containment/evidence fixes; they must not be described as a
confirmed numerical root-cause fix or seamless failover.
