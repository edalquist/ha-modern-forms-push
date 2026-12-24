from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import time
from typing import Any

import pytest

from aiomodernforms import ModernFormsConnectionError
from aiomodernforms.models import ConfigInfo, Device, Generation
from aiomodernforms_cloud.models import (
    AuthTokens,
    AwsCredentials,
    CloudDevice,
    FirmwareRelease,
    LatestFirmwareInfo,
    ShadowDocument,
    ShadowState,
)

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.components.update import UpdateDeviceClass, UpdateEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_EMAIL,
    CONF_HOST,
    CONF_MAC,
    CONF_PASSWORD,
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
)
from homeassistant.core import HomeAssistant

from custom_components.modern_forms_push.binary_sensor import (
    ModernFormsFanCloudConnectedSensor,
    async_setup_entry as binary_sensor_setup,
)
from custom_components.modern_forms_push.config_flow import (
    ModernFormsPushFlowHandler,
    ModernFormsPushOptionsFlow,
)
from custom_components.modern_forms_push.const import (
    CONF_CLIENT_ID,
    CONF_COGNITO_USERNAME,
    CONF_DEVICE_NAME,
    CONF_DEVICES,
    CONF_ENABLE_LOCAL_RECONCILE,
    CONF_LOCAL_POLL_INTERVAL,
    CONF_MQTT_HEARTBEAT_INTERVAL,
    CONF_REFRESH_TOKEN,
    CONF_SYNC_CLOUD_DEVICES,
)
from custom_components.modern_forms_push.coordinator import (
    ModernFormsDataUpdateCoordinator,
    _is_valid_lan_ipv4,
    _parse_wifi_signal,
)
from custom_components.modern_forms_push.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.modern_forms_push.hub import ModernFormsHub
from custom_components.modern_forms_push.sensor import (
    ModernFormsWifiSignalSensor,
    async_setup_entry as sensor_setup,
)
from custom_components.modern_forms_push.update import (
    ModernFormsFirmwareUpdateEntity,
    async_setup_entry as update_setup,
)


def _make_entry(devices: dict[str, dict[str, str]] | None = None) -> ConfigEntry:
    return ConfigEntry(
        entry_id="hub-1",
        data={
            CONF_EMAIL: "user@example.com",
            CONF_REFRESH_TOKEN: "ref-1",
            CONF_COGNITO_USERNAME: "uuid-1",
            CONF_DEVICES: devices or {},
        },
        options={
            CONF_LOCAL_POLL_INTERVAL: 5,
            CONF_MQTT_HEARTBEAT_INTERVAL: 60,
            CONF_ENABLE_LOCAL_RECONCILE: True,
        },
    )


def _make_device(
    client_id: str,
    *,
    fw: str = "02.00.0052",
    mcu: str = "03.00.0001",
    fw_url: str = "",
    mac: str = "0C:DC:7E:E1:AA:E4",
    generation: Generation = Generation.GEN3,
) -> Device:
    return Device(
        info_data={
            "clientId": client_id,
            "deviceName": "Office",
            "mac": mac,
            "firmwareVersion": fw,
            "mainMcuFirmwareVersion": mcu,
            "firmwareUrl": fw_url,
            "lightType": "LED",
        },
        state_data={"fanOn": False, "fanSpeed": 1, "lightOn": False},
        generation=generation,
    )


def _catalog() -> LatestFirmwareInfo:
    return LatestFirmwareInfo(
        gen1_2=FirmwareRelease(version="01.03.0028"),
        gen3=FirmwareRelease(version="02.00.0052"),
        uvc=FirmwareRelease(version="02.00.0043"),
    )


