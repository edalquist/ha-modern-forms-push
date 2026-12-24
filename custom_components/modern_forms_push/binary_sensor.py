"""Support for Modern Forms Push Binary Sensors."""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import CLEAR_TIMER, DOMAIN
from .coordinator import ModernFormsConfigEntry, ModernFormsDataUpdateCoordinator
from .entity import ModernFormsDeviceEntity
from .hub import ModernFormsHub


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ModernFormsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up hub diagnostic sensor and sleep timer sensors for all fans."""
    del hass
    hub = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        ModernFormsCloudPushConnectedSensor(entry.entry_id, hub)
    ]

    for coordinator in hub.coordinators.values():
        entities.append(ModernFormsFanCloudConnectedSensor(entry.entry_id, coordinator))
        if coordinator.data is not None and coordinator.data.has_sleep_timer():
            entities.append(
                ModernFormsFanSleepTimerActive(entry.entry_id, coordinator)
            )
            if coordinator.has_light:
                entities.append(
                    ModernFormsLightSleepTimerActive(entry.entry_id, coordinator)
                )

    async_add_entities(entities)


class ModernFormsCloudPushConnectedSensor(BinarySensorEntity):
    """Diagnostic connectivity sensor for the shared AWS IoT MQTT push session."""

    _attr_has_entity_name = True
    _attr_translation_key = "cloud_push_connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, entry_id: str, hub: ModernFormsHub) -> None:
        """Initialize the diagnostic cloud push sensor."""
        self._hub = hub
        self._attr_unique_id = f"{entry_id}_cloud_push_connected"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="Modern Forms Hub",
            manufacturer="Modern Forms",
            model="AWS IoT Core MQTT-over-WSS",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        """Subscribe to hub connectivity changes."""
        self.async_on_remove(
            self._hub.register_status_listener(self.async_write_ha_state)
        )

    @property
    @override
    def is_on(self) -> bool:
        """Return True when MQTT-over-WSS push is connected."""
        return self._hub.is_connected

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose device count and sanitized last error for troubleshooting."""
        return {
            "subscribed_device_count": len(self._hub.subscribed_devices),
            "last_error": self._hub.sanitized_last_error,
        }


class ModernFormsBinarySensor(ModernFormsDeviceEntity, BinarySensorEntity):
    """Defines a Modern Forms binary sensor."""

    def __init__(
        self,
        *,
        entry_id: str,
        coordinator: ModernFormsDataUpdateCoordinator,
        key: str,
    ) -> None:
        """Initialize Modern Forms binary sensor."""
        super().__init__(entry_id=entry_id, coordinator=coordinator)
        self._attr_unique_id = f"{coordinator.device_identifier}_{key}"


class ModernFormsLightSleepTimerActive(ModernFormsBinarySensor):
    """Defines a Modern Forms Light Sleep Timer Active sensor."""

    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "light_sleep_timer_active"

    def __init__(
        self, entry_id: str, coordinator: ModernFormsDataUpdateCoordinator
    ) -> None:
        """Initialize Modern Forms Light Sleep Timer Active sensor."""
        super().__init__(
            coordinator=coordinator,
            entry_id=entry_id,
            key="light_sleep_timer_active",
        )

    @property
    @override
    def is_on(self) -> bool:
        """Return the state of the timer."""
        if self.coordinator.data.has_relative_timers():
            relative = self.coordinator.data.state.light_timer
            return bool(relative and relative > CLEAR_TIMER)
        timer = self.coordinator.data.state.light_sleep_timer
        return not (
            not timer
            or timer == CLEAR_TIMER
            or (dt_util.utc_from_timestamp(timer) - dt_util.utcnow()).total_seconds() < 0
        )


class ModernFormsFanCloudConnectedSensor(ModernFormsBinarySensor):
    """Per-fan diagnostic connectivity reported by the AWS IoT shadow."""

    _attr_translation_key = "fan_cloud_connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, entry_id: str, coordinator: ModernFormsDataUpdateCoordinator
    ) -> None:
        """Initialize the per-fan cloud connectivity binary sensor."""
        super().__init__(
            coordinator=coordinator,
            entry_id=entry_id,
            key="cloud_connected",
        )

    @override
    async def async_added_to_hass(self) -> None:
        """Subscribe to hub MQTT status changes so availability stays accurate."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.hub.register_status_listener(self.async_write_ha_state)
        )

    @property
    @override
    def available(self) -> bool:
        """Mark unavailable on local fans when cloud push is down, or until known."""
        if (
            not self.coordinator.hub.is_connected
            and self.coordinator.has_local_connection
        ):
            return False
        return self.coordinator.cloud_connected is not None

    @property
    @override
    def is_on(self) -> bool | None:
        """Return whether the fan reports connected to the Modern Forms cloud."""
        return self.coordinator.cloud_connected


class ModernFormsFanSleepTimerActive(ModernFormsBinarySensor):
    """Defines a Modern Forms Fan Sleep Timer Active sensor."""

    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "fan_sleep_timer_active"

    def __init__(
        self, entry_id: str, coordinator: ModernFormsDataUpdateCoordinator
    ) -> None:
        """Initialize Modern Forms Fan Sleep Timer Active sensor."""
        super().__init__(
            coordinator=coordinator,
            entry_id=entry_id,
            key="fan_sleep_timer_active",
        )

    @property
    @override
    def is_on(self) -> bool:
        """Return the state of the timer."""
        if self.coordinator.data.has_relative_timers():
            relative = self.coordinator.data.state.fan_timer
            return bool(relative and relative > CLEAR_TIMER)
        timer = self.coordinator.data.state.fan_sleep_timer
        return not (
            not timer
            or timer == CLEAR_TIMER
            or (dt_util.utc_from_timestamp(timer) - dt_util.utcnow()).total_seconds() < 0
        )


class ModernFormsFanCloudConnectedSensor(ModernFormsBinarySensor):
    """Per-fan diagnostic connectivity reported by the AWS IoT shadow."""

    _attr_translation_key = "fan_cloud_connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, entry_id: str, coordinator: ModernFormsDataUpdateCoordinator
    ) -> None:
        """Initialize the per-fan cloud connectivity binary sensor."""
        super().__init__(
            coordinator=coordinator,
            entry_id=entry_id,
            key="cloud_connected",
        )

    @override
    async def async_added_to_hass(self) -> None:
        """Subscribe to hub MQTT status changes so availability stays accurate."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.hub.register_status_listener(self.async_write_ha_state)
        )

    @property
    @override
    def available(self) -> bool:
        """Mark unavailable on local fans when cloud push is down, or until known."""
        if (
            not self.coordinator.hub.is_connected
            and self.coordinator.has_local_connection
        ):
            return False
        return self.coordinator.cloud_connected is not None

    @property
    @override
    def is_on(self) -> bool | None:
        """Return whether the fan reports connected to the Modern Forms cloud."""
        return self.coordinator.cloud_connected
