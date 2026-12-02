"""Role ownership and manager lifecycle only; no runtime import in manager."""

from openpilot.tesla.plugin import Plugin


def onroad(started, params, CP):
    return started


class NavigationModel(Plugin):
    @classmethod
    def prepare_install(cls):
        from .fallback import supported

        if not supported():
            raise RuntimeError("Host local-stock fallback entry is required")
        from .assets import verify

        verify()
        return True

    @classmethod
    def role_processes(cls, role, procs):
        cls._stock_processes = (
            tuple(procs.values()) if role == "role:perception.model" else ()
        )
        return []

    @classmethod
    def processes(cls):
        from .failover import NavigationProcess

        return [
            NavigationProcess(
                f"{__package__}.runner", getattr(cls, "_stock_processes", ())
            )
        ]