def test_ipv4_and_wifi_signal_helpers() -> None:
    assert _is_valid_lan_ipv4(" 192.168.16.10 ") == "192.168.16.10"
    assert _is_valid_lan_ipv4("10.0.0.1") == "10.0.0.1"
    assert _is_valid_lan_ipv4("172.16.0.1") == "172.16.0.1"
    assert _is_valid_lan_ipv4("127.0.0.1") is None
    assert _is_valid_lan_ipv4("0.0.0.0") is None
    assert _is_valid_lan_ipv4("169.254.1.2") is None
    assert _is_valid_lan_ipv4("224.0.0.1") is None
    assert _is_valid_lan_ipv4("8.8.8.8") is None
    assert _is_valid_lan_ipv4("100.64.0.1") is None
    assert _is_valid_lan_ipv4("192.0.2.1") is None
    assert _is_valid_lan_ipv4("198.18.0.1") is None
    assert _is_valid_lan_ipv4("not-an-ip") is None
    assert _is_valid_lan_ipv4(None) is None

    assert _parse_wifi_signal("-57") == -57
    assert _parse_wifi_signal("-57 dBm") == -57
    assert _parse_wifi_signal("78%") == 78
    assert _parse_wifi_signal("78.6") == 79
    assert _parse_wifi_signal("nan") is None
    assert _parse_wifi_signal("") is None
    assert _parse_wifi_signal(None) is None


async def test_update_entity_read_only_generation_matching_and_version_compare() -> None:
    hass = HomeAssistant()
    entry = _make_entry()
    hub = ModernFormsHub(hass, entry)
    entry.runtime_data = hub
    hub._latest_firmware = _catalog()

    gen12 = ModernFormsDataUpdateCoordinator(
        hass, entry, hub=hub, client_id="MF_GEN12", device_name="Gen2"
    )
    gen12.data = _make_device("MF_GEN12", fw="01.03.0020", generation=Generation.GEN1_2)

    gen3 = ModernFormsDataUpdateCoordinator(
        hass, entry, hub=hub, client_id="MF_GEN3", device_name="Gen3"
    )
    gen3.data = _make_device("MF_GEN3", fw="02.00.0052", generation=Generation.GEN3)
    gen3.apply_cloud_shadow_metadata(ShadowState(fan_gen=3, is_uvc_fan=False))

    uvc = ModernFormsDataUpdateCoordinator(
        hass, entry, hub=hub, client_id="MF_UVC", device_name="UVC"
    )
    uvc.data = _make_device("MF_UVC", fw="02.00.0040", fw_url="https://example.com/fw.bin", generation=Generation.GEN3)
    uvc.apply_cloud_shadow_metadata(ShadowState(fan_gen=3, is_uvc_fan=True))

    gen4 = ModernFormsDataUpdateCoordinator(
        hass, entry, hub=hub, client_id="MF_GEN4", device_name="Gen4"
    )
    gen4.data = _make_device("MF_GEN4", fw="04.01.0001", generation=Generation.GEN4)

    hub.coordinators = {
        "MF_GEN12": gen12,
        "MF_GEN3": gen3,
        "MF_UVC": uvc,
        "MF_GEN4": gen4,
    }

    entities: list[ModernFormsFirmwareUpdateEntity] = []
    await update_setup(hass, entry, entities.extend)
    by_id = {e._attr_unique_id: e for e in entities}

    assert by_id["MF_GEN12_firmware"]._attr_device_class == UpdateDeviceClass.FIRMWARE
    assert by_id["MF_GEN12_firmware"]._attr_supported_features.value == 0
    assert not (
        by_id["MF_GEN12_firmware"]._attr_supported_features.value
        & UpdateEntityFeature.INSTALL
    )
    assert by_id["MF_GEN12_firmware"].installed_version == "01.03.0020"
    assert by_id["MF_GEN12_firmware"].latest_version == "01.03.0028"
    assert by_id["MF_GEN12_firmware"].version_is_newer("01.03.0028", "01.03.0020") is True
    assert by_id["MF_GEN12_firmware"].version_is_newer("02.00.0052", "2.0.52") is False

    assert by_id["MF_GEN3_firmware"].installed_version == "02.00.0052"
    assert by_id["MF_GEN3_firmware"].latest_version == "02.00.0052"
    assert by_id["MF_GEN3_firmware"].in_progress is False
    assert by_id["MF_GEN3_firmware"].extra_state_attributes == {
        "main_mcu_firmware_version": "03.00.0001"
    }

    assert by_id["MF_UVC_firmware"].latest_version == "02.00.0043"
    assert by_id["MF_UVC_firmware"].in_progress is True

    # Gen 4 has no matching entry in windermierGetLatestFirmware2 -> None (never guess)
    assert by_id["MF_GEN4_firmware"].latest_version is None

    # Graceful degradation when cloud firmware catalog is unavailable
    hub._latest_firmware = None
    assert by_id["MF_GEN3_firmware"].latest_version is None
    assert by_id["MF_GEN3_firmware"].installed_version == "02.00.0052"

    # Cloud refresh error preserves existing catalog
    hub._latest_firmware = _catalog()

    async def fail_fw() -> LatestFirmwareInfo:
        raise RuntimeError("cloud down")

    hub.async_get_latest_firmware = fail_fw  # type: ignore[method-assign]
    assert await hub.async_refresh_latest_firmware() == _catalog()

    # Listener subscription wired cleanly
    await by_id["MF_GEN3_firmware"].async_added_to_hass()
    assert len(hub._firmware_listeners) == 1

    # Clearing firmwareUrl via full snapshot clears in_progress
    uvc.data = _make_device("MF_UVC", fw="02.00.0043", fw_url="", generation=Generation.GEN3)
    uvc.apply_cloud_shadow_metadata(ShadowState(firmware_url="https://example.com/fw.bin"))
    assert uvc.firmware_update_in_progress is True
    uvc.apply_cloud_shadow_metadata(ShadowState(raw={"firmwareUrl": ""}), full_snapshot=True)
    assert uvc.firmware_update_in_progress is False


