"""Diagnostics support for Modern Forms Push."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_MAC
from homeassistant.core import HomeAssistant

from .const import CONF_CLIENT_SECRET, CONF_COGNITO_USERNAME, CONF_REFRESH_TOKEN
from .coordinator import ModernFormsConfigEntry

REDACT_CONFIG = {
    CONF_MAC,
    CONF_EMAIL,
    CONF_CLIENT_SECRET,
    CONF_REFRESH_TOKEN,
    CONF_COGNITO_USERNAME,
}
REDACT_DEVICE_INFO = {"mac_address", "owner"}
REDACT_DEVICE_STATE = {"schedule", "user_data"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ModernFormsConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for the Modern Forms Push Hub and all managed fans."""
    del hass
    hub = entry.runtime_data
    devices_diag: dict[str, Any] = {}
    for client_id, coordinator in hub.coordinators.items():
        dev_entry: dict[str, Any] = {
            "host": coordinator.host,
            "has_local_connection": coordinator.has_local_connection,
            "cloud_push_active": coordinator.cloud_push_active,
            "update_interval_seconds": (
                coordinator.update_interval.total_seconds()
                if coordinator.update_interval
                else None
            ),
        }
        if coordinator.data is not None:
            dev_entry["info"] = async_redact_data(
                asdict(coordinator.data.info), REDACT_DEVICE_INFO
            )
            dev_entry["state"] = async_redact_data(
                asdict(coordinator.data.state), REDACT_DEVICE_STATE
            )
        devices_diag[client_id] = dev_entry

    return {
        "config_entry": async_redact_data(entry.as_dict(), REDACT_CONFIG),
        "cloud_push": {
            "connected": hub.is_connected,
            "last_error": hub.last_error,
            "subscribed_devices": hub.subscribed_devices,
        },
        "devices": devices_diag,
    }
