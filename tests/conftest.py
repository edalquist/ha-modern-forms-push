"""High-fidelity offline Home Assistant stubs for modern_forms_push unit tests."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timezone
from enum import StrEnum
import ssl
import sys
import types
from pathlib import Path
from typing import Any, Generic, TypeVar

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_T = TypeVar("_T")


def _install_ha_stubs() -> None:
    if "homeassistant" in sys.modules:
        return

    # --- probatio stub (HA 2026.x schema library) ---
    probatio = types.ModuleType("probatio")

    class _Marker:
        def __init__(self, key: Any, default: Any = None) -> None:
            self.schema = key
            self.default = default

        def __hash__(self) -> int:
            return hash(self.schema)

        def __eq__(self, other: object) -> bool:
            if isinstance(other, _Marker):
                return self.schema == other.schema
            return self.schema == other

    class Required(_Marker):
        pass

    class Optional(_Marker):
        pass

    class Schema:
        def __init__(self, schema: dict[Any, Any]) -> None:
            self.schema = schema

        def __call__(self, value: Any) -> Any:
            return value

    class All:
        def __init__(self, *validators: Any) -> None:
            self.validators = validators

    class Coerce:
        def __init__(self, typ: type) -> None:
            self.typ = typ

    class Range:
        def __init__(self, *, min: Any = None, max: Any = None) -> None:
            self.min = min
            self.max = max

    probatio.Schema = Schema  # type: ignore[attr-defined]
    probatio.Required = Required  # type: ignore[attr-defined]
    probatio.Optional = Optional  # type: ignore[attr-defined]
    probatio.All = All  # type: ignore[attr-defined]
    probatio.Coerce = Coerce  # type: ignore[attr-defined]
    probatio.Range = Range  # type: ignore[attr-defined]

    # --- zeroconf stub ---
    zeroconf_mod = types.ModuleType("zeroconf")
    zeroconf_asyncio = types.ModuleType("zeroconf.asyncio")

    class IPVersion(StrEnum):
        V4Only = "v4"
        V6Only = "v6"
        All = "all"

    class ServiceStateChange(StrEnum):
        Added = "added"
        Updated = "updated"
        Removed = "removed"

    class AsyncServiceBrowser:
        def __init__(self, zc: Any, service_type: str, handlers: list[Any]) -> None:
            self.zc = zc
            self.service_type = service_type
            self.handlers = handlers

        async def async_cancel(self) -> None:
            return None

    class AsyncServiceInfo:
        def __init__(self, service_type: str, name: str) -> None:
            self.service_type = service_type
            self.name = name
            self.properties: dict[Any, Any] = {}

        async def async_request(self, zc: Any, timeout: int) -> bool:
            del zc, timeout
            return False

        def parsed_addresses(self, version: IPVersion = IPVersion.V4Only) -> list[str]:
            del version
            return []

    zeroconf_mod.IPVersion = IPVersion  # type: ignore[attr-defined]
    zeroconf_mod.ServiceStateChange = ServiceStateChange  # type: ignore[attr-defined]
    zeroconf_asyncio.AsyncServiceBrowser = AsyncServiceBrowser  # type: ignore[attr-defined]
    zeroconf_asyncio.AsyncServiceInfo = AsyncServiceInfo  # type: ignore[attr-defined]

    # --- homeassistant core & component modules ---
    ha = types.ModuleType("homeassistant")
    components = types.ModuleType("homeassistant.components")
    comp_binary_sensor = types.ModuleType("homeassistant.components.binary_sensor")
    comp_button = types.ModuleType("homeassistant.components.button")
    comp_diagnostics = types.ModuleType("homeassistant.components.diagnostics")
    comp_fan = types.ModuleType("homeassistant.components.fan")
    comp_light = types.ModuleType("homeassistant.components.light")
    comp_number = types.ModuleType("homeassistant.components.number")
    comp_sensor = types.ModuleType("homeassistant.components.sensor")
    comp_switch = types.ModuleType("homeassistant.components.switch")
    comp_update = types.ModuleType("homeassistant.components.update")
    comp_zeroconf = types.ModuleType("homeassistant.components.zeroconf")
    config_entries = types.ModuleType("homeassistant.config_entries")
    const = types.ModuleType("homeassistant.const")
    core = types.ModuleType("homeassistant.core")
    exceptions = types.ModuleType("homeassistant.exceptions")
    helpers = types.ModuleType("homeassistant.helpers")
    aiohttp_client = types.ModuleType("homeassistant.helpers.aiohttp_client")
    config_validation = types.ModuleType("homeassistant.helpers.config_validation")
    debounce = types.ModuleType("homeassistant.helpers.debounce")
    device_registry = types.ModuleType("homeassistant.helpers.device_registry")
    entity_platform = types.ModuleType("homeassistant.helpers.entity_platform")
    service_helper = types.ModuleType("homeassistant.helpers.service")
    service_info = types.ModuleType("homeassistant.helpers.service_info")
    service_info_zc = types.ModuleType("homeassistant.helpers.service_info.zeroconf")
    typing_helper = types.ModuleType("homeassistant.helpers.typing")
    update_coordinator = types.ModuleType("homeassistant.helpers.update_coordinator")
    util = types.ModuleType("homeassistant.util")
    dt_util = types.ModuleType("homeassistant.util.dt")
    pct_util = types.ModuleType("homeassistant.util.percentage")
    scaling_util = types.ModuleType("homeassistant.util.scaling")
    ssl_mod = types.ModuleType("homeassistant.util.ssl")

    # Exceptions
    class HomeAssistantError(Exception):
        def __init__(
            self,
            *args: Any,
            translation_domain: str | None = None,
            translation_key: str | None = None,
            translation_placeholders: dict[str, Any] | None = None,
        ) -> None:
            super().__init__(*args or (translation_key or "",))
            self.translation_domain = translation_domain
            self.translation_key = translation_key
            self.translation_placeholders = translation_placeholders

    class ServiceValidationError(HomeAssistantError):
        pass

    class ConfigEntryError(HomeAssistantError):
        pass

    class ConfigEntryNotReady(HomeAssistantError):
        pass

    class ConfigEntryAuthFailed(HomeAssistantError):
        pass

    exceptions.HomeAssistantError = HomeAssistantError  # type: ignore[attr-defined]
    exceptions.ServiceValidationError = ServiceValidationError  # type: ignore[attr-defined]
    exceptions.ConfigEntryError = ConfigEntryError  # type: ignore[attr-defined]
    exceptions.ConfigEntryNotReady = ConfigEntryNotReady  # type: ignore[attr-defined]
    exceptions.ConfigEntryAuthFailed = ConfigEntryAuthFailed  # type: ignore[attr-defined]

    # Constants
    class Platform(StrEnum):
        BINARY_SENSOR = "binary_sensor"
        BUTTON = "button"
        FAN = "fan"
        LIGHT = "light"
        NUMBER = "number"
        SENSOR = "sensor"
        SWITCH = "switch"
        UPDATE = "update"

    class EntityCategory(StrEnum):
        CONFIG = "config"
        DIAGNOSTIC = "diagnostic"

    const.Platform = Platform  # type: ignore[attr-defined]
    const.EntityCategory = EntityCategory  # type: ignore[attr-defined]
    const.EVENT_HOMEASSISTANT_STOP = "homeassistant_stop"  # type: ignore[attr-defined]
    const.CONF_HOST = "host"  # type: ignore[attr-defined]
    const.CONF_EMAIL = "email"  # type: ignore[attr-defined]
    const.CONF_MAC = "mac"  # type: ignore[attr-defined]
    const.CONF_PASSWORD = "password"  # type: ignore[attr-defined]
    const.PERCENTAGE = "%"  # type: ignore[attr-defined]
    const.SIGNAL_STRENGTH_DECIBELS_MILLIWATT = "dBm"  # type: ignore[attr-defined]

    # ConfigEntry / FakeConfigEntries / HomeAssistant
    class ConfigEntry(Generic[_T]):
        def __init__(
            self,
            *,
            entry_id: str = "entry-1",
            title: str = "Modern Forms (user@example.com)",
            unique_id: str | None = "user@example.com",
            data: dict[str, Any] | None = None,
            options: dict[str, Any] | None = None,
        ) -> None:
            self.entry_id = entry_id
            self.title = title
            self.unique_id = unique_id
            self.data = dict(data or {})
            self.options = dict(options or {})
            self.runtime_data: Any = None
            self.reauth_started = False
            self.update_listeners: list[Callable[[Any, Any], Any]] = []
            self.on_unload_callbacks: list[Callable[[], Any]] = []

        def add_update_listener(
            self, listener: Callable[[Any, Any], Any]
        ) -> Callable[[], None]:
            self.update_listeners.append(listener)

            def _unsub() -> None:
                try:
                    self.update_listeners.remove(listener)
                except ValueError:
                    pass

            return _unsub

        def async_on_unload(self, func: Callable[[], Any]) -> None:
            self.on_unload_callbacks.append(func)

        def async_start_reauth(self, hass: Any) -> None:
            del hass
            self.reauth_started = True

        def async_create_background_task(
            self,
            hass: Any,
            target: Any,
            name: str | None = None,
            eager_start: bool = False,
        ) -> asyncio.Task[Any]:
            del eager_start
            task = asyncio.create_task(target, name=name)
            hass.background_tasks.append(task)
            return task

        def as_dict(self) -> dict[str, Any]:
            return {
                "entry_id": self.entry_id,
                "title": self.title,
                "unique_id": self.unique_id,
                "data": dict(self.data),
                "options": dict(self.options),
            }

    class FakeConfigEntries:
        def __init__(self, hass: Any) -> None:
            self._hass = hass
            self.updated: list[dict[str, Any]] = []
            self.reloaded: list[str] = []
            self.forwarded: list[tuple[str, list[Any]]] = []
            self.unloaded: list[tuple[str, list[Any]]] = []
            self.forward_error: Exception | None = None
            self.unload_error: Exception | None = None

        def async_update_entry(
            self,
            entry: ConfigEntry,
            *,
            data: dict[str, Any] | None = None,
            options: dict[str, Any] | None = None,
        ) -> bool:
            changed = False
            if data is not None and dict(data) != entry.data:
                entry.data = dict(data)
                self.updated.append(dict(data))
                changed = True
            if options is not None and dict(options) != entry.options:
                entry.options = dict(options)
                changed = True
            if changed:
                for listener in list(entry.update_listeners):
                    res = listener(self._hass, entry)
                    if asyncio.iscoroutine(res):
                        self._hass.async_create_task(res)
            return changed

        async def async_reload(self, entry_id: str) -> bool:
            self.reloaded.append(entry_id)
            return True

        def async_schedule_reload(self, entry_id: str) -> None:
            self._hass.async_create_task(self.async_reload(entry_id))

        async def async_forward_entry_setups(
            self, entry: ConfigEntry, platforms: list[Any]
        ) -> None:
            if self.forward_error is not None:
                raise self.forward_error
            self.forwarded.append((entry.entry_id, list(platforms)))

        async def async_unload_platforms_or_raise(
            self, entry: ConfigEntry, platforms: list[Any]
        ) -> None:
            if self.unload_error is not None:
                raise self.unload_error
            self.unloaded.append((entry.entry_id, list(platforms)))
            return None  # Explicitly matches HA Core's -> None return

    class FakeBus:
        def __init__(self) -> None:
            self.listeners: list[tuple[str, Callable[..., Any]]] = []

        def async_listen_once(
            self, event_type: str, listener: Callable[..., Any]
        ) -> Callable[[], None]:
            item = (event_type, listener)
            self.listeners.append(item)

            def _unsub() -> None:
                try:
                    self.listeners.remove(item)
                except ValueError:
                    pass

            return _unsub

    class HomeAssistant:
        def __init__(self) -> None:
            self.data: dict[str, Any] = {}
            self.bus = FakeBus()
            self.config_entries = FakeConfigEntries(self)
            self.tasks: list[asyncio.Task[Any]] = []
            self.background_tasks: list[asyncio.Task[Any]] = []
            self.registered_services: list[dict[str, Any]] = []

        def async_create_task(self, coro: Any) -> asyncio.Task[Any]:
            task = asyncio.create_task(coro)
            self.tasks.append(task)
            return task

    class Event:
        pass

    def callback(func: Callable[..., Any]) -> Callable[..., Any]:
        return func

    core.HomeAssistant = HomeAssistant  # type: ignore[attr-defined]
    core.Event = Event  # type: ignore[attr-defined]
    core.callback = callback  # type: ignore[attr-defined]

    # ConfigFlow & OptionsFlow
    class AbortFlow(Exception):
        def __init__(self, reason: str) -> None:
            super().__init__(reason)
            self.reason = reason

    class ConfigFlow:
        def __init_subclass__(cls, *, domain: str | None = None, **kwargs: Any) -> None:
            super().__init_subclass__(**kwargs)
            cls.DOMAIN = domain

        hass: HomeAssistant
        unique_id: str | None = None
        _entries: list[ConfigEntry] = []
        _reauth_entry_obj: ConfigEntry | None = None
        _reconfigure_entry_obj: ConfigEntry | None = None

        async def async_set_unique_id(self, unique_id: str | None) -> None:
            self.unique_id = unique_id

        def _abort_if_unique_id_configured(self) -> None:
            for entry in self._async_current_entries():
                if entry.unique_id == self.unique_id:
                    raise AbortFlow("already_configured")

        def _async_current_entries(self) -> list[ConfigEntry]:
            return list(self._entries)

        def _get_reauth_entry(self) -> ConfigEntry:
            assert self._reauth_entry_obj is not None
            return self._reauth_entry_obj

        def _get_reconfigure_entry(self) -> ConfigEntry:
            assert self._reconfigure_entry_obj is not None
            return self._reconfigure_entry_obj

        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema: Any = None,
            errors: dict[str, str] | None = None,
            description_placeholders: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors or {},
                "description_placeholders": description_placeholders or {},
            }

        def async_create_entry(
            self, *, title: str, data: dict[str, Any]
        ) -> dict[str, Any]:
            return {"type": "create_entry", "title": title, "data": data}

        def async_abort(self, *, reason: str) -> dict[str, Any]:
            return {"type": "abort", "reason": reason}

        def async_update_reload_and_abort(
            self,
            entry: ConfigEntry,
            *,
            data_updates: dict[str, Any] | None = None,
            reason: str = "reauth_successful",
        ) -> dict[str, Any]:
            new_data = dict(entry.data)
            if data_updates:
                new_data.update(data_updates)
            self.hass.config_entries.async_update_entry(entry, data=new_data)
            self.hass.async_create_task(
                self.hass.config_entries.async_reload(entry.entry_id)
            )
            return {"type": "abort", "reason": reason}

    class OptionsFlow:
        hass: HomeAssistant
        config_entry: ConfigEntry

        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema: Any = None,
            errors: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors or {},
            }

        def async_create_entry(
            self, *, title: str, data: dict[str, Any]
        ) -> dict[str, Any]:
            # Mimic HA OptionsFlowManager updating entry.options on create_entry
            if hasattr(self, "hass") and hasattr(self, "config_entry"):
                self.hass.config_entries.async_update_entry(
                    self.config_entry, options=dict(data)
                )
            return {"type": "create_entry", "title": title, "data": data}

    config_entries.ConfigEntry = ConfigEntry  # type: ignore[attr-defined]
    config_entries.ConfigFlow = ConfigFlow  # type: ignore[attr-defined]
    config_entries.ConfigFlowResult = dict[str, Any]  # type: ignore[attr-defined]
    config_entries.OptionsFlow = OptionsFlow  # type: ignore[attr-defined]
    config_entries.AbortFlow = AbortFlow  # type: ignore[attr-defined]

    # Diagnostics (accurate recursive redaction)
    REDACTED = "**REDACTED**"

    def async_redact_data(data: Any, to_redact: Iterable[Any]) -> Any:
        to_redact_set = set(to_redact)
        if isinstance(data, Mapping):
            return {
                k: REDACTED if k in to_redact_set else async_redact_data(v, to_redact_set)
                for k, v in data.items()
            }
        if isinstance(data, list):
            return [async_redact_data(item, to_redact_set) for item in data]
        return data

    comp_diagnostics.REDACTED = REDACTED  # type: ignore[attr-defined]
    comp_diagnostics.async_redact_data = async_redact_data  # type: ignore[attr-defined]

    # Entity bases & platform enums
    class _BaseEntity:
        _attr_has_entity_name: bool = False
        _attr_unique_id: str | None = None
        _attr_name: str | None = None
        _attr_translation_key: str | None = None
        _attr_device_info: Any = None
        _attr_entity_registry_enabled_default: bool = True

        def async_on_remove(self, func: Callable[[], None]) -> None:
            if not hasattr(self, "_on_remove"):
                self._on_remove: list[Callable[[], None]] = []
            self._on_remove.append(func)

        async def async_added_to_hass(self) -> None:
            return None

        def async_write_ha_state(self) -> None:
            return None

    class BinarySensorDeviceClass(StrEnum):
        CONNECTIVITY = "connectivity"

    class BinarySensorEntity(_BaseEntity):
        pass

    comp_binary_sensor.BinarySensorDeviceClass = BinarySensorDeviceClass  # type: ignore[attr-defined]
    comp_binary_sensor.BinarySensorEntity = BinarySensorEntity  # type: ignore[attr-defined]

    class ButtonDeviceClass(StrEnum):
        RESTART = "restart"

    class ButtonEntity(_BaseEntity):
        pass

    comp_button.ButtonDeviceClass = ButtonDeviceClass  # type: ignore[attr-defined]
    comp_button.ButtonEntity = ButtonEntity  # type: ignore[attr-defined]

    class FanEntityFeature:
        SET_SPEED = 1
        OSCILLATE = 2
        DIRECTION = 4
        PRESET_MODE = 8
        TURN_OFF = 16
        TURN_ON = 32

    class FanEntity(_BaseEntity):
        _attr_preset_modes: list[str] | None = None

        @property
        def preset_modes(self) -> list[str] | None:
            return self._attr_preset_modes

    comp_fan.DOMAIN = "fan"  # type: ignore[attr-defined]
    comp_fan.FanEntity = FanEntity  # type: ignore[attr-defined]
    comp_fan.FanEntityFeature = FanEntityFeature  # type: ignore[attr-defined]

    class ColorMode(StrEnum):
        BRIGHTNESS = "brightness"
        COLOR_TEMP = "color_temp"

    class LightEntity(_BaseEntity):
        pass

    comp_light.DOMAIN = "light"  # type: ignore[attr-defined]
    comp_light.ATTR_BRIGHTNESS = "brightness"  # type: ignore[attr-defined]
    comp_light.ATTR_COLOR_TEMP_KELVIN = "color_temp_kelvin"  # type: ignore[attr-defined]
    comp_light.ColorMode = ColorMode  # type: ignore[attr-defined]
    comp_light.LightEntity = LightEntity  # type: ignore[attr-defined]

    class NumberEntity(_BaseEntity):
        pass

    comp_number.NumberEntity = NumberEntity  # type: ignore[attr-defined]

    class SensorDeviceClass(StrEnum):
        TIMESTAMP = "timestamp"
        SIGNAL_STRENGTH = "signal_strength"

    class SensorStateClass(StrEnum):
        MEASUREMENT = "measurement"

    class SensorEntity(_BaseEntity):
        pass

    comp_sensor.SensorDeviceClass = SensorDeviceClass  # type: ignore[attr-defined]
    comp_sensor.SensorStateClass = SensorStateClass  # type: ignore[attr-defined]
    comp_sensor.SensorEntity = SensorEntity  # type: ignore[attr-defined]

    class SwitchEntity(_BaseEntity):
        pass

    comp_switch.SwitchEntity = SwitchEntity  # type: ignore[attr-defined]

    class UpdateDeviceClass(StrEnum):
        FIRMWARE = "firmware"

    class UpdateEntityFeature:
        def __init__(self, value: int = 0) -> None:
            self.value = value

        INSTALL = 1
        SPECIFIC_VERSION = 2
        PROGRESS = 4

    class UpdateEntity(_BaseEntity):
        pass

    comp_update.UpdateDeviceClass = UpdateDeviceClass  # type: ignore[attr-defined]
    comp_update.UpdateEntityFeature = UpdateEntityFeature  # type: ignore[attr-defined]
    comp_update.UpdateEntity = UpdateEntity  # type: ignore[attr-defined]

    async def _default_async_get_zc(hass: Any) -> Any:
        del hass
        raise RuntimeError("Zeroconf not configured in test")

    comp_zeroconf.async_get_async_instance = _default_async_get_zc  # type: ignore[attr-defined]

    # Helpers
    class DeviceEntryType(StrEnum):
        SERVICE = "service"

    class DeviceEntry:
        def __init__(self, device_id: str, **kwargs: Any) -> None:
            self.id = device_id
            self.kwargs = kwargs

    class FakeDeviceRegistry:
        def __init__(self) -> None:
            self.devices: dict[str, DeviceEntry] = {}
            self._counter = 0

        def async_get_or_create(self, **kwargs: Any) -> DeviceEntry:
            if "via_device" in kwargs:
                raise DeprecationWarning("via_device is deprecated; use via_device_id")
            identifiers = frozenset(kwargs.get("identifiers") or ())
            for existing in self.devices.values():
                if frozenset(existing.kwargs.get("identifiers") or ()) == identifiers:
                    return existing
            self._counter += 1
            device_id = f"dev-{self._counter}"
            entry = DeviceEntry(device_id, **kwargs)
            self.devices[device_id] = entry
            return entry

    def _async_get_device_registry(hass: Any) -> FakeDeviceRegistry:
        if not hasattr(hass, "_device_registry"):
            hass._device_registry = FakeDeviceRegistry()
        return hass._device_registry

    class DeviceInfo(dict):
        pass

    device_registry.CONNECTION_NETWORK_MAC = "mac"  # type: ignore[attr-defined]
    device_registry.DeviceEntryType = DeviceEntryType  # type: ignore[attr-defined]
    device_registry.DeviceInfo = DeviceInfo  # type: ignore[attr-defined]
    device_registry.async_get = _async_get_device_registry  # type: ignore[attr-defined]
    config_validation.config_entry_only_config_schema = lambda domain: domain  # type: ignore[attr-defined]
    entity_platform.AddConfigEntryEntitiesCallback = Callable[..., Any]  # type: ignore[attr-defined]
    typing_helper.ConfigType = dict[str, Any]  # type: ignore[attr-defined]
    typing_helper.StateType = Any  # type: ignore[attr-defined]

    def _register_platform_entity_service(
        hass: Any,
        domain: str,
        service_name: str,
        *,
        entity_domain: str,
        schema: Any,
        func: str,
    ) -> None:
        hass.registered_services.append(
            {
                "domain": domain,
                "service": str(service_name),
                "entity_domain": entity_domain,
                "schema": schema,
                "func": func,
            }
        )

    service_helper.async_register_platform_entity_service = _register_platform_entity_service  # type: ignore[attr-defined]

    class ZeroconfServiceInfo:
        def __init__(
            self,
            *,
            host: str,
            name: str,
            properties: dict[str, Any] | None = None,
        ) -> None:
            self.host = host
            self.name = name
            self.properties = properties or {}

    service_info_zc.ZeroconfServiceInfo = ZeroconfServiceInfo  # type: ignore[attr-defined]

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

        async def async_config_entry_first_refresh(self) -> None:
            try:
                self.data = await self._async_update_data()
                self.last_update_success = True
            except UpdateFailed as err:
                self.last_update_success = False
                raise ConfigEntryNotReady(str(err)) from err

        async def _async_update_data(self) -> _T:
            raise NotImplementedError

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

    class CoordinatorEntity(Generic[_T], _BaseEntity):
        def __init__(self, coordinator: _T) -> None:
            self.coordinator = coordinator

        @property
        def available(self) -> bool:
            return bool(getattr(self.coordinator, "last_update_success", True))

    aiohttp_client.async_get_clientsession = lambda hass: object()  # type: ignore[attr-defined]
    debounce.Debouncer = Debouncer  # type: ignore[attr-defined]
    update_coordinator.DataUpdateCoordinator = DataUpdateCoordinator  # type: ignore[attr-defined]
    update_coordinator.CoordinatorEntity = CoordinatorEntity  # type: ignore[attr-defined]
    update_coordinator.UpdateFailed = UpdateFailed  # type: ignore[attr-defined]

    # Util modules (exact HA scaling / percentage / dt math)
    dt_util.utcnow = lambda: datetime.now(timezone.utc)  # type: ignore[attr-defined]
    dt_util.utc_from_timestamp = lambda ts: datetime.fromtimestamp(ts, tz=timezone.utc)  # type: ignore[attr-defined]

    def int_states_in_range(low_high_range: tuple[float, float]) -> int:
        return int(low_high_range[1] - low_high_range[0] + 1)

    def scale_to_ranged_value(
        source_range: tuple[float, float],
        target_range: tuple[float, float],
        value: float,
    ) -> float:
        source_offset = source_range[0] - 1
        target_offset = target_range[0] - 1
        return (
            (value - source_offset)
            * (target_range[1] - target_offset)
            / (source_range[1] - source_offset)
            + target_offset
        )

    def scale_ranged_value_to_int_range(
        source_range: tuple[float, float],
        target_range: tuple[float, float],
        value: float,
    ) -> int:
        return round(scale_to_ranged_value(source_range, target_range, value))

    def percentage_to_ranged_value(
        low_high_range: tuple[float, float], percentage: int
    ) -> float:
        return scale_to_ranged_value((1, 100), low_high_range, percentage)

    def ranged_value_to_percentage(
        low_high_range: tuple[float, float], value: float
    ) -> int:
        return scale_ranged_value_to_int_range(low_high_range, (1, 100), value)

    scaling_util.int_states_in_range = int_states_in_range  # type: ignore[attr-defined]
    scaling_util.scale_to_ranged_value = scale_to_ranged_value  # type: ignore[attr-defined]
    scaling_util.scale_ranged_value_to_int_range = scale_ranged_value_to_int_range  # type: ignore[attr-defined]
    pct_util.percentage_to_ranged_value = percentage_to_ranged_value  # type: ignore[attr-defined]
    pct_util.ranged_value_to_percentage = ranged_value_to_percentage  # type: ignore[attr-defined]
    ssl_mod.get_default_context = lambda: ssl.create_default_context()  # type: ignore[attr-defined]

    # Wire attribute hierarchy on parent modules
    ha.components = components  # type: ignore[attr-defined]
    ha.config_entries = config_entries  # type: ignore[attr-defined]
    ha.const = const  # type: ignore[attr-defined]
    ha.core = core  # type: ignore[attr-defined]
    ha.exceptions = exceptions  # type: ignore[attr-defined]
    ha.helpers = helpers  # type: ignore[attr-defined]
    ha.util = util  # type: ignore[attr-defined]
    helpers.config_validation = config_validation  # type: ignore[attr-defined]
    helpers.device_registry = device_registry  # type: ignore[attr-defined]
    helpers.service = service_helper  # type: ignore[attr-defined]
    util.dt = dt_util  # type: ignore[attr-defined]
    util.ssl = ssl_mod  # type: ignore[attr-defined]

    sys.modules.update(
        {
            "probatio": probatio,
            "zeroconf": zeroconf_mod,
            "zeroconf.asyncio": zeroconf_asyncio,
            "homeassistant": ha,
            "homeassistant.components": components,
            "homeassistant.components.binary_sensor": comp_binary_sensor,
            "homeassistant.components.button": comp_button,
            "homeassistant.components.diagnostics": comp_diagnostics,
            "homeassistant.components.fan": comp_fan,
            "homeassistant.components.light": comp_light,
            "homeassistant.components.number": comp_number,
            "homeassistant.components.sensor": comp_sensor,
            "homeassistant.components.switch": comp_switch,
            "homeassistant.components.update": comp_update,
            "homeassistant.components.zeroconf": comp_zeroconf,
            "homeassistant.config_entries": config_entries,
            "homeassistant.const": const,
            "homeassistant.core": core,
            "homeassistant.exceptions": exceptions,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.aiohttp_client": aiohttp_client,
            "homeassistant.helpers.config_validation": config_validation,
            "homeassistant.helpers.debounce": debounce,
            "homeassistant.helpers.device_registry": device_registry,
            "homeassistant.helpers.entity_platform": entity_platform,
            "homeassistant.helpers.service": service_helper,
            "homeassistant.helpers.service_info": service_info,
            "homeassistant.helpers.service_info.zeroconf": service_info_zc,
            "homeassistant.helpers.typing": typing_helper,
            "homeassistant.helpers.update_coordinator": update_coordinator,
            "homeassistant.util": util,
            "homeassistant.util.dt": dt_util,
            "homeassistant.util.percentage": pct_util,
            "homeassistant.util.scaling": scaling_util,
            "homeassistant.util.ssl": ssl_mod,
        }
    )


_install_ha_stubs()