async def test_wifi_signal_local_first_fallback_and_cloud_connected_sensor() -> None:
    hass = HomeAssistant()
    entry = _make_entry()
    hub = ModernFormsHub(hass, entry)
    entry.runtime_data = hub

    local_coord = ModernFormsDataUpdateCoordinator(
        hass,
        entry,
        hub=hub,
        client_id="MF_LOCAL",
        device_name="Office",
        host="192.168.16.10",
    )
    local_coord.data = _make_device("MF_LOCAL", generation=Generation.GEN3)

    class FakeLocalApi:
        def __init__(self, *, fail_config: bool = False) -> None:
            self.fail_config = fail_config

        async def update(self, *, full_update: bool = False) -> Device:
            del full_update
            return _make_device("MF_LOCAL", generation=Generation.GEN3)

        async def config(self) -> ConfigInfo:
            if self.fail_config:
                raise ModernFormsConnectionError("config-read unsupported")
            return ConfigInfo(
                device_name="Office",
                protocol="",
                hardware_revision="",
                firmware_version="02.00.0052",
                rf_version="",
                certificate_id="",
                wifi_strength="-50",
            )

    local_coord.modern_forms = FakeLocalApi()  # type: ignore[assignment]
    local_coord.apply_cloud_shadow_metadata(
        ShadowState(wifi_signal="-62", connected=True, fan_gen=3)
    )
    await local_coord._async_update_data()

    gen2_coord = ModernFormsDataUpdateCoordinator(
        hass, entry, hub=hub, client_id="MF_GEN2", device_name="Bedroom"
    )
    gen2_coord.data = _make_device("MF_GEN2", generation=Generation.GEN1_2)
    gen2_coord.apply_cloud_shadow_metadata(
        ShadowState(wifi_signal="82", connected=False, fan_gen=2)
    )

    hub.coordinators = {"MF_LOCAL": local_coord, "MF_GEN2": gen2_coord}

    sensors: list[Any] = []
    await sensor_setup(hass, entry, sensors.extend)
    local_wifi = next(
        s for s in sensors if isinstance(s, ModernFormsWifiSignalSensor) and s._attr_unique_id == "MF_LOCAL_wifi_signal"
    )
    gen2_wifi = next(
        s for s in sensors if isinstance(s, ModernFormsWifiSignalSensor) and s._attr_unique_id == "MF_GEN2_wifi_signal"
    )
    # Local /config-read (-50) takes precedence over cloud shadow (-62)
    assert local_wifi.native_value == -50
    assert local_wifi.device_class == SensorDeviceClass.SIGNAL_STRENGTH
    assert local_wifi.native_unit_of_measurement == SIGNAL_STRENGTH_DECIBELS_MILLIWATT

    # Gen 1/2 percentage unit
    assert gen2_wifi.native_value == 82
    assert gen2_wifi.device_class is None
    assert gen2_wifi.native_unit_of_measurement == PERCENTAGE

    # /config-read failure never breaks local update and keeps cached value
    local_coord.modern_forms = FakeLocalApi(fail_config=True)  # type: ignore[assignment]
    local_coord._last_config_poll_ts = 0.0
    dev = await local_coord._async_update_data()
    assert dev.info.client_id == "MF_LOCAL"
    assert local_wifi.native_value == -50

    # When local update fails and MQTT is down, do not expose stale local/cloud signal
    hub._is_connected = False
    local_coord.last_update_success = False
    assert local_wifi.available is False
    assert local_wifi.native_value is None

    # When local update fails and MQTT is up, live cloud fallback wifiSignal is used
    hub._is_connected = True
    assert local_wifi.available is True
    assert local_wifi.native_value == -62

    # Without cloud wifi signal, stale local /config-read must not leak while offline
    local_coord._cloud_wifi_signal = None
    assert local_wifi.available is False
    assert local_wifi.native_value is None
    local_coord._cloud_wifi_signal = "-62"

    # Per-fan Cloud connected binary sensor
    bin_sensors: list[Any] = []
    await binary_sensor_setup(hass, entry, bin_sensors.extend)
    local_conn = next(
        b for b in bin_sensors if isinstance(b, ModernFormsFanCloudConnectedSensor) and b._attr_unique_id == "MF_LOCAL_cloud_connected"
    )
    gen2_conn = next(
        b for b in bin_sensors if isinstance(b, ModernFormsFanCloudConnectedSensor) and b._attr_unique_id == "MF_GEN2_cloud_connected"
    )
    hub._is_connected = False
    # Local fan's cloud_connected goes unavailable when MQTT push is down
    assert local_conn.available is False
    # Cloud-only fan stays available while REST polling succeeds, unavailable when both fail
    assert gen2_conn.available is True
    assert gen2_conn.is_on is False
    gen2_coord.last_update_success = False
    assert gen2_conn.available is False
    assert gen2_wifi.available is False
    gen2_coord.last_update_success = True

    hub._is_connected = True
    assert local_conn.available is True
    assert local_conn.is_on is True

    # Diagnostic-only cloud push notifies listeners WITHOUT triggering local reconcile
    notified = 0
    local_coord.listeners.append(lambda: None)

    def _on_update() -> None:
        nonlocal notified
        notified += 1

    local_coord.listeners.append(_on_update)
    local_coord.last_update_success = True
    doc = ShadowDocument.from_mqtt_payload(
        "$aws/things/MF_LOCAL/shadow/update/documents",
        json.dumps(
            {
                "previous": {"state": {"reported": {"connected": True, "wifiSignal": "-62"}}},
                "current": {"state": {"reported": {"connected": False, "wifiSignal": "-65"}}},
            }
        ),
    )
    assert doc is not None
    await local_coord.async_handle_cloud_push(doc)
    assert local_coord.cloud_connected is False
    assert local_coord._reconcile_debouncer.call_count == 0
    assert local_coord.last_update_success is True
    assert notified == 1


