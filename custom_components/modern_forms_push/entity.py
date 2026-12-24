"""Base entity for Modern Forms Push devices."""

from __future__ import annotations

from typing import override

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ModernFormsDataUpdateCoordinator

_NAME_SEPARATORS = " -_"


def strip_device_name_prefix(device_name: str, name: str) -> str | None:
    """Strip a leading device-name prefix so has_entity_name doesn't duplicate it."""
    stripped = name.strip()
    if not stripped:
        return None
    if not device_name or not stripped.lower().startswith(device_name.lower()):
        return stripped
    rest = stripped[len(device_name) :]
    if rest and rest[0] not in _NAME_SEPARATORS:
        return stripped
    return rest.lstrip(_NAME_SEPARATORS) or None


class ModernFormsDeviceEntity(CoordinatorEntity[ModernFormsDataUpdateCoordinator]):
    """Defines a Modern Forms device entity linked to the shared hub device."""

    _attr_has_entity_name = True

    def __init__(
        self,
        *,
        entry_id: str,
        coordinator: ModernFormsDataUpdateCoordinator,
    ) -> None:
        """Initialize the Modern Forms entity."""
        super().__init__(coordinator)
        self._entry_id = entry_id

    @property
    @override
    def device_info(self) -> DeviceInfo:
        """Return device information about this Modern Forms fan."""
        info = self.coordinator.data.info
        identifier = self.coordinator.device_identifier
        connections: set[tuple[str, str]] = set()
        if info.mac_address:
            connections.add((CONNECTION_NETWORK_MAC, info.mac_address))

        fw_version = self.coordinator.installed_firmware_version
        sw_version: str | None = None
        if fw_version and info.main_mcu_firmware_version:
            sw_version = f"{fw_version} / {info.main_mcu_firmware_version}"
        elif fw_version:
            sw_version = fw_version

        return DeviceInfo(
            identifiers={(DOMAIN, identifier)},
            connections=connections,
            name=self.coordinator.device_name,
            manufacturer="Modern Forms",
            model=info.fan_type or "Modern Forms Fan",
            sw_version=sw_version,
            via_device_id=self.coordinator.hub.hub_device_id,
        )
