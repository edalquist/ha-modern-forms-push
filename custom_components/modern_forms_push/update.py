"""Support for read-only Modern Forms firmware update entities."""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ModernFormsConfigEntry, ModernFormsDataUpdateCoordinator
from .entity import ModernFormsDeviceEntity


def _parse_version_tuple(version: str) -> tuple[int, ...] | None:
    parts = version.strip().lstrip("vV").split(".")
    if not parts:
        return None
    nums: list[int] = []
    for part in parts:
        if not part.isdigit():
            return None
        nums.append(int(part))
    return tuple(nums)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ModernFormsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up read-only firmware update entities for all fans on the hub."""
    del hass
    hub = entry.runtime_data
    async_add_entities(
        ModernFormsFirmwareUpdateEntity(entry.entry_id, coordinator)
        for coordinator in hub.coordinators.values()
    )


class ModernFormsFirmwareUpdateEntity(ModernFormsDeviceEntity, UpdateEntity):
    """Read-only firmware update status comparing local version vs cloud catalog."""

    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_translation_key = "firmware"
    _attr_supported_features = UpdateEntityFeature(0)

    def __init__(
        self,
        entry_id: str,
        coordinator: ModernFormsDataUpdateCoordinator,
    ) -> None:
        """Initialize the read-only firmware update entity."""
        super().__init__(entry_id=entry_id, coordinator=coordinator)
        self._attr_unique_id = f"{coordinator.device_identifier}_firmware"

    @override
    async def async_added_to_hass(self) -> None:
        """Subscribe to shared hub firmware catalog refreshes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.hub.register_firmware_listener(self.async_write_ha_state)
        )

    @property
    @override
    def installed_version(self) -> str | None:
        """Return currently installed firmware version."""
        return self.coordinator.installed_firmware_version

    @property
    @override
    def latest_version(self) -> str | None:
        """Return latest matching firmware version from the cloud catalog."""
        catalog = self.coordinator.hub.latest_firmware
        if catalog is None:
            return None
        release = catalog.for_device(
            fan_gen=self.coordinator.fan_generation_number,
            is_uvc=self.coordinator.is_uvc_fan,
        )
        return release.version if release is not None else None

    @property
    @override
    def in_progress(self) -> bool:
        """Return True while the device reports an active firmware download URL."""
        return self.coordinator.firmware_update_in_progress

    @override
    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        """Compare dot-separated numeric firmware versions, ignoring leading zeros."""
        latest_tuple = _parse_version_tuple(latest_version)
        installed_tuple = _parse_version_tuple(installed_version)
        if latest_tuple is not None and installed_tuple is not None:
            max_len = max(len(latest_tuple), len(installed_tuple))
            padded_latest = latest_tuple + (0,) * (max_len - len(latest_tuple))
            padded_installed = installed_tuple + (0,) * (max_len - len(installed_tuple))
            return padded_latest > padded_installed
        return latest_version != installed_version

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose main MCU firmware version when reported."""
        attrs: dict[str, Any] = {}
        if (
            self.coordinator.data is not None
            and self.coordinator.data.info.main_mcu_firmware_version
        ):
            attrs["main_mcu_firmware_version"] = (
                self.coordinator.data.info.main_mcu_firmware_version
            )
        return attrs