async def test_adopt_local_ip_promotes_without_reload_and_validates_identity(
    monkeypatch,
) -> None:
    hass = HomeAssistant()
    entry = _make_entry(
        devices={
            "MF_0CDC7EE1AAE4": {
                CONF_CLIENT_ID: "MF_0CDC7EE1AAE4",
                CONF_DEVICE_NAME: "Office",
                CONF_HOST: "",
                CONF_MAC: "",
            }
        }
    )
    hub = ModernFormsHub(hass, entry)
    entry.runtime_data = hub
    entry.add_update_listener(
        lambda _hass, _entry: _hass.async_create_task(_hass.config_entries.async_reload(_entry.entry_id))
        if hub.should_reload_for_entry_update(_entry)
        else None
    )

    coord = ModernFormsDataUpdateCoordinator(
        hass, entry, hub=hub, client_id="MF_0CDC7EE1AAE4", device_name="Office", host=None
    )
    hub.attach_coordinator(coord)

    probe_calls: list[str] = []

    class FakeProbeDevice:
        def __init__(self, host: str, session: Any = None) -> None:
            del session
            self.host = host

        async def update(self, *, full_update: bool = False) -> Device:
            del full_update
            probe_calls.append(self.host)
            if self.host == "192.168.1.99":
                return _make_device("MF_OTHER111111", mac="AA:BB:CC:DD:EE:FF")
            if self.host == "192.168.1.88":
                raise ModernFormsConnectionError("timeout")
            return _make_device("MF_0CDC7EE1AAE4", mac="0C:DC:7E:E1:AA:E4")

        async def config(self) -> ConfigInfo:
            return ConfigInfo(
                device_name="Office",
                protocol="",
                hardware_revision="",
                firmware_version="02.00.0052",
                rf_version="",
                certificate_id="",
                wifi_strength="-55",
            )

    monkeypatch.setattr(
        "custom_components.modern_forms_push.coordinator.ModernFormsDevice",
        FakeProbeDevice,
    )

    # Loopback and non-RFC-1918 public/CGNAT IPs rejected before probing
    assert await coord.async_try_adopt_local_ip("127.0.0.1") is False
    assert await coord.async_try_adopt_local_ip("8.8.8.8") is False
    assert await coord.async_try_adopt_local_ip("100.64.0.1") is False
    assert probe_calls == []

    # Empty probed identity rejected and rate-limited (MF2-06)
    orig_update = FakeProbeDevice.update

    async def empty_id_update(self: Any, *, full_update: bool = False) -> Device:
        del full_update
        probe_calls.append(self.host)
        return _make_device("", mac="")

    FakeProbeDevice.update = empty_id_update  # type: ignore[method-assign]
    assert await coord.async_try_adopt_local_ip("192.168.1.77") is False
    assert await coord.async_try_adopt_local_ip("192.168.1.77") is False
    assert probe_calls == ["192.168.1.77"]
    probe_calls.clear()
    FakeProbeDevice.update = orig_update  # type: ignore[method-assign]

    # Wrong device rejected and rate-limited
    assert await coord.async_try_adopt_local_ip("192.168.1.99") is False
    assert await coord.async_try_adopt_local_ip("192.168.1.99") is False
    assert probe_calls == ["192.168.1.99"]
    assert coord.has_local_connection is False

    # Unreachable IP rate-limited
    assert await coord.async_try_adopt_local_ip("192.168.1.88") is False
    assert await coord.async_try_adopt_local_ip("192.168.1.88") is False
    assert probe_calls == ["192.168.1.99", "192.168.1.88"]

    # Verified IP promotes in place and persists host without triggering reload
    assert await coord.async_try_adopt_local_ip("192.168.16.12") is True
    await asyncio.sleep(0)
    assert coord.has_local_connection is True
    assert coord.host == "192.168.16.12"
    assert coord.wifi_signal_value == -55
    assert entry.data[CONF_DEVICES]["MF_0CDC7EE1AAE4"][CONF_HOST] == "192.168.16.12"
    assert entry.data[CONF_DEVICES]["MF_0CDC7EE1AAE4"][CONF_MAC] == "0C:DC:7E:E1:AA:E4"
    assert hass.config_entries.reloaded == []

    # Diagnostics include new fields without leaking local IP
    hub._latest_firmware = _catalog()
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["cloud_push"]["latest_firmware"]["gen3"] == "02.00.0052"
    assert diag["devices"]["device_1"]["wifi_signal"] == -55
    assert "192.168.16.12" not in json.dumps(diag)


