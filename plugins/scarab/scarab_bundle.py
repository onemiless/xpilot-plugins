"""openpilot v1.0, local trusted builds only. The receipt detects build mixups."""
import base64
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

REVISION = "8773a6b3f7a92479638e2e97829a10d067f61e27"
ONNX = "962396e7909556af6a9c7bfb7ad6db01a8d2c8da0760379eb71efda004cb3548"
TINYGRAD = "9ae5c0bd3d41b172e156ad3298b7be17d9321afe"
RUNTIME = "618e5c14f062396dbe0f66f38a6356282a068ec28ee6e5578411752d3d5679f2"
COMPILER = "93963e7c123496541fb6e49008d8beb0cb98f5d196afbcc560dc0712326f0736"
WARP = "eacb7b3fa89884f13bd4257f8de63af7d83e2a9ed897b1776428f4a57bc9e471"
HELPERS = "65bb91045ce78a29d0e240815629da0f3a04eda03729e8ff2c33b214cf064bd9"
SIZES = ((1344, 760), (1928, 1208))
SLICES = "7f8cc39d0d10ad52454ea0818a793a44606e307db367e8a78c308fa8af9517d6"
CHECKPOINT = "22843c35-4236-4971-bc3b-934fb0cddfc2/40960/b387361f-2abe-4fd3-b341-2f920dcd4aea/1"
STATE = {"state_img_q": ((2, 5, 6, 128, 256), "uint8"), "state_desire_q": ((132, 1, 8), "float32"),
         "state_feat_q": ((128, 1, 512), "float32")}
INPUTS = {**STATE, "new_img": ((2, 6, 128, 256), "uint8"), "desire": ((8,), "float32"),
          "traffic_convention": ((1, 2), "float32"), "action_t": ((1, 2), "float32")}
OUTPUTS = {"next_" + k: v for k, v in STATE.items()} | {"outputs": ((1, 2580), "float32")}


def digest(path):
  with path.open("rb") as f:
    return hashlib.file_digest(f, "sha256").hexdigest()


def runtime_digest(package):
  h = hashlib.sha256()
  for p in sorted(package.rglob("*")):
    if p.is_symlink():
      raise ValueError("unexpected runtime symlink")
    if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
      h.update(p.relative_to(package).as_posix().encode() + b"\0" + bytes.fromhex(digest(p)))
  return h.hexdigest()


@dataclass(frozen=True)
class Scarab:
  root: Path
  target: str
  min_action_speed = 2.5

  @property
  def path(self):
    return self.root / "driving_scarab_v1_tinygrad.pkl"

  @property
  def receipt(self):
    return self.path.with_suffix(".pkl.json")

  def record(self, sha):
    warps = [self.root / f"driving_warp_{w}x{h}_tinygrad.pkl" for w, h in SIZES]
    return dict(revision=REVISION, onnx=ONNX, compiler=COMPILER, target=self.target, sha256=sha,
                tinygrad=TINYGRAD, warps={p.name: digest(p) for p in warps})

  def verified(self):
    try:
      if self.path.is_symlink() or self.receipt.is_symlink() or self.target not in ("QCOM", "METAL"):
        return False
      runtime = self.root / "runtime"
      if self.root.is_symlink() or runtime.is_symlink() or (runtime / "tinygrad").is_symlink():
        return False
      if set(p.name for p in runtime.iterdir()) != {"tinygrad", "LICENSE"} or runtime_digest(runtime / "tinygrad") != RUNTIME:
        return False
      record = json.loads(self.receipt.read_text())
      return record == self.record(digest(self.path))
    except (OSError, ValueError):
      return False

  def load(self, loader):
    if not self.verified():
      raise ValueError("missing or mismatched local Scarab build")
    jits = loader(self.path, False)
    metadata = jits["metadata"]
    props = metadata["metadata"]
    if props["model_checkpoint"] != CHECKPOINT or hashlib.sha256(base64.b64decode(props["output_slices"])).hexdigest() != SLICES:
      raise ValueError("wrong Scarab checkpoint or output layout")
    for group, specs in (("input", INPUTS), ("output", OUTPUTS)):
      expected = {k: (shape, dtype, self.target) for k, (shape, dtype) in specs.items()}
      if jits[group + "_specs"] != expected or metadata[group + "_shapes"] != {k: shape for k, (shape, _) in specs.items()}:
        raise ValueError(f"incompatible Scarab {group} tensors")
    return jits
