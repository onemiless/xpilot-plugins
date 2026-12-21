"""Existing ManagerProcess lifecycle: one publisher, same-trip local fallback.

The role_processes hook supplies the original SP process objects. Complete their
shutdown before taking the role; complete our own shutdown before giving it back.
Only a fresh child imports the pinned navigation runtime or the stock runtime.
"""

import sys
import time

from openpilot.common.swaglog import cloudlog
from openpilot.system.manager.process import NativeProcess


def command(module):
    # The installed xpilot_ext namespace is registered by the existing loader.
    launch = ('import sys; import openpilot.tesla.plugins; '
              'from openpilot.system.manager.process import launcher; '
              'launcher(sys.argv[1], "nav_modeld")')
    return [sys.executable, '-c', launch, module]


class NavigationProcess(NativeProcess):
    START_TIMEOUT = 60.0
    FRAME_TIMEOUT = 1.0

    def __init__(self, module, stock, *, clock=time.monotonic, reader=None):
        super().__init__("nav_modeld", '.', command(module), lambda started, params, CP: started)
        self.module = module
        self.primary_module = module
        self.local_module = module.rsplit(".", 1)[0] + ".fallback"
        self.stock = list(stock)
        self.clock, self.reader = clock, reader
        self.fallback_reason = None
        self.started_at = self.last_output = None

    def _retry_requested(self) -> bool:
        try:
            from openpilot.common.params import Params
            from openpilot.tesla.plugin_params import ParamsView
            params = ParamsView(Params())
            if params.get_bool("ExtNavModelRetry"):
                params.put_bool("ExtNavModelRetry", False, block=True)
                return True
        except Exception:
            pass
        return False

    def _reset(self):
        self.module = self.primary_module
        self.fallback_reason = None
        self.started_at = self.last_output = None
        self.reader = None

    def _fallback(self, reason):
        # ManagerProcess.stop joins and SIGKILLs after its existing bounded grace.
        # Do not start another publisher while the eGPU child still owns IPC/USB.
        super().stop(block=True)
        self.fallback_reason = reason
        self.module = self.local_module
        cloudlog.error("navigation model failed; using local stock model: %s", reason)

    def start(self):
        if self.shutting_down:
            self.stop()
        if self.fallback_reason is not None and self._retry_requested():
            # Settings toggle: clear the latch so the primary model gets one more try
            # without needing a full offroad cycle. Falls back again if it fails.
            self.stop(block=True)
        if self.proc is not None:
            if self.proc.exitcode is not None:
                if self.fallback_reason is None:
                    self._fallback("primary_exited")
                else:
                    super().stop(block=True)
            elif self.fallback_reason is None:
                self.reader.update(0)
                now = self.clock()
                if (
                    self.reader.updated["modelV2"]
                    and self.reader.valid["modelV2"]
                    and self.reader.logMonoTime["modelV2"] >= int(self.started_at * 1e9)
                ):
                    self.last_output = now
                if (
                    self.last_output is None
                    and now - self.started_at > self.START_TIMEOUT
                ):
                    self._fallback("startup_timeout")
                elif (
                    self.last_output is not None
                    and now - self.last_output > self.FRAME_TIMEOUT
                ):
                    self._fallback("output_timeout")
        if self.proc is None:
            for process in self.stock:
                process.stop(block=True)
            if self.reader is None:
                from openpilot.cereal import messaging

                self.reader = messaging.SubMaster(["modelV2"])
            self.started_at, self.last_output = self.clock(), None
            self.cmdline = command(self.module)
            super().start()

    def stop(self, retry=True, block=True, sig=None):
        # ensure_running starts replacements immediately after stop(block=False).
        # This model owner must release its publisher before SP can be started.
        result = super().stop(retry=retry, block=True, sig=sig)
        if self.proc is None:
            self._reset()
        return result