async def test_config_flow_shadow_local_ip_hints_and_zeroconf_precedence(
    monkeypatch,
) -> None:
    class FakeAuth:
        def __init__(self, config: Any, session: Any = None) -> None:
            del config, session

        async def authenticate(self, email: str, password: str) -> AuthTokens:
            del email, password
            return AuthTokens(
                id_token="id", access_token="acc", refresh_token="ref", cognito_username="uuid"
            )

        async def refresh(self, refresh_token: str, *, username: str) -> AuthTokens:
            del refresh_token, username
            return AuthTokens(
                id_token="id", access_token="acc", refresh_token="ref-2", cognito_username="uuid"
            )

        async def get_aws_credentials(self, id_token: str) -> AwsCredentials:
            del id_token
            return AwsCredentials(
                access_key="AK",
                secret_key="SK",
                session_token="ST",
                expiration=datetime.now(timezone.utc) + timedelta(hours=1),
            )

    class FakeClient:
        def __init__(self, auth: Any, session: Any = None) -> None:
            del auth, session

        async def list_devices(self, email: str, creds: Any) -> list[CloudDevice]:
            del email, creds
            return [
                CloudDevice(client_id="MF_ZC111111", device_name="ZC Fan"),
                CloudDevice(client_id="MF_SH222222", device_name="Shadow Fan"),
            ]

        async def get_shadow(self, client_id: str, creds: Any) -> ShadowState:
            del creds
            if client_id == "MF_SH222222":
                return ShadowState(
                    client_id=client_id,
                    local_ip="192.168.16.22",
                    mac="AA:BB:CC:22:22:22",
                )
            return ShadowState(client_id=client_id, local_ip="192.168.16.99")

    async def fake_zc_scan(hass: HomeAssistant, timeout: float = 2.0) -> dict[str, str]:
        del hass, timeout
        return {"ZC111111": "192.168.16.11"}

    monkeypatch.setattr("custom_components.modern_forms_push.config_flow.ModernFormsCloudAuth", FakeAuth)
    monkeypatch.setattr("custom_components.modern_forms_push.config_flow.ModernFormsCloudClient", FakeClient)
    monkeypatch.setattr("custom_components.modern_forms_push.config_flow._async_discover_lan_ips", fake_zc_scan)

    flow = ModernFormsPushFlowHandler()
    flow.hass = HomeAssistant()
    res = await flow.async_step_user({CONF_EMAIL: "user@example.com", CONF_PASSWORD: "pw"})
    assert res["type"] == "form"
    assert res["step_id"] == "devices"
    # Zeroconf wins over shadow hint; shadow fills in missing IP
    assert flow._discovered_devices["MF_ZC111111"][CONF_HOST] == "192.168.16.11"
    assert flow._discovered_devices["MF_SH222222"][CONF_HOST] == "192.168.16.22"
    assert flow._discovered_devices["MF_SH222222"][CONF_MAC] == "AA:BB:CC:22:22:22"

    # Options sync uses the same Zeroconf-first + shadow-fallback logic
    entry = _make_entry(
        devices={
            "MF_ZC111111": {
                CONF_CLIENT_ID: "MF_ZC111111",
                CONF_DEVICE_NAME: "ZC Fan",
                CONF_HOST: "",
                CONF_MAC: "",
            }
        }
    )
    opt_flow = ModernFormsPushOptionsFlow()
    opt_flow.hass = HomeAssistant()
    opt_flow.config_entry = entry
    await opt_flow.async_step_init(
        {
            CONF_LOCAL_POLL_INTERVAL: 5,
            CONF_MQTT_HEARTBEAT_INTERVAL: 60,
            CONF_ENABLE_LOCAL_RECONCILE: True,
            CONF_SYNC_CLOUD_DEVICES: True,
            "ZC Fan (MF_ZC111111)": "",
        }
    )
    assert entry.data[CONF_DEVICES]["MF_SH222222"][CONF_HOST] == "192.168.16.22"
    assert entry.data[CONF_DEVICES]["MF_SH222222"][CONF_MAC] == "AA:BB:CC:22:22:22"


