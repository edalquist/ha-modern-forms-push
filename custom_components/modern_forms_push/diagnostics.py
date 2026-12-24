"""Diagnostics support for Modern Forms Push."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_HOST, CONF_MAC
from homeassistant.core import HomeAssistant

from .const import (
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_COGNITO_USERNAME,
    CONF_DEVICES,
    CONF_REFRESH_TOKEN,
)
from .coordinator import ModernFormsConfigEntry

REDACT_CONFIG = {
    CONF_MAC,
    CONF_EMAIL,
    CONF_HOST,
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_REFRESH_TOKEN,
    CONF_COGNITO_USERNAME,
    "title",
    "unique_id",
}
REDACT_DEVICE_INFO = {
    "mac_address",
    "owner",
    "client_id",
    "federated_identity",
    "firmware_url",
}
REDACT_DEVICE_STATE = {"schedule", "user_data"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ModernFormsConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for the Modern Forms Push Hub and all managed fans."""
    del hass
    hub = entry.runtime_data

    all_client_ids = sorted(
        set(hub.coordinators)
        | set((entry.data.get(CONF_DEVICES) or {}).keys())
        | set(hub.subscribed_devices)
    )
    id_map = {
        client_id: f"device_{idx}"
        for idx, client_id in enumerate(all_client_ids, start=1)
    }

    devices_diag: dict[str, Any] = {}
    for client_id, coordinator in hub.coordinators.items():
        anon_id = id_map[client_id]
        dev_entry: dict[str, Any] = {
            "host": REDACTED if coordinator.host else None,
            "has_local_connection": coordinator.has_local_connection,
            "cloud_push_active": coordinator.cloud_push_active,
            "cloud_connected": coordinator.cloud_connected,
            "wifi_signal": coordinator.wifi_signal_value,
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
        devices_diag[anon_id] = dev_entry

    entry_dict = entry.as_dict()
    if isinstance(entry_dict.get("data"), dict):
        data_copy = dict(entry_dict["data"])
        if isinstance(data_copy.get(CONF_DEVICES), dict):
            data_copy[CONF_DEVICES] = {
                id_map.get(cid, f"device_unknown_{idx}"): dict(dev_info)
                for idx, (cid, dev_info) in enumerate(
                    data_copy[CONF_DEVICES].items(), start=1
                )
            }
        entry_dict = {**entry_dict, "data": data_copy}

    latest_fw = hub.latest_firmware
    latest_fw_summary = (
        {
            "gen1_2": latest_fw.gen1_2.version if latest_fw.gen1_2 else None,
            "gen3": latest_fw.gen3.version if latest_fw.gen3 else None,
            "uvc": latest_fw.uvc.version if latest_fw.uvc else None,
        }
        if latest_fw is not None
        else None
    )

    return {
        "config_entry": async_redact_data(entry_dict, REDACT_CONFIG),
        "cloud_push": {
            "connected": hub.is_connected,
            "last_error": hub.sanitized_last_error,
            "subscribed_device_count": len(hub.subscribed_devices),
            "subscribed_devices": [
                id_map[cid] for cid in hub.subscribed_devices if cid in id_map
            ],
            "latest_firmware": latest_fw_summary,
        },
        "devices": devices_diag,
    }
