from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from typing import Any

import pytest

from aiomodernforms.models import Device, Generation
from aiomodernforms_cloud.exceptions import (
    ModernFormsAuthError,
    ModernFormsAuthorizationError,
    ModernFormsConnectionError,
)
from aiomodernforms_cloud.models import AuthTokens, AwsCredentials, ShadowDocument, ShadowState

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.modern_forms_push import (
    PLATFORMS,
    async_setup,
    async_setup_entry,
    async_unload_entry,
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
    DOMAIN,
)
from custom_components.modern_forms_push.coordinator import (
    ModernFormsDataUpdateCoordinator,
)
from custom_components.modern_forms_push.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.modern_forms_push import hub as hub_mod
from custom_components.modern_forms_push.hub import ModernFormsHub


class _FakePushClient:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs
        self.refresh_token = "ref-initial"
        self.cognito_username = "uuid-initial"
        self.device_cbs: dict[str, Any] = {}
        self.conn_cbs: list[Any] = []
        self.auth_cbs: list[Any] = []
        self.token_cbs: list[Any] = []
        self.update_tokens_calls: list[tuple[str, str | None]] = []
        self.started = False
        self.stopped = False

    def register_device(self, client_id: str, cb: Any):
        self.device_cbs[client_id] = cb
        return lambda: self.device_cbs.pop(client_id, None)

    def register_connection_listener(self, cb: Any, *, emit_current: bool = False):
        del emit_current
        self.conn_cbs.append(cb)
        return lambda: None

    def register_auth_error_listener(self, cb: Any):
        self.auth_cbs.append(cb)
        return lambda: None

    def register_token_listener(self, cb: Any):
        self.token_cbs.append(cb)
        return lambda: None

    def update_tokens(
        self, refresh_token: str, cognito_username: str | None = None
    ) -> None:
        self.refresh_token = refresh_token
        if cognito_username is not None:
            self.cognito_username = cognito_username
        self.update_tokens_calls.append((refresh_token, cognito_username))

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True


def _make_entry(devices: dict[str, dict[str, str]] | None = None) -> ConfigEntry:
    return ConfigEntry(
        entry_id="hub-1",
        title="Modern Forms (secret@example.com)",
        unique_id="secret@example.com",
        data={
            "email": "secret@example.com",
            CONF_REFRESH_TOKEN: "ref-secret-token",
            CONF_COGNITO_USERNAME: "cognito-uuid-secret",
            CONF_DEVICES: devices or {},
        },
        options={
            CONF_LOCAL_POLL_INTERVAL: 5,
            CONF_MQTT_HEARTBEAT_INTERVAL: 60,
            CONF_ENABLE_LOCAL_RECONCILE: True,
        },
    )


async def test_async_setup_registers_four_services() -> None:
    hass = HomeAssistant()
    assert await async_setup(hass, {}) is True
    assert len(hass.registered_services) == 4
    assert {s["domain"] for s in hass.registered_services} == {DOMAIN}
    assert {s["service"] for s in hass.registered_services} == {
        "set_fan_sleep_timer",
        "clear_fan_sleep_timer",
        "set_light_sleep_timer",
        "clear_light_sleep_timer",
    }


async def test_setup_and_unload_entry_returns_true_and_no_reload_on_token_persist(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "custom_components.modern_forms_push.hub.ModernFormsCloudPushClient",
        _FakePushClient,
    )
    hass = HomeAssistant()
    entry = _make_entry(devices={})

    assert await async_setup_entry(hass, entry) is True
    hub: ModernFormsHub = entry.runtime_data
    assert hub.hub_device_id == "dev-1"
    assert hass.config_entries.forwarded == [("hub-1", PLATFORMS)]
    assert hub._push.started is True  # type: ignore[attr-defined]

    # MF-02: Persisting rotated refresh_token does NOT trigger reload.
    hub._refresh_token = "ref-rotated-1"
    hub._persist_refresh_token_if_changed()
    await asyncio.sleep(0)
    assert entry.data[CONF_REFRESH_TOKEN] == "ref-rotated-1"
    assert hass.config_entries.reloaded == []

    # MF-01 & MF-02: Unloading returns True (not None) and token persist in async_stop does NOT reload.
    hub._refresh_token = "ref-rotated-on-stop"
    unload_result = await async_unload_entry(hass, entry)
    await asyncio.sleep(0)
    assert unload_result is True
    assert hub._push.stopped is True  # type: ignore[attr-defined]
    assert hass.config_entries.reloaded == []