async def test_cloud_unknown_gen_wifi_latch_and_update_non_numeric_mf2_03_05_13() -> None:
    hass = HomeAssistant()
    entry = _make_entry()
    hub = ModernFormsHub(hass, entry)
    entry.runtime_data = hub
    hub._latest_firmware = _catalog()

    coord = ModernFormsDataUpdateCoordinator(
        hass, entry, hub=hub, client_id="MF_UNK", device_name="Unknown Gen"
    )
    sparse = ShadowState.from_dict({"fanOn": True, "firmwareVersion": "02.00.0040"})
    coord.data = Device(
        info_data={"clientId": "MF_UNK", "firmwareVersion": "02.00.0040"},
        state_data={"fanOn": True},
    )
    coord.mark_cloud_bootstrap(sparse)
    assert coord.fan_generation_number is None

    upd = ModernFormsFirmwareUpdateEntity(entry.entry_id, coord)
    assert upd.latest_version is None
    assert upd.version_is_newer("02.00.0052-beta", "02.00.0052") is False
    assert upd.version_is_newer("False", "02.00.0052") is False
    assert upd.device_info["sw_version"] == "02.00.0040"

    wifi = ModernFormsWifiSignalSensor(entry.entry_id, coord)
    assert wifi.available is False
    assert wifi.native_unit_of_measurement is None
    assert wifi.device_class is None
    assert wifi.native_value is None

    # Gen4 cloud metadata resolves to dBm and latches permanently
    coord.apply_cloud_shadow_metadata(ShadowState(fan_gen=4, wifi_signal="-60"))
    assert wifi.available is True
    assert wifi.device_class == SensorDeviceClass.SIGNAL_STRENGTH
    assert wifi.native_unit_of_measurement == SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    assert wifi.native_value == -60

    # Subsequent conflicting metadata does not flip latched dBm back to %
    coord.apply_cloud_shadow_metadata(ShadowState(fan_gen=2, wifi_signal="70"))
    assert wifi.native_unit_of_measurement == SIGNAL_STRENGTH_DECIBELS_MILLIWATT

    hub._last_error = "Timeout reaching 192.168.16.10 for MF_0CDC7EE1AAE4"
    assert "192.168.16.10" not in (hub.sanitized_last_error or "")
    assert "<ip>" in (hub.sanitized_last_error or "")


