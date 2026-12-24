"""Support for Modern Forms Push switches."""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import modernforms_exception_handler
from .coordinator import ModernFormsConfigEntry, ModernFormsDataUpdateCoordinator
from .entity import ModernFormsDeviceEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ModernFormsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Modern Forms switches for all fans on the hub."""
    del hass
    hub = entry.runtime_data
    switches: list[ModernFormsSwitch] = []
    for coordinator in hub.coordinators.values():
        switches.append(ModernFormsAwaySwitch(entry.entry_id, coordinator))
        if coordinator.data.has_adaptive_learning():
            switches.append(
                ModernFormsAdaptiveLearningSwitch(entry.entry_id, coordinator)
            )
    async_add_entities(switches)


class ModernFormsSwitch(ModernFormsDeviceEntity, SwitchEntity):
    """Defines a Modern Forms switch."""

    def __init__(
        self,
        *,
        entry_id: str,
        coordinator: ModernFormsDataUpdateCoordinator,
        key: str,
    ) -> None:
        self._key = key
        super().__init__(entry_id=entry_id, coordinator=coordinator)
        self._attr_unique_id = f"{self.coordinator.device_identifier}_{self._key}"


class ModernFormsAwaySwitch(ModernFormsSwitch):
    """Defines a Modern Forms Away mode switch."""

    _attr_translation_key = "away_mode"

    def __init__(
        self, entry_id: str, coordinator: ModernFormsDataUpdateCoordinator
    ) -> None:
        super().__init__(coordinator=coordinator, entry_id=entry_id, key="away_mode")

    @property
    @override
    def is_on(self) -> bool:
        return bool(self.coordinator.data.state.away_mode_enabled)

    @modernforms_exception_handler
    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        del kwargs
        await self.coordinator.async_set_away(False)

    @modernforms_exception_handler
    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        del kwargs
        await self.coordinator.async_set_away(True)


class ModernFormsAdaptiveLearningSwitch(ModernFormsSwitch):
    """Defines a Modern Forms Adaptive Learning switch."""

    _attr_translation_key = "adaptive_learning"

    def __init__(
        self, entry_id: str, coordinator: ModernFormsDataUpdateCoordinator
    ) -> None:
        super().__init__(
            coordinator=coordinator,
            entry_id=entry_id,
            key="adaptive_learning",
        )

    @property
    @override
    def is_on(self) -> bool:
        return bool(self.coordinator.data.state.adaptive_learning_enabled)

    @modernforms_exception_handler
    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        del kwargs
        await self.coordinator.async_set_adaptive_learning(False)

    @modernforms_exception_handler
    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        del kwargs
        await self.coordinator.async_set_adaptive_learning(True)
