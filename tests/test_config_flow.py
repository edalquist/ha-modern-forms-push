from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from aiomodernforms import ModernFormsEmptyResponseError
from aiomodernforms.models import Device, Generation
from aiomodernforms_cloud.exceptions import ModernFormsAuthError, ModernFormsConnectionError
from aiomodernforms_cloud.models import AuthTokens, AwsCredentials, CloudDevice
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_HOST, CONF_MAC, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from custom_components.modern_forms_push import _async_update_options
from custom_components.modern_forms_push.config_flow import (
    ModernFormsPushFlowHandler,
    ModernFormsPushOptionsFlow,
    _extract_mac_suffix,
    _extract_zeroconf_mac,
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
from custom_components.modern_forms_push.hub import ModernFormsHub


def test_extract_mac_suffix_and_zeroconf_mac_mf08_mf31() -> None:
    assert _extract_mac_suffix("wac_0cdc7ee1aae4._easylink._tcp.local.") == "0CDC7EE1AAE4"
    assert _extract_mac_suffix("mf_fan_e1aae4._easylink._tcp.local.") == "E1AAE4"
    assert _extract_mac_suffix("LivingRoom-MF_0CDC7EE1AAE4._easylink._tcp.local.") == "0CDC7EE1AAE4"
    # Non-Modern Forms trailing hex must be rejected
    assert _extract_mac_suffix("printer_deadbeef._easylink._tcp.local.") is None
    assert _extract_mac_suffix("other_device_123456._easylink._tcp.local.") is None

    # Case-insensitive TXT mac extraction
    assert _extract_zeroconf_mac({"MAC": "0C:DC:7E:E1:AA:E4"}) == "0C:DC:7E:E1:AA:E4"
    assert _extract_zeroconf_mac({b"Mac": b"0c:dc:7e:e1:aa:e4"}) == "0c:dc:7e:e1:aa:e4"


async def test_zeroconf_updates_ip_with_single_reload_and_unique_id_mf08() -> None:
    hass = HomeAssistant()
    entry = ConfigEntry(
        entry_id="hub-1",
        data={
            CONF_EMAIL: "user@example.com",
            CONF_REFRESH_TOKEN: "ref-1",
            CONF_COGNITO_USERNAME: "uuid-1",
            CONF_DEVICES: {
                "MF_0CDC7EE1AAE4": {
                    CONF_CLIENT_ID: "MF_0CDC7EE1AAE4",
                    CONF_DEVICE_NAME: "Office",
                    CONF_HOST: "192.168.1.50",
                    CONF_MAC: "",
                }
            },
        },
    )
    hub = ModernFormsHub(hass, entry)
    entry.runtime_data = hub
    entry.add_update_listener(_async_update_options)

    flow = ModernFormsPushFlowHandler()
    flow.hass = hass
    flow._entries = [entry]

    result = await flow.async_step_zeroconf(
        ZeroconfServiceInfo(
            host="192.168.1.77",
            name="wac_0cdc7ee1aae4._easylink._tcp.local.",
            properties={"MAC": "0C:DC:7E:E1:AA:E4"},
        )
    )
    await asyncio.sleep(0)

    assert result == {"type": "abort", "reason": "already_configured"}
    assert flow.unique_id == "MF_0CDC7EE1AAE4"
    assert entry.data[CONF_DEVICES]["MF_0CDC7EE1AAE4"][CONF_HOST] == "192.168.1.77"
    assert entry.data[CONF_DEVICES]["MF_0CDC7EE1AAE4"][CONF_MAC] == "0C:DC:7E:E1:AA:E4"
    # Exactly ONE reload (not two)
    assert hass.config_entries.reloaded == ["hub-1"]


async def test_devices_step_rejects_wrong_device_and_handles_modernforms_error_mf19(
    monkeypatch,
) -> None:
    class FakeLocalDevice:
        def __init__(self, host: str, session: Any = None) -> None:
            del session
            self.host = host
            self.info = Device(
                info_data={
                    "clientId": "MF_OTHER999999",
                    "mac": "AA:BB:CC:DD:EE:FF",
                    "deviceName": "Wrong Fan",
                },
                state_data={},
                generation=Generation.GEN1_2,
            ).info

        async def update(self) -> Any:
            if self.host == "192.168.1.2":
                raise ModernFormsEmptyResponseError("empty")
            return self

    monkeypatch.setattr(
        "custom_components.modern_forms_push.config_flow.ModernFormsDevice",
        FakeLocalDevice,
    )

    flow = ModernFormsPushFlowHandler()
    flow.hass = HomeAssistant()
    flow._email = "user@example.com"
    flow._refresh_token = "ref-1"
    flow._cognito_username = "uuid-1"
    flow._discovered_devices = {
        "MF_0CDC7EE1AAE4": {
            CONF_CLIENT_ID: "MF_0CDC7EE1AAE4",
            CONF_DEVICE_NAME: "Office",
            CONF_HOST: "",
            CONF_MAC: "",
        }
    }

    field_key = "Office (MF_0CDC7EE1AAE4) — Local IP"
    res_wrong = await flow.async_step_devices({field_key: "192.168.1.99"})
    assert res_wrong["type"] == "form"
    assert res_wrong["errors"][field_key] == "wrong_device"

    res_empty = await flow.async_step_devices({field_key: "192.168.1.2"})
    assert res_empty["type"] == "form"
    assert res_empty["errors"][field_key] == "cannot_connect"


async def test_devices_step_rejects_empty_probed_identity_mf2_06(
    monkeypatch,
) -> None:
    class EmptyIdDevice:
        def __init__(self, host: str, session: Any = None) -> None:
            del host, session
            self.info = Device(
                info_data={"clientId": "", "mac": "", "deviceName": "Mystery"},
                state_data={},
                generation=Generation.GEN1_2,
            ).info

        async def update(self) -> Any:
            return self

    monkeypatch.setattr(
        "custom_components.modern_forms_push.config_flow.ModernFormsDevice",
        EmptyIdDevice,
    )

    flow = ModernFormsPushFlowHandler()
    flow.hass = HomeAssistant()
    flow._email = "user@example.com"
    flow._refresh_token = "ref-1"
    flow._cognito_username = "uuid-1"
    flow._discovered_devices = {
        "MF_0CDC7EE1AAE4": {
            CONF_CLIENT_ID: "MF_0CDC7EE1AAE4",
            CONF_DEVICE_NAME: "Office",
            CONF_HOST: "",
            CONF_MAC: "",
        }
    }

    field_key = "Office (MF_0CDC7EE1AAE4) — Local IP"
    res = await flow.async_step_devices({field_key: "192.168.1.55"})
    assert res["type"] == "form"
    assert res["errors"][field_key] == "wrong_device"


async def test_zeroconf_rejects_non_rfc1918_host_mf2_14() -> None:
    hass = HomeAssistant()
    entry = ConfigEntry(
        entry_id="hub-1",
        data={
            CONF_EMAIL: "user@example.com",
            CONF_REFRESH_TOKEN: "ref-1",
            CONF_COGNITO_USERNAME: "uuid-1",
            CONF_DEVICES: {
                "MF_0CDC7EE1AAE4": {
                    CONF_CLIENT_ID: "MF_0CDC7EE1AAE4",
                    CONF_DEVICE_NAME: "Office",
                    CONF_HOST: "192.168.1.50",
                    CONF_MAC: "",
                }
            },
        },
    )
    flow = ModernFormsPushFlowHandler()
    flow.hass = hass
    flow._entries = [entry]

    res = await flow.async_step_zeroconf(
        ZeroconfServiceInfo(
            host="8.8.8.8",
            name="wac_0cdc7ee1aae4._easylink._tcp.local.",
            properties={"MAC": "0C:DC:7E:E1:AA:E4"},
        )
    )
    assert res == {"type": "abort", "reason": "cannot_connect"}
    assert entry.data[CONF_DEVICES]["MF_0CDC7EE1AAE4"][CONF_HOST] == "192.168.1.50"


async def test_options_flow_persists_rotated_token_single_reload_and_error_handling_mf07_mf19_mf29(
    monkeypatch,
) -> None:
    class FakeAuth:
        def __init__(self, config: Any, session: Any = None) -> None:
            del config, session

        async def refresh(self, refresh_token: str, *, username: str) -> AuthTokens:
            del refresh_token, username
            if fail_mode["auth"]:
                raise ModernFormsAuthError("expired")
            return AuthTokens(
                id_token="id-new",
                access_token="acc-new",
                refresh_token="ref-rotated-opt",
                cognito_username="uuid-rotated",
            )

        async def get_aws_credentials(self, id_token: str) -> AwsCredentials:
            del id_token
            return AwsCredentials(
                access_key="AKIA",
                secret_key="SEC",
                session_token="TOK",
                expiration=datetime.now(UTC) + timedelta(hours=1),
            )

    class FakeClient:
        def __init__(self, auth: Any, session: Any = None) -> None:
            del auth, session

        async def list_devices(self, email: str, creds: Any) -> list[CloudDevice]:
            del email, creds
            return [
                CloudDevice(client_id="MF_0CDC7EE1AAE4", device_name="Office"),
                CloudDevice(client_id="MF_NEWFAN000001", device_name="Patio"),
            ]

    async def fake_discover(hass: Any, timeout: float = 0) -> dict[str, str]:
        del hass, timeout
        return {}

    fail_mode = {"auth": False}
    monkeypatch.setattr(
        "custom_components.modern_forms_push.config_flow.ModernFormsCloudAuth",
        FakeAuth,
    )
    monkeypatch.setattr(
        "custom_components.modern_forms_push.config_flow.ModernFormsCloudClient",
        FakeClient,
    )
    monkeypatch.setattr(
        "custom_components.modern_forms_push.config_flow._async_discover_lan_ips",
        fake_discover,
    )

    hass = HomeAssistant()
    entry = ConfigEntry(
        entry_id="hub-1",
        data={
            CONF_EMAIL: "user@example.com",
            CONF_REFRESH_TOKEN: "ref-old",
            CONF_COGNITO_USERNAME: "uuid-old",
            CONF_DEVICES: {
                "MF_0CDC7EE1AAE4": {
                    CONF_CLIENT_ID: "MF_0CDC7EE1AAE4",
                    CONF_DEVICE_NAME: "Office",
                    CONF_HOST: "",
                    CONF_MAC: "",
                }
            },
        },
        options={
            CONF_LOCAL_POLL_INTERVAL: 5,
            CONF_MQTT_HEARTBEAT_INTERVAL: 60,
            CONF_ENABLE_LOCAL_RECONCILE: True,
        },
    )
    hub = ModernFormsHub(hass, entry)
    entry.runtime_data = hub
    entry.add_update_listener(_async_update_options)

    # MF-29: OptionsFlow takes no __init__ args
    opt_flow = ModernFormsPushFlowHandler.async_get_options_flow(entry)
    assert isinstance(opt_flow, ModernFormsPushOptionsFlow)
    opt_flow.hass = hass
    opt_flow.config_entry = entry

    # MF-19 & MF-29: auth failure returns invalid_auth and preserves non-IP inputs
    fail_mode["auth"] = True
    err_res = await opt_flow.async_step_init(
        {
            CONF_LOCAL_POLL_INTERVAL: 12,
            CONF_MQTT_HEARTBEAT_INTERVAL: 90,
            CONF_ENABLE_LOCAL_RECONCILE: False,
            CONF_SYNC_CLOUD_DEVICES: True,
            "Office (MF_0CDC7EE1AAE4) — Local IP": "",
        }
    )
    assert err_res["type"] == "form"
    assert err_res["errors"]["base"] == "invalid_auth"
    schema_defaults = {k.schema: k.default for k in err_res["data_schema"].schema}
    assert schema_defaults[CONF_LOCAL_POLL_INTERVAL] == 12
    assert schema_defaults[CONF_MQTT_HEARTBEAT_INTERVAL] == 90
    assert schema_defaults[CONF_ENABLE_LOCAL_RECONCILE] is False

    # MF-07: sync persists rotated refresh_token + cognito_username and triggers ONE reload
    fail_mode["auth"] = False
    ok_res = await opt_flow.async_step_init(
        {
            CONF_LOCAL_POLL_INTERVAL: 12,
            CONF_MQTT_HEARTBEAT_INTERVAL: 90,
            CONF_ENABLE_LOCAL_RECONCILE: False,
            CONF_SYNC_CLOUD_DEVICES: True,
            "Office (MF_0CDC7EE1AAE4) — Local IP": "",
        }
    )
    await asyncio.sleep(0)
    assert ok_res["type"] == "create_entry"
    assert entry.data[CONF_REFRESH_TOKEN] == "ref-rotated-opt"
    assert entry.data[CONF_COGNITO_USERNAME] == "uuid-rotated"
    assert "MF_NEWFAN000001" in entry.data[CONF_DEVICES]
    assert hass.config_entries.reloaded == ["hub-1"]


async def test_reconfigure_flow_updates_tokens_mf30(monkeypatch) -> None:
    class FakeAuth:
        def __init__(self, config: Any, session: Any = None) -> None:
            del config, session

        async def authenticate(self, email: str, password: str) -> AuthTokens:
            del email
            if password == "bad":
                raise ModernFormsAuthError("bad creds")
            if password == "offline":
                raise ModernFormsConnectionError("offline")
            return AuthTokens(
                id_token="id-reconf",
                access_token="acc-reconf",
                refresh_token="ref-reconf",
                cognito_username="uuid-reconf",
            )

    monkeypatch.setattr(
        "custom_components.modern_forms_push.config_flow.ModernFormsCloudAuth",
        FakeAuth,
    )

    hass = HomeAssistant()
    entry = ConfigEntry(
        entry_id="hub-1",
        data={
            CONF_EMAIL: "user@example.com",
            CONF_REFRESH_TOKEN: "ref-old",
            CONF_COGNITO_USERNAME: "uuid-old",
            CONF_DEVICES: {},
        },
    )
    flow = ModernFormsPushFlowHandler()
    flow.hass = hass
    flow._reconfigure_entry_obj = entry

    bad = await flow.async_step_reconfigure({CONF_PASSWORD: "bad"})
    assert bad["errors"]["base"] == "invalid_auth"

    offline = await flow.async_step_reconfigure({CONF_PASSWORD: "offline"})
    assert offline["errors"]["base"] == "cannot_connect"

    ok = await flow.async_step_reconfigure({CONF_PASSWORD: "good"})
    assert ok == {"type": "abort", "reason": "reconfigure_successful"}
    assert entry.data[CONF_REFRESH_TOKEN] == "ref-reconf"
    assert entry.data[CONF_COGNITO_USERNAME] == "uuid-reconf"


async def test_discover_lan_ips_probes_concurrently_and_reads_txt_mac_mf31(
    monkeypatch,
) -> None:
    from zeroconf import ServiceStateChange

    from custom_components.modern_forms_push import config_flow as cf_mod

    class FakeBrowser:
        def __init__(self, zc: Any, service_type: str, handlers: list[Any]) -> None:
            del zc
            for name in (
                "wac_0cdc7ee1aae4._easylink._tcp.local.",
                "mf_fan_aabbcc._easylink._tcp.local.",
            ):
                for h in handlers:
                    h(None, service_type, name, ServiceStateChange.Added)

        async def async_cancel(self) -> None:
            return None

    in_flight = 0
    max_concurrent = 0

    class FakeServiceInfo:
        def __init__(self, service_type: str, name: str) -> None:
            del service_type
            self.name = name
            self.properties = (
                {b"MAC": b"0C:DC:7E:E1:AA:E4"} if "wac_" in name else {}
            )

        async def async_request(self, zc: Any, timeout: int) -> bool:
            nonlocal in_flight, max_concurrent
            del zc, timeout
            in_flight += 1
            max_concurrent = max(max_concurrent, in_flight)
            await asyncio.sleep(0.02)
            in_flight -= 1
            return True

        def parsed_addresses(self, version: Any = None) -> list[str]:
            del version
            return ["192.168.1.50"] if "wac_" in self.name else ["192.168.1.51"]

    class FakeAioZc:
        zeroconf = object()

    async def fake_get_zc(hass: Any) -> Any:
        del hass
        return FakeAioZc()

    monkeypatch.setattr(cf_mod, "async_get_async_instance", fake_get_zc)
    monkeypatch.setattr(cf_mod, "AsyncServiceBrowser", FakeBrowser)
    monkeypatch.setattr(cf_mod, "AsyncServiceInfo", FakeServiceInfo)

    found = await cf_mod._async_discover_lan_ips(HomeAssistant(), timeout=0.0)
    assert max_concurrent == 2
    assert found == {
        "0CDC7EE1AAE4": "192.168.1.50",
        "AABBCC": "192.168.1.51",
    }


async def test_devices_and_options_allow_editing_name_and_catch_invalid_host(
    monkeypatch,
) -> None:
    from custom_components.modern_forms_push.coordinator import (
        ModernFormsDataUpdateCoordinator,
    )

    class FakeLocalDevice:
        def __init__(self, host: str, session: Any = None) -> None:
            del session
            self.host = host
            self.info = Device(
                info_data={
                    "clientId": "MF_0CDC7EE1AAE4",
                    "mac": "0C:DC:7E:E1:AA:E4",
                    "deviceName": "Firmware Name",
                },
                state_data={},
                generation=Generation.GEN1_2,
            ).info

        async def update(self) -> Any:
            if " " in self.host:
                raise ValueError(f"Host {self.host!r} cannot contain ' '")
            return self

    monkeypatch.setattr(
        "custom_components.modern_forms_push.config_flow.ModernFormsDevice",
        FakeLocalDevice,
    )

    hass = HomeAssistant()
    flow = ModernFormsPushFlowHandler()
    flow.hass = hass
    flow._email = "user@example.com"
    flow._refresh_token = "ref-1"
    flow._cognito_username = "uuid-1"
    flow._discovered_devices = {
        "MF_0CDC7EE1AAE4": {
            CONF_CLIENT_ID: "MF_0CDC7EE1AAE4",
            CONF_DEVICE_NAME: "Hendrik's Room",
            CONF_HOST: "192.168.16.12",
            CONF_MAC: "",
        }
    }

    name_key = "Hendrik's Room (MF_0CDC7EE1AAE4) — Name"
    host_key = "Hendrik's Room (MF_0CDC7EE1AAE4) — Local IP"

    # Invalid host (ValueError from yarl) returns invalid_host and preserves inputs
    bad_res = await flow.async_step_devices(
        {name_key: "Kids Bedroom", host_key: "Hendrik's Room"}
    )
    assert bad_res["type"] == "form"
    assert bad_res["errors"][host_key] == "invalid_host"
    bad_defaults = {k.schema: k.default for k in bad_res["data_schema"].schema}
    assert bad_defaults[name_key] == "Kids Bedroom"
    assert bad_defaults[host_key] == "Hendrik's Room"

    # Valid host + custom name persists custom name (not overwritten by firmware name)
    ok_res = await flow.async_step_devices(
        {name_key: "Kids Bedroom", host_key: "192.168.16.12"}
    )
    assert ok_res["type"] == "create_entry"
    saved = ok_res["data"][CONF_DEVICES]["MF_0CDC7EE1AAE4"]
    assert saved[CONF_DEVICE_NAME] == "Kids Bedroom"
    assert saved[CONF_HOST] == "192.168.16.12"
    assert saved[CONF_MAC] == "0C:DC:7E:E1:AA:E4"

    # Coordinator prefers configured display name over firmware device_name
    entry = ConfigEntry(entry_id="hub-1", data=ok_res["data"])
    hub = ModernFormsHub(hass, entry)
    coord = ModernFormsDataUpdateCoordinator(
        hass,
        entry,
        hub=hub,
        client_id="MF_0CDC7EE1AAE4",
        device_name="Kids Bedroom",
        host="192.168.16.12",
    )
    coord.data = Device(
        info_data={"clientId": "MF_0CDC7EE1AAE4", "deviceName": "Firmware Name"},
        state_data={},
        generation=Generation.GEN1_2,
    )
    assert coord.device_name == "Kids Bedroom"

    # Options flow catches invalid_host and preserves edited name/host on re-render
    entry.runtime_data = hub
    entry.add_update_listener(_async_update_options)
    opt_flow = ModernFormsPushFlowHandler.async_get_options_flow(entry)
    opt_flow.hass = hass
    opt_flow.config_entry = entry

    opt_name_key = "Kids Bedroom (MF_0CDC7EE1AAE4) — Name"
    opt_host_key = "Kids Bedroom (MF_0CDC7EE1AAE4) — Local IP"
    opt_bad = await opt_flow.async_step_init(
        {
            CONF_LOCAL_POLL_INTERVAL: 5,
            CONF_MQTT_HEARTBEAT_INTERVAL: 60,
            CONF_ENABLE_LOCAL_RECONCILE: True,
            CONF_SYNC_CLOUD_DEVICES: False,
            opt_name_key: "Guest Room",
            opt_host_key: "Bad Host",
        }
    )
    assert opt_bad["type"] == "form"
    assert opt_bad["errors"][opt_host_key] == "invalid_host"
    opt_bad_defaults = {k.schema: k.default for k in opt_bad["data_schema"].schema}
    assert opt_bad_defaults[opt_name_key] == "Guest Room"
    assert opt_bad_defaults[opt_host_key] == "Bad Host"

    # Valid rename in options flow persists CONF_DEVICE_NAME and triggers reload
    opt_ok = await opt_flow.async_step_init(
        {
            CONF_LOCAL_POLL_INTERVAL: 5,
            CONF_MQTT_HEARTBEAT_INTERVAL: 60,
            CONF_ENABLE_LOCAL_RECONCILE: True,
            CONF_SYNC_CLOUD_DEVICES: False,
            opt_name_key: "Guest Room",
            opt_host_key: "192.168.16.12",
        }
    )
    await asyncio.sleep(0)
    assert opt_ok["type"] == "create_entry"
    assert entry.data[CONF_DEVICES]["MF_0CDC7EE1AAE4"][CONF_DEVICE_NAME] == "Guest Room"
    assert hass.config_entries.reloaded == ["hub-1"]