async def test_sparse_mqtt_push_does_not_suppress_metadata_hydration_mf2_04_11() -> None:
    hass = HomeAssistant()
    entry = _make_entry()
    hub = ModernFormsHub(hass, entry)
    coord = ModernFormsDataUpdateCoordinator(
        hass,
        entry,
        hub=hub,
        client_id="MF_LOCAL",
        device_name="Office",
        host="192.168.16.10",
    )
    coord.data = _make_device("MF_LOCAL", generation=Generation.GEN3)
    hub.coordinators = {"MF_LOCAL": coord}

    # Desired-only /documents push must not populate metadata or flip has_cloud_metadata
    desired_doc = ShadowDocument.from_mqtt_payload(
        "$aws/things/MF_LOCAL/shadow/update/documents",
        json.dumps(
            {
                "previous": {"state": {}},
                "current": {
                    "state": {
                        "desired": {
                            "localIP": "192.168.16.99",
                            "firmwareUrl": "https://example.com/fw.bin",
                        }
                    }
                },
            }
        ),
    )
    assert desired_doc is not None
    await coord.async_handle_cloud_push(desired_doc)
    assert coord.cloud_local_ip is None
    assert coord.firmware_update_in_progress is False
    assert coord.has_cloud_metadata is False

    # Sparse reported /documents push still leaves has_cloud_metadata False
    sparse_doc = ShadowDocument.from_mqtt_payload(
        "$aws/things/MF_LOCAL/shadow/update/documents",
        json.dumps(
            {
                "previous": {"state": {"reported": {"fanOn": False}}},
                "current": {"state": {"reported": {"fanOn": True}}},
            }
        ),
    )
    assert sparse_doc is not None
    await coord.async_handle_cloud_push(sparse_doc)
    assert coord.has_cloud_metadata is False

    fetched: list[str] = []

    async def fake_get_shadow(cid: str) -> ShadowState:
        fetched.append(cid)
        return ShadowState(client_id=cid, connected=True, wifi_signal="-52", fan_gen=3)

    hub.async_get_shadow = fake_get_shadow  # type: ignore[method-assign]
    await hub._async_hydrate_cloud_metadata()
    assert fetched == ["MF_LOCAL"]
    assert coord.has_cloud_metadata is True
    assert coord.cloud_connected is True


