"""Support for Modern Forms Push buttons."""

from __future__ import annotations

from typing import override

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import modernforms_exception_handler
from .coordinator import ModernFormsConfigEntry, ModernFormsDataUpdateCoordinator
from .entity import ModernFormsDeviceEntity


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ModernFormsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Modern Forms restart buttons for fans with local LAN access."""
    del hass
    hub = config_entry.runtime_data
    async_add_entities(
        [
            ModernFormsRestartButton(config_entry.entry_id, coordinator)
            for coordinator in hub.coordinators.values()
            if coordinator.has_local_connection
        ]
    )


class ModernFormsRestartButton(ModernFormsDeviceEntity, ButtonEntity):
    """Defines a Modern Forms restart button."""

    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, entry_id: str, coordinator: ModernFormsDataUpdateCoordinator
    ) -> None:
        """Initialize the restart button."""
        super().__init__(entry_id=entry_id, coordinator=coordinator)
        self._attr_unique_id = f"{self.coordinator.device_identifier}_restart"

    @modernforms_exception_handler
    @override
    async def async_press(self) -> None:
        """Reboot the fan."""
        await self.coordinator.async_reboot()
