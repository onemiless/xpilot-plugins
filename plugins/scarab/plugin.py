"""Resolve availability once when the manager assembles the model processes."""
from functools import cache
from pathlib import Path
import subprocess
import sys

from openpilot.common.basedir import BASEDIR
from openpilot.tesla.plugin import Plugin
from .scarab_bundle import Scarab

slot = Scarab(Path(BASEDIR) / "openpilot/selfdrive/modeld/models/scarab-v1", "QCOM")
COMMAND = [sys.executable, "-B", str(Path(__file__).with_name("runner.py"))]


@cache
def ready():
  return slot.verified()


def onroad(started, params, CP):
  return started


class ScarabPlugin(Plugin):
  @classmethod
  def prepare_install(cls):
    return ready() and subprocess.run(COMMAND + ["--probe"], cwd=BASEDIR, timeout=24).returncode == 0

  @classmethod
  def role_processes(cls, role, procs):
    if role != "role:perception.model":
      return []
    if not ready():
      return list(procs.values())
    # The registered native worker is the only onroad publisher. Keep the catalog and QCOM cache warmup.
    return [proc for name, proc in procs.items() if name in ("models_manager", "modeld_warmup")]

  @classmethod
  def processes(cls):
    if not ready():
      return []
    from openpilot.system.manager.process import NativeProcess
    launcher = [sys.executable, "-B", str(Path(__file__).with_name("big_first.py"))]
    return [NativeProcess("scarab_modeld", BASEDIR, launcher, onroad)]
