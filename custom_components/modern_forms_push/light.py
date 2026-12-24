"""Support for Modern Forms Push Fan lights."""

from __future__ import annotations

from typing import Any, override

from aiomodernforms.const import LIGHT_POWER_OFF, LIGHT_POWER_ON
from aiomodernforms.models import Light

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ColorMode,
    LightEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.percentage import (
    percentage_to_ranged_value,
    ranged_value_to_percentage,
)

from . import modernforms_exception_handler
from .const import CLEAR_TIMER, DOMAIN, OPT_BRIGHTNESS, OPT_COLOR_TEMP_KELVIN, OPT_ON
from .coordinator import ModernFormsConfigEntry, ModernFormsDataUpdateCoordinator
from .entity import ModernFormsDeviceEntity, strip_device_name_prefix

BRIGHTNESS_RANGE = (1, 255)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ModernFormsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Modern Forms light entities for all fans with lights."""
    del hass
    hub = config_entry.runtime_data
    entities: list[ModernFormsLightEntity] = []
    for coordinator in hub.coordinators.values():
        if not coordinator.has_light:
            continue
        for light in coordinator.data.state.light_fixtures:
            entities.append(
                ModernFormsLightEntity(
                    entry_id=config_entry.entry_id,
                    coordinator=coordinator,
                    light_address=light.address,
                )
            )
    async_add_entities(entities)


class ModernFormsLightEntity(ModernFormsDeviceEntity, LightEntity):
    """Defines a Modern Forms light."""

    _attr_translation_key = "light"

    def __init__(
        self,
        entry_id: str,
        coordinator: ModernFormsDataUpdateCoordinator,
        light_address: int | None,
    ) -> None:
        """Initialize Modern Forms light."""
        super().__init__(entry_id=entry_id, coordinator=coordinator)
        self._address = light_address
        identifier = self.coordinator.device_identifier

        if light_address is None:
            self._attr_unique_id = identifier
            self._attr_color_mode = ColorMode.BRIGHTNESS
            self._attr_supported_color_modes = {ColorMode.BRIGHTNESS}
        else:
            self._attr_unique_id = f"{identifier}_{light_address}"
            fixture = next(
                light
                for light in coordinator.data.state.light_fixtures
                if light.address == light_address
            )
            self._attr_name = strip_device_name_prefix(
                self.coordinator.device_name, fixture.name
            )
            if (
                fixture.min_color_temp_kelvin is not None
                and fixture.max_color_temp_kelvin is not None
            ):
                self._attr_color_mode = ColorMode.COLOR_TEMP
                self._attr_supported_color_modes = {ColorMode.COLOR_TEMP}
                self._attr_min_color_temp_kelvin = fixture.min_color_temp_kelvin
                self._attr_max_color_temp_kelvin = fixture.max_color_temp_kelvin
            else:
                self._attr_color_mode = ColorMode.BRIGHTNESS
                self._attr_supported_color_modes = {ColorMode.BRIGHTNESS}

    @property
    def _light(self) -> Light | None:
        for light in self.coordinator.data.state.light_fixtures:
            if light.address == self._address:
                return light
        return None

    @property
    @override
    def available(self) -> bool:
        return super().available and self._light is not None

    @property
    @override
    def brightness(self) -> int | None:
        if self._light is None:
            return None
        return round(
            percentage_to_ranged_value(BRIGHTNESS_RANGE, self._light.brightness)
        )

    @property
    @override
    def is_on(self) -> bool:
        return self._light is not None and bool(self._light.on)

    @property
    @override
    def color_temp_kelvin(self) -> int | None:
        return self._light.color_temp_kelvin if self._light is not None else None

    @modernforms_exception_handler
    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        del kwargs
        await self.coordinator.async_control_light(self._address, on=LIGHT_POWER_OFF)

    @modernforms_exception_handler
    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        if ATTR_BRIGHTNESS in kwargs and kwargs[ATTR_BRIGHTNESS] == 0:
            await self.coordinator.async_control_light(
                self._address, on=LIGHT_POWER_OFF
            )
            return
        data: dict[str, Any] = {OPT_ON: LIGHT_POWER_ON}
        if ATTR_BRIGHTNESS in kwargs:
            data[OPT_BRIGHTNESS] = max(
                1,
                ranged_value_to_percentage(BRIGHTNESS_RANGE, kwargs[ATTR_BRIGHTNESS]),
            )
        if ATTR_COLOR_TEMP_KELVIN in kwargs:
            data[OPT_COLOR_TEMP_KELVIN] = kwargs[ATTR_COLOR_TEMP_KELVIN]
        await self.coordinator.async_control_light(self._address, **data)

    @modernforms_exception_handler
    async def async_set_light_sleep_timer(self, sleep_time: int) -> None:
        if not self.coordinator.data.has_sleep_timer():
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="sleep_timer_not_supported",
            )
        await self.coordinator.async_control_light(
            self._address, sleep=sleep_time * 60
        )

    @modernforms_exception_handler
    async def async_clear_light_sleep_timer(self) -> None:
        if not self.coordinator.data.has_sleep_timer():
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="sleep_timer_not_supported",
            )
        await self.coordinator.async_control_light(self._address, sleep=CLEAR_TIMER)
