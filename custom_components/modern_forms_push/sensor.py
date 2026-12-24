"""Support for Modern Forms Push sensors."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.util import dt as dt_util

from .const import CLEAR_TIMER
from .coordinator import ModernFormsConfigEntry, ModernFormsDataUpdateCoordinator
from .entity import ModernFormsDeviceEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ModernFormsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sleep timer sensors for all fans on the hub."""
    del hass
    hub = entry.runtime_data
    sensors: list[ModernFormsSensor] = []

    for coordinator in hub.coordinators.values():
        sensors.append(ModernFormsWifiSignalSensor(entry.entry_id, coordinator))
        if coordinator.data is not None and coordinator.data.has_sleep_timer():
            sensors.append(
                ModernFormsFanTimerRemainingTimeSensor(entry.entry_id, coordinator)
            )
            if coordinator.has_light:
                sensors.append(
                    ModernFormsLightTimerRemainingTimeSensor(
                        entry.entry_id, coordinator
                    )
                )

    async_add_entities(sensors)


class ModernFormsSensor(ModernFormsDeviceEntity, SensorEntity):
    """Defines a Modern Forms sensor."""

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


class ModernFormsLightTimerRemainingTimeSensor(ModernFormsSensor):
    """Defines the Modern Forms Light Timer remaining time sensor."""

    _attr_translation_key = "light_timer_remaining_time"

    def __init__(
        self, entry_id: str, coordinator: ModernFormsDataUpdateCoordinator
    ) -> None:
        super().__init__(
            coordinator=coordinator,
            entry_id=entry_id,
            key="light_timer_remaining_time",
        )
        self._attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    @override
    def native_value(self) -> StateType | datetime:
        if self.coordinator.data.has_relative_timers():
            relative = self.coordinator.data.state.light_timer
            if not relative or relative <= CLEAR_TIMER:
                return None
            return dt_util.utcnow() + timedelta(seconds=relative)
        timer = self.coordinator.data.state.light_sleep_timer
        if not timer or timer == CLEAR_TIMER:
            return None
        sleep_time: datetime = dt_util.utc_from_timestamp(timer)
        if (sleep_time - dt_util.utcnow()).total_seconds() < 0:
            return None
        return sleep_time


class ModernFormsWifiSignalSensor(ModernFormsSensor):
    """Diagnostic Wi-Fi signal strength sensor (local-first with cloud fallback)."""

    _attr_translation_key = "wifi_signal"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, entry_id: str, coordinator: ModernFormsDataUpdateCoordinator
    ) -> None:
        super().__init__(
            coordinator=coordinator,
            entry_id=entry_id,
            key="wifi_signal",
        )
        self._resolved_is_dbm: bool | None = None

    @override
    async def async_added_to_hass(self) -> None:
        """Subscribe to hub connectivity changes for offline fallback availability."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.hub.register_status_listener(self.async_write_ha_state)
        )

    def _get_resolved_is_dbm(self) -> bool | None:
        """Latch unit detection once known so Recorder unit never flips."""
        if self._resolved_is_dbm is None:
            detected = self.coordinator.wifi_signal_is_dbm
            if detected is not None:
                self._resolved_is_dbm = detected
        return self._resolved_is_dbm

    @property
    @override
    def available(self) -> bool:
        """Allow live cloud fallback on local fans; gate cloud-only on MQTT/REST."""
        if self._get_resolved_is_dbm() is None:
            return False
        if self.coordinator.has_local_connection:
            return (
                self.coordinator.last_update_success
                or self.coordinator.has_cloud_wifi_signal
            )
        return (
            self.coordinator.hub.is_connected
            or self.coordinator.last_update_success
        )

    @property
    @override
    def device_class(self) -> SensorDeviceClass | None:
        if self._get_resolved_is_dbm() is True:
            return SensorDeviceClass.SIGNAL_STRENGTH
        return None

    @property
    @override
    def native_unit_of_measurement(self) -> str | None:
        resolved = self._get_resolved_is_dbm()
        if resolved is None:
            return None
        return SIGNAL_STRENGTH_DECIBELS_MILLIWATT if resolved else PERCENTAGE

    @property
    @override
    def native_value(self) -> StateType:
        if self._get_resolved_is_dbm() is None:
            return None
        return self.coordinator.wifi_signal_value


class ModernFormsFanTimerRemainingTimeSensor(ModernFormsSensor):
    """Defines the Modern Forms Fan Timer remaining time sensor."""

    _attr_translation_key = "fan_timer_remaining_time"

    def __init__(
        self, entry_id: str, coordinator: ModernFormsDataUpdateCoordinator
    ) -> None:
        super().__init__(
            coordinator=coordinator,
            entry_id=entry_id,
            key="fan_timer_remaining_time",
        )
        self._attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    @override
    def native_value(self) -> StateType | datetime:
        if self.coordinator.data.has_relative_timers():
            relative = self.coordinator.data.state.fan_timer
            if not relative or relative <= CLEAR_TIMER:
                return None
            return dt_util.utcnow() + timedelta(seconds=relative)
        timer = self.coordinator.data.state.fan_sleep_timer
        if not timer or timer == CLEAR_TIMER:
            return None
        sleep_time: datetime = dt_util.utc_from_timestamp(timer)
        if (sleep_time - dt_util.utcnow()).total_seconds() < 0:
            return None
        return sleep_time