async def test_update_listener_reloads_once_when_options_or_devices_change(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "custom_components.modern_forms_push.hub.ModernFormsCloudPushClient",
        _FakePushClient,
    )
    hass = HomeAssistant()
    entry = _make_entry(devices={})
    await async_setup_entry(hass, entry)

    # Changing options triggers reload once
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_LOCAL_POLL_INTERVAL: 10,
            CONF_MQTT_HEARTBEAT_INTERVAL: 60,
            CONF_ENABLE_LOCAL_RECONCILE: True,
        },
    )
    await asyncio.sleep(0)
    assert hass.config_entries.reloaded == ["hub-1"]


async def test_setup_entry_stops_hub_if_platform_forwarding_fails(monkeypatch) -> None:
    monkeypatch.setattr(
        "custom_components.modern_forms_push.hub.ModernFormsCloudPushClient",
        _FakePushClient,
    )
    hass = HomeAssistant()
    hass.config_entries.forward_error = RuntimeError("platform boom")
    entry = _make_entry(devices={})

    with pytest.raises(RuntimeError, match="platform boom"):
        await async_setup_entry(hass, entry)

    hub: ModernFormsHub = entry.runtime_data
    assert hub._push.started is False  # type: ignore[attr-defined]
    assert hub._push.stopped is True  # type: ignore[attr-defined]


async def test_initialize_devices_raises_not_ready_and_auth_failed(monkeypatch) -> None:
    monkeypatch.setattr(
        "custom_components.modern_forms_push.hub.ModernFormsCloudPushClient",
        _FakePushClient,
    )

    devices_cfg = {
        "MF_0CDC7EE1AAE4": {
            CONF_CLIENT_ID: "MF_0CDC7EE1AAE4",
            CONF_DEVICE_NAME: "Office",
            "host": "192.168.1.99",
            "mac": "",
        }
    }

    # Case 1: local and cloud both fail with connection errors -> ConfigEntryNotReady
    hass = HomeAssistant()
    entry = _make_entry(devices=devices_cfg)
    hub = ModernFormsHub(hass, entry)

    async def _fail_local(self):
        raise RuntimeError("lan down")

    async def _fail_cloud_conn(cid: str):
        raise ModernFormsConnectionError("cloud down")

    monkeypatch.setattr(
        ModernFormsDataUpdateCoordinator,
        "async_config_entry_first_refresh",
        _fail_local,
    )
    hub.async_get_shadow = _fail_cloud_conn  # type: ignore[method-assign]

    with pytest.raises(ConfigEntryNotReady):
        await hub.async_initialize_devices()

    # Case 2: cloud bootstrap fails with ModernFormsAuthError -> ConfigEntryAuthFailed
    async def _fail_cloud_auth(cid: str):
        raise ModernFormsAuthError("revoked")

    hub.async_get_shadow = _fail_cloud_auth  # type: ignore[method-assign]
    with pytest.raises(ConfigEntryAuthFailed):
        await hub.async_initialize_devices()


async def test_hub_async_stop_cancels_inflight_push_and_skips_schedule_refresh(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "custom_components.modern_forms_push.hub.ModernFormsCloudPushClient",
        _FakePushClient,
    )
    hass = HomeAssistant()
    entry = _make_entry()
    hub = ModernFormsHub(hass, entry)

    coord = ModernFormsDataUpdateCoordinator(
        hass,
        entry,
        hub=hub,
        client_id="MF_0CDC7EE1AAE4",
        device_name="Office",
        host="192.168.1.50",
    )
    coord.data = Device(
        info_data={"clientId": "MF_0CDC7EE1AAE4", "deviceName": "Office"},
        state_data={"fanOn": False, "fanSpeed": 1},
        generation=Generation.GEN1_2,
    )
    hub.attach_coordinator(coord)
    for cb in hub._push.conn_cbs:  # type: ignore[attr-defined]
        cb(True, None)
    assert coord.schedule_refresh_calls == 0

    # Dispatch a push immediately before stopping (MF-20)
    hub._push.device_cbs["MF_0CDC7EE1AAE4"](  # type: ignore[attr-defined]
        ShadowDocument(
            client_id="MF_0CDC7EE1AAE4",
            topic="$aws/things/MF_0CDC7EE1AAE4/shadow/update/documents",
            previous=None,
            current=ShadowState(fan_on=True, fan_speed=5),
        )
    )
    await hub.async_stop()
    await asyncio.sleep(0.32)

    # MF-25: teardown must NOT call _schedule_refresh
    assert coord.schedule_refresh_calls == 0
    # MF-20: cancelled push must never trigger refresh after shutdown
    assert coord.refresh_requests == 0