async def test_adopt_local_ip_lock_shutdown_race_and_promotion_reload_mf2_07_08_14(
    monkeypatch,
) -> None:
    hass = HomeAssistant()
    entry = _make_entry(
        devices={
            "MF_RACE": {
                CONF_CLIENT_ID: "MF_RACE",
                CONF_DEVICE_NAME: "Race",
                CONF_HOST: "",
                CONF_MAC: "",
            }
        }
    )
    hub = ModernFormsHub(hass, entry)
    entry.runtime_data = hub

    probe_started = asyncio.Event()
    allow_probe_finish = asyncio.Event()
    probe_count = 0

    class SlowProbe:
        def __init__(self, host: str, session: Any = None) -> None:
            del session
            self.host = host

        async def update(self, *, full_update: bool = False) -> Device:
            nonlocal probe_count
            del full_update
            probe_count += 1
            probe_started.set()
            await allow_probe_finish.wait()
            return _make_device("MF_RACE", mac="AA:BB:CC:00:00:01")

        async def config(self) -> ConfigInfo:
            return ConfigInfo(
                device_name="Race",
                protocol="",
                hardware_revision="",
                firmware_version="02.00.0052",
                rf_version="",
                certificate_id="",
                wifi_strength="-55",
            )

    monkeypatch.setattr(
        "custom_components.modern_forms_push.coordinator.ModernFormsDevice",
        SlowProbe,
    )

    coord = ModernFormsDataUpdateCoordinator(
        hass, entry, hub=hub, client_id="MF_RACE", device_name="Race", host=None
    )
    # Expired failure entries are pruned on next probe
    coord._local_ip_probe_failures["192.168.16.200"] = time.monotonic() - 601.0
    hub.attach_coordinator(coord)

    # Case 1: concurrent probes serialize (only 1 HTTP probe runs), and shutdown aborts adoption
    t1 = asyncio.create_task(coord.async_try_adopt_local_ip("192.168.16.50"))
    await probe_started.wait()
    coord._schedule_local_ip_probe("192.168.16.50")
    coord._shutdown = True
    allow_probe_finish.set()
    assert await t1 is False
    assert probe_count == 1
    assert coord.has_local_connection is False
    assert "192.168.16.200" not in coord._local_ip_probe_failures
    await coord.async_shutdown()

    # Case 2: promotion before setup_complete does NOT reload
    coord2 = ModernFormsDataUpdateCoordinator(
        hass, entry, hub=hub, client_id="MF_RACE", device_name="Race", host=None
    )
    hub.attach_coordinator(coord2)
    probe_started.clear()
    allow_probe_finish.set()
    assert await coord2.async_try_adopt_local_ip("192.168.16.50") is True
    await asyncio.sleep(0)
    assert hass.config_entries.reloaded == []

    # Case 3: stale cloud poll finishing after promotion does not overwrite local data
    coord3 = ModernFormsDataUpdateCoordinator(
        hass, entry, hub=hub, client_id="MF_RACE", device_name="Race", host=None
    )
    hub.attach_coordinator(coord3)
    shadow_started = asyncio.Event()
    allow_shadow_finish = asyncio.Event()

    async def slow_shadow(cid: str) -> ShadowState:
        shadow_started.set()
        await allow_shadow_finish.wait()
        return ShadowState(client_id=cid, fan_on=True, fan_speed=6)

    hub.async_get_shadow = slow_shadow  # type: ignore[method-assign]
    poll_task = asyncio.create_task(coord3._async_update_data())
    await shadow_started.wait()
    hub.mark_setup_complete()
    assert await coord3.async_try_adopt_local_ip("192.168.16.51") is True
    allow_shadow_finish.set()
    poll_result = await poll_task
    assert poll_result is coord3.data
    assert coord3._bootstrapped_from_cloud is False
    await asyncio.sleep(0)
    # Promotion after setup_complete scheduled exactly one reload
    assert hass.config_entries.reloaded == ["hub-1"]

    # Case 4: mere IP change on already-local coordinator does NOT reload
    hass.config_entries.reloaded.clear()
    hub._reload_scheduled = False
    assert await coord3.async_try_adopt_local_ip("192.168.16.52") is True
    await asyncio.sleep(0)
    assert hass.config_entries.reloaded == []
