"""Exercise the launcher's contract without loading model binaries or replacing pytest."""
import errno
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock, call

import pytest

from openpilot.tesla import manifest
from .. import big_first, plugin
from ..scarab_bundle import Scarab


ROOT = Path(__file__).resolve().parents[1]
ROLE = "role:perception.model"


def test_manifest_and_host_capability_gate():
  spec = manifest.parse(ROOT / "plugin.json")
  assert not manifest.layout_problems(ROOT)
  assert set(spec.claims) == {ROLE, "process:scarab_modeld"}
  assert spec.params[spec.enable_param]["default"] == "0"
  assert spec.requires["host_api"] == ["run_local_model"]
  assert spec.platform == {"machine": "aarch64", "python": "cpython-312"}
  caps = dict(manifest.HOST_CAPS, native=spec.platform)
  ok, reason = manifest.compatible(spec, caps)
  if "run_local_model" in caps["host_api"]:
    assert ok, reason
  else:
    assert not ok and "run_local_model" in reason


def test_unverified_build_preserves_original_processes(monkeypatch, tmp_path):
  assert not Scarab(tmp_path, "QCOM").verified()
  monkeypatch.setattr(plugin, "ready", lambda: False)
  workers = {"models_manager": object(), "modeld": object()}
  assert plugin.ScarabPlugin.role_processes(ROLE, workers) == list(workers.values())
  assert plugin.ScarabPlugin.processes() == []
  assert not plugin.ScarabPlugin.prepare_install()


def test_single_onroad_worker_and_parked_helpers(monkeypatch):
  monkeypatch.setattr(plugin, "ready", lambda: True)
  workers = {name: object() for name in ("models_manager", "modeld_warmup", "modeld", "modeld_tinygrad")}
  assert plugin.ScarabPlugin.role_processes(ROLE, workers) == [workers["models_manager"], workers["modeld_warmup"]]
  assert plugin.ScarabPlugin.role_processes("unrelated", workers) == []
  proc, = plugin.ScarabPlugin.processes()
  assert proc.name == "scarab_modeld" and Path(proc.cmdline[-1]).name == "big_first.py"
  assert proc.should_run(True, None, None) and not proc.should_run(False, None, None)


@pytest.mark.parametrize("code", [0, 1])
def test_install_probes_in_fresh_interpreter(monkeypatch, code):
  monkeypatch.setattr(plugin, "ready", lambda: True)
  run = Mock(return_value=NS(returncode=code))
  monkeypatch.setattr(plugin.subprocess, "run", run)
  assert plugin.ScarabPlugin.prepare_install() is (code == 0)
  run.assert_called_once_with([sys.executable, "-B", str(ROOT / "runner.py"), "--probe"], cwd=plugin.BASEDIR, timeout=24)


@pytest.fixture
def models(monkeypatch, tmp_path):
  path = tmp_path / "driving.pkl"
  path.write_bytes(b"fixture")
  bundle = NS(models=[NS(artifact=NS(fileName=path.name))])
  state = NS(present=True, cable=False, compiled=False, bundle=bundle, path=path, selected=Mock(), stock=Mock())
  modules = {
    "openpilot.common.hardware.usb": NS(cable_connected=lambda: state.cable),
    "openpilot.common.hardware.hw": NS(Paths=NS(model_root=lambda: str(tmp_path))),
    "openpilot.selfdrive.modeld.helpers": NS(chestnut_present=lambda: state.present, chestnut_compiled=lambda: state.compiled),
    "openpilot.sunnypilot.models.helpers": NS(get_active_bundle=lambda *, chestnut: state.bundle if chestnut else None),
    "openpilot.sunnypilot.modeld_v2": NS(modeld=NS(main=state.selected)),
    "openpilot.selfdrive.modeld": NS(modeld=NS(main=state.stock)),
  }
  for key, value in modules.items():
    monkeypatch.setitem(sys.modules, key, value)
  return state


@pytest.mark.parametrize("present,cable", [(True, False), (False, True), (True, True)])
def test_selected_big_model_including_cold_wake(models, present, cable):
  models.present, models.cable = present, cable
  big_first.run_big()
  models.selected.assert_called_once_with(require_big=True)
  models.stock.assert_not_called()


@pytest.mark.parametrize("missing", ["usb", "file", "models", "bundle"])
def test_unavailable_big_model_returns_to_launcher(models, missing):
  if missing == "usb":
    models.present = False
  elif missing == "file":
    models.path.unlink()
  elif missing == "models":
    models.bundle.models.clear()
  else:
    models.bundle = None
  big_first.run_big()
  models.selected.assert_not_called()
  models.stock.assert_not_called()


def test_default_compiled_model_only_without_selection(models):
  models.bundle, models.compiled = None, True
  big_first.run_big()
  models.stock.assert_called_once_with(require_big=True)
  models.selected.assert_not_called()


@pytest.mark.parametrize("failure", [None, TimeoutError(), RuntimeError("device lost"), TypeError("require_big")])
def test_fallback_restores_environment_flags_and_descriptors(monkeypatch, failure):
  params, log = Mock(), Mock()
  monkeypatch.setitem(sys.modules, "openpilot.common.params", NS(Params=lambda: params))
  monkeypatch.setitem(sys.modules, "openpilot.common.swaglog", NS(cloudlog=log))
  monkeypatch.setenv("COMBINED_MODEL_PKL", "stale")
  monkeypatch.setenv("GMMU", "original")
  monkeypatch.delenv("SCARAB_TEST_VAR", raising=False)

  def launch():
    assert "COMBINED_MODEL_PKL" not in os.environ
    os.environ.update(GMMU="changed", SCARAB_TEST_VAR="temporary")
    if failure:
      raise failure

  def replace(executable, argv):
    assert executable == sys.executable
    assert argv == [sys.executable, "-B", str(ROOT / "runner.py")]
    assert os.environ["GMMU"] == "original"
    assert "SCARAB_TEST_VAR" not in os.environ and "COMBINED_MODEL_PKL" not in os.environ
    assert params.put_bool.call_args_list == [call("ChestnutLoading", False, block=True),
                                             call("ChestnutActive", False, block=True)]
    raise SystemExit(0)

  mark = Mock(side_effect=[OSError(errno.EBADF, "closed"), None])
  monkeypatch.setattr(big_first, "run_big", launch)
  monkeypatch.setattr(big_first, "os", NS(environ=os.environ, listdir=lambda path: ["0", "1", "2", "7", "11"],
                                         set_inheritable=mark, execv=replace))
  with pytest.raises(SystemExit) as result:
    big_first.main()
  assert result.value.code == 0
  assert mark.call_args_list == [call(7, False), call(11, False)]
  assert log.exception.call_count == int(failure is not None)
