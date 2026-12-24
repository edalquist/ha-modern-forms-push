"""Lightweight Home Assistant module stubs for fast offline unit tests."""

from __future__ import annotations

import asyncio
import ssl
import sys
import types
from pathlib import Path
from typing import Any, Callable, Generic, TypeVar

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_T = TypeVar("_T")


def _install_ha_stubs() -> None:
    if "homeassistant" in sys.modules:
        return

    ha = types.ModuleType("homeassistant")
    config_entries = types.ModuleType("homeassistant.config_entries")
    const = types.ModuleType("homeassistant.const")
    core = types.ModuleType("homeassistant.core")
    helpers = types.ModuleType("homeassistant.helpers")
    aiohttp_client = types.ModuleType("homeassistant.helpers.aiohttp_client")
    debounce = types.ModuleType("homeassistant.helpers.debounce")
    update_coordinator = types.ModuleType("homeassistant.helpers.update_coordinator")
    util = types.ModuleType("homeassistant.util")
    ssl_mod = types.ModuleType("homeassistant.util.ssl")

    class ConfigEntry(Generic[_T]):
        def __init__(
            self,
            *,
            entry_id: str = "entry-1",
            data: dict[str, Any] | None = None,
            options: dict[str, Any] | None = None,
        ) -> None:
            self.entry_id = entry_id
            self.data = dict(data or {})
            self.options = dict(options or {})
            self.runtime_data: Any = None
            self.reauth_started = False

        def async_start_reauth(self, hass: Any) -> None:
            del hass
            self.reauth_started = True

        def as_dict(self) -> dict[str, Any]:
            return {"entry_id": self.entry_id, "data": dict(self.data), "options": dict(self.options)}

    class FakeConfigEntries:
        def __init__(self) -> None:
            self.updated: list[dict[str, Any]] = []

        def async_update_entry(self, entry: ConfigEntry, *, data: dict[str, Any]) -> None:
            entry.data = dict(data)
            self.updated.append(dict(data))

    class HomeAssistant:
        def __init__(self) -> None:
            self.data: dict[str, Any] = {}
            self.config_entries = FakeConfigEntries()
            self.tasks: list[asyncio.Task[Any]] = []

        def async_create_task(self, coro: Any) -> asyncio.Task[Any]:
            task = asyncio.create_task(coro)
            self.tasks.append(task)
            return task

    def callback(func: Callable[..., Any]) -> Callable[..., Any]:
        return func

    class Debouncer:
        def __init__(
            self,
            hass: Any,
            logger: Any,
            *,
            cooldown: float,
            immediate: bool,
            function: Callable[[], Any],
        ) -> None:
            del hass, logger, immediate
            self.cooldown = cooldown
            self.function = function
            self._task: asyncio.Task[None] | None = None
            self.call_count = 0

        async def async_call(self) -> None:
            self.call_count += 1
            if self._task is not None and not self._task.done():
                self._task.cancel()

            async def _run() -> None:
                await asyncio.sleep(self.cooldown)
                result = self.function()
                if asyncio.iscoroutine(result):
                    await result

            self._task = asyncio.create_task(_run())

        def async_cancel(self) -> None:
            if self._task is not None and not self._task.done():
                self._task.cancel()
                self._task = None

    class UpdateFailed(Exception):
        pass

    class DataUpdateCoordinator(Generic[_T]):
        def __init__(
            self,
            hass: Any,
            logger: Any,
            *,
            config_entry: Any = None,
            name: str = "",
            update_interval: Any = None,
        ) -> None:
            self.hass = hass
            self.logger = logger
            self.config_entry = config_entry
            self.name = name
            self.update_interval = update_interval
            self.data: _T = None  # type: ignore[assignment]
            self.last_update_success = True
            self.listeners: list[Callable[[], None]] = []
            self.refresh_requests = 0
            self.schedule_refresh_calls = 0

        def async_set_updated_data(self, data: _T) -> None:
            self.data = data
            self.last_update_success = True
            self.async_update_listeners()

        def async_update_listeners(self) -> None:
            for listener in list(self.listeners):
                listener()

        async def async_request_refresh(self) -> None:
            self.refresh_requests += 1

        def _schedule_refresh(self) -> None:
            self.schedule_refresh_calls += 1

        async def async_shutdown(self) -> None:
            return None

    config_entries.ConfigEntry = ConfigEntry  # type: ignore[attr-defined]
    const.CONF_HOST = "host"  # type: ignore[attr-defined]
    const.CONF_EMAIL = "email"  # type: ignore[attr-defined]
    const.CONF_MAC = "mac"  # type: ignore[attr-defined]
    core.HomeAssistant = HomeAssistant  # type: ignore[attr-defined]
    core.callback = callback  # type: ignore[attr-defined]
    aiohttp_client.async_get_clientsession = lambda hass: object()  # type: ignore[attr-defined]
    debounce.Debouncer = Debouncer  # type: ignore[attr-defined]
    update_coordinator.DataUpdateCoordinator = DataUpdateCoordinator  # type: ignore[attr-defined]
    update_coordinator.UpdateFailed = UpdateFailed  # type: ignore[attr-defined]
    ssl_mod.get_default_context = lambda: ssl.create_default_context()  # type: ignore[attr-defined]

    # Mark custom_components.modern_forms_push.__init__ absent from direct import
    # so submodule tests don't pull in unrelated HA platform modules.
    cc_mod = types.ModuleType("custom_components")
    cc_mod.__path__ = [str(ROOT / "custom_components")]
    pkg = types.ModuleType("custom_components.modern_forms_push")
    pkg.__path__ = [str(ROOT / "custom_components" / "modern_forms_push")]
    cc_mod.modern_forms_push = pkg  # type: ignore[attr-defined]

    sys.modules.update(
        {
            "homeassistant": ha,
            "homeassistant.config_entries": config_entries,
            "homeassistant.const": const,
            "homeassistant.core": core,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.aiohttp_client": aiohttp_client,
            "homeassistant.helpers.debounce": debounce,
            "homeassistant.helpers.update_coordinator": update_coordinator,
            "homeassistant.util": util,
            "homeassistant.util.ssl": ssl_mod,
            "custom_components": cc_mod,
            "custom_components.modern_forms_push": pkg,
        }
    )


_install_ha_stubs()