async def test_creds_lock_prevents_concurrent_refresh_stampede(monkeypatch) -> None:
    monkeypatch.setattr(
        "custom_components.modern_forms_push.hub.ModernFormsCloudPushClient",
        _FakePushClient,
    )
    hass = HomeAssistant()
    entry = _make_entry()
    hub = ModernFormsHub(hass, entry)

    refresh_calls = 0

    async def fake_refresh(refresh_token: str, *, username: str) -> AuthTokens:
        nonlocal refresh_calls
        refresh_calls += 1
        await asyncio.sleep(0.05)
        return AuthTokens(
            id_token="id-1",
            access_token="acc-1",
            refresh_token="ref-new",
            cognito_username=username,
        )

    async def fake_aws_creds(
        id_token: str, *, identity_id: str | None = None
    ) -> AwsCredentials:
        del id_token, identity_id
        return AwsCredentials(
            access_key="AKIA_TEST",
            secret_key="SECRET",
            session_token="TOKEN",
            expiration=datetime.now(timezone.utc) + timedelta(hours=1),
        )

    hub._auth.refresh = fake_refresh  # type: ignore[method-assign]
    hub._auth.get_aws_credentials = fake_aws_creds  # type: ignore[method-assign]

    results = await asyncio.gather(
        hub._async_get_credentials(),
        hub._async_get_credentials(),
        hub._async_get_credentials(),
    )
    assert refresh_calls == 1
    assert len({r.access_key for r in results}) == 1
    # MF-06: rotated token propagated back into push client
    fake_push: _FakePushClient = hub._push  # type: ignore[assignment]
    assert fake_push.update_tokens_calls == [("ref-new", "cognito-uuid-secret")]


async def test_authorization_error_retries_once_without_reauth_vs_auth_error_mf13(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "custom_components.modern_forms_push.hub.ModernFormsCloudPushClient",
        _FakePushClient,
    )
    hass = HomeAssistant()
    entry = _make_entry()
    hub = ModernFormsHub(hass, entry)

    cred_calls = 0

    async def fake_get_creds(*, force_refresh: bool = False) -> AwsCredentials:
        nonlocal cred_calls
        cred_calls += 1
        return AwsCredentials(
            access_key=f"AKIA_{cred_calls}",
            secret_key="SEC",
            session_token=f"TOK_{cred_calls}",
            expiration=datetime.now(timezone.utc) + timedelta(hours=1),
        )

    hub._async_get_credentials = fake_get_creds  # type: ignore[method-assign]

    # Case 1: transient 403/401 ModernFormsAuthorizationError -> retries once, succeeds, NO reauth
    shadow_attempts = 0

    async def flaky_get_shadow(client_id: str, creds: AwsCredentials) -> ShadowState:
        nonlocal shadow_attempts
        shadow_attempts += 1
        if shadow_attempts == 1:
            raise ModernFormsAuthorizationError("iotdata HTTP 403: expired STS")
        return ShadowState(client_id=client_id, fan_on=True, fan_speed=3)

    hub._cloud_client.get_shadow = flaky_get_shadow  # type: ignore[method-assign]
    shadow = await hub.async_get_shadow("MF_0CDC7EE1AAE4")
    assert shadow.fan_speed == 3
    assert shadow_attempts == 2
    assert cred_calls == 2
    assert entry.reauth_started is False

    # Case 2: persistent ModernFormsAuthorizationError on cloud-only poll -> UpdateFailed, NO reauth
    async def always_403(client_id: str, creds: AwsCredentials) -> ShadowState:
        del client_id, creds
        raise ModernFormsAuthorizationError("iotdata HTTP 403: IAM denied")

    hub._cloud_client.get_shadow = always_403  # type: ignore[method-assign]
    cloud_coord = ModernFormsDataUpdateCoordinator(
        hass, entry, hub=hub, client_id="MF_CLOUD1", device_name="Cloud Fan", host=None
    )
    with pytest.raises(UpdateFailed):
        await cloud_coord._async_update_data()
    assert entry.reauth_started is False

    # Case 3: true Cognito ModernFormsAuthError on cloud-only poll -> starts reauth & ConfigEntryAuthFailed
    async def cognito_revoked(*, force_refresh: bool = False) -> AwsCredentials:
        del force_refresh
        raise ModernFormsAuthError("NotAuthorizedException: revoked")

    hub._async_get_credentials = cognito_revoked  # type: ignore[method-assign]
    with pytest.raises(ConfigEntryAuthFailed):
        await cloud_coord._async_update_data()
    assert entry.reauth_started is True

    # Case 4: true Cognito ModernFormsAuthError on cloud-only command -> triggers reauth + HomeAssistantError
    entry.reauth_started = False
    from custom_components.modern_forms_push.fan import ModernFormsFanEntity

    cloud_coord.data = Device(
        info_data={"clientId": "MF_CLOUD1"},
        state_data={"fanOn": False, "fanSpeed": 1},
        generation=Generation.GEN1_2,
    )
    fan = ModernFormsFanEntity("hub-1", cloud_coord)
    with pytest.raises(HomeAssistantError):
        await fan.async_turn_on(percentage=50)
    assert entry.reauth_started is True


