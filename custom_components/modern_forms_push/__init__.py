"""The Modern Forms Push integration (single Hub + multi-device)."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any, Concatenate

from aiomodernforms import (
    ModernFormsConnectionError,
    ModernFormsError,
    ModernFormsInvalidSettingsError,
    ModernFormsNotSupportedError,
)
from aiomodernforms_cloud.exceptions import (
    ModernFormsAuthError,
    ModernFormsCloudError,
)

from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import ModernFormsConfigEntry
from .entity import ModernFormsDeviceEntity
from .hub import ModernFormsHub
from .services import async_setup_services

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.FAN,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.UPDATE,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Modern Forms Push integration."""
    del config
    async_setup_services(hass)
    return True


async def _async_update_options(
    hass: HomeAssistant, entry: ModernFormsConfigEntry
) -> None:
    """Reload the hub entry only when device config or polling options change."""
    hub = getattr(entry, "runtime_data", None)
    if hub is not None and not hub.should_reload_for_entry_update(entry):
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(
    hass: HomeAssistant, entry: ModernFormsConfigEntry
) -> bool:
    """Set up the Modern Forms Push Hub and all fans on the account."""
    hub = ModernFormsHub(hass, entry)
    await hub.async_initialize_devices()

    entry.runtime_data = hub

    async def _stop_on_shutdown(event: Event) -> None:
        del event
        await hub.async_stop()

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop_on_shutdown)
    )
    entry.async_on_unload(entry.add_update_listener(_async_update_options))

    try:
        hub.register_hub_device()
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        hub.mark_setup_complete()
        await hub.async_start()
    except BaseException:
        await hub.async_stop()
        raise
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: ModernFormsConfigEntry
) -> bool:
    """Unload the Modern Forms Push Hub and all fan platforms."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
    await entry.runtime_data.async_stop()
    return True


def modernforms_exception_handler[
    _ModernFormsDeviceEntityT: ModernFormsDeviceEntity,
    **_P,
](
    func: Callable[Concatenate[_ModernFormsDeviceEntityT, _P], Any],
) -> Callable[Concatenate[_ModernFormsDeviceEntityT, _P], Coroutine[Any, Any, None]]:
    """Decorate Modern Forms calls to handle exceptions and record local commands."""

    async def handler(
        self: _ModernFormsDeviceEntityT, *args: _P.args, **kwargs: _P.kwargs
    ) -> None:
        try:
            await func(self, *args, **kwargs)
            if self.coordinator.has_local_connection:
                self.coordinator.note_local_command()
            self.coordinator.async_update_listeners()

        except (
            ModernFormsInvalidSettingsError,
            ModernFormsNotSupportedError,
        ) as error:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_settings",
            ) from error

        except ModernFormsAuthError as error:
            self.coordinator.hub.handle_auth_error(error)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="communication_error",
            ) from error

        except (ModernFormsConnectionError, ModernFormsCloudError) as error:
            if isinstance(error, ModernFormsConnectionError):
                self.coordinator.last_update_success = False
                self.coordinator.async_update_listeners()
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="communication_error",
            ) from error

        except ModernFormsError as error:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="invalid_response",
            ) from error

    return handler
