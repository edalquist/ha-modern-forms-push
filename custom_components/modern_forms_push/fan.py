"""Support for Modern Forms Push Fans."""

from __future__ import annotations

import math
from typing import Any, override

from aiomodernforms.const import FAN_POWER_OFF, FAN_POWER_ON

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.percentage import (
    percentage_to_ranged_value,
    ranged_value_to_percentage,
)
from homeassistant.util.scaling import int_states_in_range

from . import modernforms_exception_handler
from .const import CLEAR_TIMER, DOMAIN, OPT_ON, OPT_SPEED, OPT_WIND
from .coordinator import ModernFormsConfigEntry, ModernFormsDataUpdateCoordinator
from .entity import ModernFormsDeviceEntity

PRESET_MODE_NORMAL = "normal"
PRESET_MODE_BREEZE = "breeze"


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ModernFormsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Modern Forms fan entities for all fans on the hub."""
    del hass
    hub = config_entry.runtime_data
    async_add_entities(
        [
            ModernFormsFanEntity(entry_id=config_entry.entry_id, coordinator=coordinator)
            for coordinator in hub.coordinators.values()
        ]
    )


class ModernFormsFanEntity(FanEntity, ModernFormsDeviceEntity):
    """Defines a Modern Forms fan."""

    SPEED_RANGE = (1, 6)

    _attr_supported_features = (
        FanEntityFeature.DIRECTION
        | FanEntityFeature.SET_SPEED
        | FanEntityFeature.TURN_OFF
        | FanEntityFeature.TURN_ON
    )
    _attr_translation_key = "fan"

    def __init__(
        self, entry_id: str, coordinator: ModernFormsDataUpdateCoordinator
    ) -> None:
        """Initialize Modern Forms fan."""
        super().__init__(entry_id=entry_id, coordinator=coordinator)
        self._attr_unique_id = self.coordinator.device_identifier
        if self.coordinator.data.has_wind():
            self._attr_supported_features = (
                self._attr_supported_features | FanEntityFeature.PRESET_MODE
            )
            self._attr_preset_modes = [PRESET_MODE_NORMAL, PRESET_MODE_BREEZE]

    @property
    @override
    def percentage(self) -> int | None:
        """Return the current speed percentage."""
        if bool(self.coordinator.data.state.fan_on):
            return ranged_value_to_percentage(
                self.SPEED_RANGE, self.coordinator.data.state.fan_speed
            )
        return 0

    @property
    @override
    def current_direction(self) -> str:
        """Return the current direction of the fan."""
        return self.coordinator.data.state.fan_direction

    @property
    @override
    def speed_count(self) -> int:
        """Return the number of speeds the fan supports."""
        return int_states_in_range(self.SPEED_RANGE)

    @property
    @override
    def is_on(self) -> bool:
        """Return the state of the fan."""
        return bool(self.coordinator.data.state.fan_on)

    @property
    @override
    def preset_mode(self) -> str | None:
        """Return the current preset mode."""
        if not self.coordinator.data.has_wind():
            return None
        return (
            PRESET_MODE_BREEZE
            if self.coordinator.data.state.wind
            else PRESET_MODE_NORMAL
        )

    @modernforms_exception_handler
    @override
    async def async_set_direction(self, direction: str) -> None:
        """Set the direction of the fan."""
        await self.coordinator.async_control_fan(direction=direction)

    def _validate_preset_mode(self, preset_mode: str) -> None:
        valid_modes = self._attr_preset_modes or ()
        if preset_mode not in valid_modes:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_preset_mode",
                translation_placeholders={"preset_mode": preset_mode},
            )

    @modernforms_exception_handler
    @override
    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set the preset mode of the fan."""
        self._validate_preset_mode(preset_mode)
        await self.coordinator.async_control_fan(
            wind=preset_mode == PRESET_MODE_BREEZE
        )

    @override
    async def async_set_percentage(self, percentage: int) -> None:
        """Set the speed percentage of the fan."""
        if percentage > 0:
            await self.async_turn_on(percentage=percentage)
        else:
            await self.async_turn_off()

    @modernforms_exception_handler
    @override
    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Turn on the fan."""
        del kwargs
        if percentage == 0:
            await self.coordinator.async_control_fan(on=FAN_POWER_OFF)
            return
        data: dict[str, Any] = {OPT_ON: FAN_POWER_ON}
        if percentage is not None:
            data[OPT_SPEED] = math.ceil(
                percentage_to_ranged_value(self.SPEED_RANGE, percentage)
            )
        if preset_mode is not None:
            self._validate_preset_mode(preset_mode)
            data[OPT_WIND] = preset_mode == PRESET_MODE_BREEZE
        await self.coordinator.async_control_fan(**data)

    @modernforms_exception_handler
    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the fan off."""
        del kwargs
        await self.coordinator.async_control_fan(on=FAN_POWER_OFF)

    @modernforms_exception_handler
    async def async_set_fan_sleep_timer(self, sleep_time: int) -> None:
        """Set a Modern Forms fan sleep timer."""
        if not self.coordinator.data.has_sleep_timer():
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="sleep_timer_not_supported",
            )
        await self.coordinator.async_control_fan(sleep=sleep_time * 60)

    @modernforms_exception_handler
    async def async_clear_fan_sleep_timer(self) -> None:
        """Clear a Modern Forms fan sleep timer."""
        if not self.coordinator.data.has_sleep_timer():
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="sleep_timer_not_supported",
            )
        await self.coordinator.async_control_fan(sleep=CLEAR_TIMER)