async def test_diagnostics_redacts_all_pii_and_identifiers(monkeypatch) -> None:
    monkeypatch.setattr(
        "custom_components.modern_forms_push.hub.ModernFormsCloudPushClient",
        _FakePushClient,
    )
    hass = HomeAssistant()
    entry = _make_entry(
        devices={
            "MF_0CDC7EE1AAE4": {
                CONF_CLIENT_ID: "MF_0CDC7EE1AAE4",
                CONF_DEVICE_NAME: "Office Fan",
                "host": "192.168.42.77",
                "mac": "0C:DC:7E:E1:AA:E4",
            }
        }
    )
    hub = ModernFormsHub(hass, entry)
    hub._last_error = "Auth error for secret@example.com on MF_0CDC7EE1AAE4"
    entry.runtime_data = hub

    coord = ModernFormsDataUpdateCoordinator(
        hass,
        entry,
        hub=hub,
        client_id="MF_0CDC7EE1AAE4",
        device_name="Office Fan",
        host="192.168.42.77",
        mac_address="0C:DC:7E:E1:AA:E4",
    )
    coord.data = Device(
        info_data={
            "clientId": "MF_0CDC7EE1AAE4",
            "deviceName": "Office Fan",
            "mac": "0C:DC:7E:E1:AA:E4",
            "owner": "owner@example.com",
            "federatedIdentity": "us-east-1:fed-id-12345",
            "firmwareURL": "https://s3.example.com/private/fw.bin?sig=abc",
            "lightType": "LED",
        },
        state_data={"fanOn": True, "fanSpeed": 3},
        generation=Generation.GEN1_2,
    )
    hub.attach_coordinator(coord)

    diag = await async_get_config_entry_diagnostics(hass, entry)
    dumped = json.dumps(diag)

    for secret in (
        "secret@example.com",
        "owner@example.com",
        "ref-secret-token",
        "cognito-uuid-secret",
        "192.168.42.77",
        "0C:DC:7E:E1:AA:E4",
        "MF_0CDC7EE1AAE4",
        "us-east-1:fed-id-12345",
        "https://s3.example.com/private/fw.bin",
    ):
        assert secret not in dumped, f"Leaked sensitive value {secret!r} in diagnostics"

    assert diag["cloud_push"]["subscribed_devices"] == ["device_1"]
    assert diag["cloud_push"]["subscribed_device_count"] == 1
    assert "device_1" in diag["devices"]


def test_modernforms_cloud_hub_alias_removed() -> None:
    assert not hasattr(hub_mod, "ModernFormsCloudHub")
