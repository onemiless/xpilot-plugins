"""Separate interpreter so SP, monitoring and legacy models retain their own tinygrad."""
from pathlib import Path
import sys

from openpilot.common.basedir import BASEDIR
from scarab_bundle import SIZES, Scarab


def main():
  slot = Scarab(Path(BASEDIR) / "openpilot/selfdrive/modeld/models/scarab-v1", "QCOM")
  if not slot.verified() or "tinygrad" in sys.modules:
    raise RuntimeError("incomplete or non-isolated local model")
  sys.path[0] = str(slot.root / "runtime")
  import tinygrad
  if Path(tinygrad.__file__).resolve().parent != (slot.root / "runtime/tinygrad").resolve():
    raise ImportError("wrong inference runtime")
  if sys.argv[1:] == ["--probe"]:
    from openpilot.selfdrive.modeld.modeld import ModelState
    for w, h in SIZES:
      ModelState(w, h, False, local_profile=slot).warmup()
  elif not sys.argv[1:]:
    from openpilot.tesla import host_api, plugins
    cls = next(c for c in plugins.PLUGINS if c.NAME == "scarab")
    host_api.run_local_model(cls, slot)
  else:
    raise ValueError("unexpected runner arguments")


if __name__ == "__main__":
  main()
