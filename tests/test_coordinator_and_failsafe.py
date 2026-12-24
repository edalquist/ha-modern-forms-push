from __future__ import annotations

import asyncio
from datetime import timedelta
import json
from typing import Any

from aiomodernforms.models import Device, Generation
from aiomodernforms_cloud.exceptions import ModernFormsAuthError
from aiomodernforms_cloud.models import AuthTokens, ShadowDocument, ShadowState

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.modern_forms_push.const import (
    CONF_COGNITO_USERNAME,
    CONF_DEVICES,
    CONF_ENABLE_LOCAL_RECONCILE,
    CONF_LOCAL_POLL_INTERVAL,
    CONF_MQTT_HEARTBEAT_INTERVAL,
    CONF_REFRESH_TOKEN,
)
from custom_components.modern_forms_push.coordinator import (
    ModernFormsDataUpdateCoordinator,
)
from custom_components.modern_forms_push.hub import ModernFormsHub


def _make_device(client_id: str = "MF_0CDC7EE1AAE4", fan_on: bool = False, fan_speed: int = 1) -> Device:
    return Device(
        info_data={
            "clientId": client_id,
            "deviceName": "Office Fan",
            "mac": "0C:DC:7E:E1:AA:E4",
            "lightType": "LED",
        },
        state_data={
            "fanOn": fan_on,
            "fanSpeed": fan_speed,
            "fanDirection": "forward",
            "lightOn": False,
            "lightBrightness": 0,
        },
        generation=Generation.GEN1_2,
    )


def _make_hub_entry(devices: dict[str, dict[str, str]] | None = None) -> ConfigEntry:
    return ConfigEntry(
        entry_id="hub-1",
        data={
            "email": "user@example.com",
            CONF_REFRESH_TOKEN: "ref-old",
            CONF_COGNITO_USERNAME: "uuid-1",
            CONF_DEVICES: devices or {},
        },
        options={
            CONF_LOCAL_POLL_INTERVAL: 5,
            CONF_MQTT_HEARTBEAT_INTERVAL: 60,
            CONF_ENABLE_LOCAL_RECONCILE: True,
        },
    )


def _make_coordinator(
    hass: HomeAssistant,
    hub: ModernFormsHub,
    *,
    client_id: str = "MF_0CDC7EE1AAE4",
    host: str | None = "192.168.1.50",
) -> ModernFormsDataUpdateCoordinator:
    coord = ModernFormsDataUpdateCoordinator(
        hass,
        hub.entry,
        hub=hub,
        client_id=client_id,
        device_name="Office Fan",
        host=host,
        mac_address="0C:DC:7E:E1:AA:E4" if host else "",
    )
    coord.data = _make_device(client_id=client_id)
    return coord


async def test_hybrid_push_patches_immediately_and_coalesces_reconcile() -> None:
    hass = HomeAssistant()
    hub = ModernFormsHub(hass, _make_hub_entry())
    coord = _make_coordinator(hass, hub)
    updates: list[int] = []
    coord.listeners.append(lambda: updates.append(coord.data.state.fan_speed))

    doc1 = ShadowDocument(
        client_id="MF_0CDC7EE1AAE4",
        topic="$aws/things/MF_0CDC7EE1AAE4/shadow/update/documents",
        previous=None,
        current=ShadowState(fan_on=True, fan_speed=2),
    )
    doc2 = ShadowDocument(
        client_id="MF_0CDC7EE1AAE4",
        topic="$aws/things/MF_0CDC7EE1AAE4/shadow/update/documents",
        previous=None,
        current=ShadowState(fan_on=True, fan_speed=4),
    )
    await coord.async_handle_cloud_push(doc1)
    await coord.async_handle_cloud_push(doc2)

    assert updates == [2, 4]
    assert coord.data.state.fan_on is True
    assert coord.data.state.fan_speed == 4
    assert coord.refresh_requests == 0

    await asyncio.sleep(0.32)
    assert coord.refresh_requests == 1
    await coord.async_shutdown()


async def test_echo_suppression_after_local_command() -> None:
    hass = HomeAssistant()
    hub = ModernFormsHub(hass, _make_hub_entry())
    coord = _make_coordinator(hass, hub)
    notified = 0

    def _on_update() -> None:
        nonlocal notified
        notified += 1

    coord.listeners.append(_on_update)
    coord.note_local_command()

    doc = ShadowDocument(
        client_id="MF_0CDC7EE1AAE4",
        topic="$aws/things/MF_0CDC7EE1AAE4/shadow/update/documents",
        previous=None,
        current=ShadowState(fan_on=True, fan_speed=5),
    )
    await coord.async_handle_cloud_push(doc)
    assert notified == 0
    assert coord.data.state.fan_on is False
    await asyncio.sleep(0.32)
    assert coord.refresh_requests == 1
    await coord.async_shutdown()


async def test_failsafe_switches_poll_interval_without_dropping_availability() -> None:
    hass = HomeAssistant()
    hub = ModernFormsHub(hass, _make_hub_entry())
    coord = _make_coordinator(hass, hub)
    assert coord.update_interval == timedelta(seconds=5)
    assert coord.last_update_success is True

    coord.set_cloud_push_active(True)
    assert coord.cloud_push_active is True
    assert coord.update_interval == timedelta(seconds=60)
    assert coord.last_update_success is True

    coord.set_cloud_push_active(False)
    assert coord.cloud_push_active is False
    assert coord.update_interval == timedelta(seconds=5)
    assert coord.schedule_refresh_calls == 1
    assert coord.last_update_success is True
    await coord.async_shutdown()


async def test_hub_manages_hybrid_and_cloud_only_devices_and_reauth(monkeypatch) -> None:
    class FakePushClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            del args, kwargs
            self.refresh_token = "ref-old"
            self.cognito_username = "uuid-1"
            self.device_cbs: dict[str, Any] = {}
            self.conn_cbs: list[Any] = []
            self.auth_cbs: list[Any] = []
            self.token_cbs: list[Any] = []
            self.started = False
            self.stopped = False

        def register_device(self, client_id: str, cb: Any):
            self.device_cbs[client_id] = cb

            def _unsub() -> None:
                self.device_cbs.pop(client_id, None)

            return _unsub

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

        async def start(self) -> None:
            self.started = True

        async def stop(self) -> None:
            self.stopped = True

    monkeypatch.setattr(
        "custom_components.modern_forms_push.hub.ModernFormsCloudPushClient",
        FakePushClient,
    )

    hass = HomeAssistant()
    entry = _make_hub_entry()
    hub = ModernFormsHub(hass, entry)

    local_coord = _make_coordinator(hass, hub, client_id="MF_LOCAL1", host="192.168.1.50")
    cloud_coord = _make_coordinator(hass, hub, client_id="MF_CLOUD2", host=None)

    hub.attach_coordinator(local_coord)
    hub.attach_coordinator(cloud_coord)
    assert hub.subscribed_devices == ["MF_CLOUD2", "MF_LOCAL1"]
    assert local_coord.has_local_connection is True
    assert cloud_coord.has_local_connection is False

    shadow_updates: list[tuple[str, dict[str, Any]]] = []

    async def fake_update_shadow(cid: str, desired: dict[str, Any]) -> ShadowState:
        shadow_updates.append((cid, desired))
        return ShadowState.from_dict(desired, client_id=cid)

    hub.async_update_shadow = fake_update_shadow  # type: ignore[method-assign]
    await cloud_coord.async_control_fan(on=True, speed=4)
    assert shadow_updates == [("MF_CLOUD2", {"fanOn": True, "fanSpeed": 4})]
    assert cloud_coord.data.state.fan_on is True
    assert cloud_coord.data.state.fan_speed == 4

    await hub.async_start()
    fake_push: FakePushClient = hub._push  # type: ignore[assignment]
    for cb in fake_push.token_cbs:
        cb(
            AuthTokens(
                id_token="id-1",
                access_token="acc-1",
                refresh_token="ref-new",
                cognito_username="uuid-1",
            )
        )
    for cb in fake_push.conn_cbs:
        cb(True, None)
    assert hub.is_connected is True
    assert local_coord.update_interval == timedelta(seconds=60)
    assert cloud_coord.update_interval == timedelta(seconds=60)
    assert entry.data[CONF_REFRESH_TOKEN] == "ref-new"

    # Simulate shadow push routed to local coordinator.
    fake_push.device_cbs["MF_LOCAL1"](
        ShadowDocument(
            client_id="MF_LOCAL1",
            topic="$aws/things/MF_LOCAL1/shadow/update/documents",
            previous=None,
            current=ShadowState(fan_on=True, fan_speed=6),
        )
    )
    await asyncio.gather(*hass.tasks)
    assert local_coord.data.state.fan_on is True
    assert local_coord.data.state.fan_speed == 6

    # Fatal auth error -> reauth triggered & local fan reverts to 5s local poll.
    for cb in fake_push.auth_cbs:
        cb(ModernFormsAuthError("NotAuthorizedException: revoked"))
    assert entry.reauth_started is True
    assert hub.is_connected is False
    assert local_coord.update_interval == timedelta(seconds=5)
    assert cloud_coord.update_interval == timedelta(seconds=15)

    await hub.async_stop()
    assert fake_push.stopped is True
    assert hub.subscribed_devices == []


async def test_cloud_control_light_does_not_bounce_on_desired_only_document() -> None:
    hass = HomeAssistant()
    hub = ModernFormsHub(hass, _make_hub_entry())
    coord = _make_coordinator(hass, hub, client_id="MF_CLOUD1", host=None)

    light_states: list[bool] = []
    coord.listeners.append(lambda: light_states.append(bool(coord.data.state.light_on)))

    async def fake_update_shadow(cid: str, desired: dict[str, Any]) -> ShadowState:
        return ShadowState.from_dict(desired, client_id=cid)

    hub.async_update_shadow = fake_update_shadow  # type: ignore[method-assign]

    await coord.async_control_light(None, on=True)
    assert light_states == [True]
    assert coord.data.state.light_on is True

    topic = "$aws/things/MF_CLOUD1/shadow/update/documents"
    # Document #1: desired flipped to True, reported still stale False -> must ignore.
    doc_desired = ShadowDocument.from_mqtt_payload(
        topic,
        json.dumps(
            {
                "previous": {
                    "state": {
                        "desired": {"lightOn": False},
                        "reported": {"lightOn": False, "fanOn": False},
                    }
                },
                "current": {
                    "state": {
                        "desired": {"lightOn": True},
                        "reported": {"lightOn": False, "fanOn": False},
                    }
                },
            }
        ),
    )
    assert doc_desired is not None
    await coord.async_handle_cloud_push(doc_desired)
    assert light_states == [True]
    assert coord.data.state.light_on is True

    # Document #2: fan reports lightOn=True -> stays True (no bounce).
    doc_reported_on = ShadowDocument.from_mqtt_payload(
        topic,
        json.dumps(
            {
                "previous": {
                    "state": {
                        "desired": {"lightOn": True},
                        "reported": {"lightOn": False, "fanOn": False},
                    }
                },
                "current": {
                    "state": {
                        "desired": {"lightOn": True},
                        "reported": {"lightOn": True, "fanOn": False},
                    }
                },
            }
        ),
    )
    assert doc_reported_on is not None
    await coord.async_handle_cloud_push(doc_reported_on)
    assert coord.data.state.light_on is True
    assert False not in light_states

    # Document #3: physical wall switch turns light off -> updates HA immediately.
    doc_physical_off = ShadowDocument.from_mqtt_payload(
        topic,
        json.dumps(
            {
                "previous": {
                    "state": {
                        "desired": {"lightOn": True},
                        "reported": {"lightOn": True, "fanOn": False},
                    }
                },
                "current": {
                    "state": {
                        "desired": {"lightOn": True},
                        "reported": {"lightOn": False, "fanOn": False},
                    }
                },
            }
        ),
    )
    assert doc_physical_off is not None
    await coord.async_handle_cloud_push(doc_physical_off)
    assert coord.data.state.light_on is False
    assert light_states[-1] is False

    await coord.async_shutdown()


async def test_concurrent_cloud_commands_do_not_bounce_unreported_field() -> None:
    hass = HomeAssistant()
    hub = ModernFormsHub(hass, _make_hub_entry())
    coord = _make_coordinator(hass, hub, client_id="MF_CLOUD2", host=None)

    fan_states: list[bool] = []
    coord.listeners.append(lambda: fan_states.append(bool(coord.data.state.fan_on)))

    async def fake_update_shadow(cid: str, desired: dict[str, Any]) -> ShadowState:
        return ShadowState.from_dict(desired, client_id=cid)

    hub.async_update_shadow = fake_update_shadow  # type: ignore[method-assign]

    await coord.async_control_light(None, on=True)
    await coord.async_control_fan(on=True)
    assert coord.data.state.light_on is True
    assert coord.data.state.fan_on is True

    # Fan reports lightOn=True while fanOn is still False (unchanged from previous).
    topic = "$aws/things/MF_CLOUD2/shadow/update/documents"
    doc_partial = ShadowDocument.from_mqtt_payload(
        topic,
        json.dumps(
            {
                "previous": {
                    "state": {
                        "desired": {"lightOn": True, "fanOn": True},
                        "reported": {"lightOn": False, "fanOn": False},
                    }
                },
                "current": {
                    "state": {
                        "desired": {"lightOn": True, "fanOn": True},
                        "reported": {"lightOn": True, "fanOn": False},
                    }
                },
            }
        ),
    )
    assert doc_partial is not None
    await coord.async_handle_cloud_push(doc_partial)
    assert coord.data.state.light_on is True
    assert coord.data.state.fan_on is True
    assert fan_states == [False, True]

    await coord.async_shutdown()


async def test_local_control_resyncs_detached_coordinator_data() -> None:
    hass = HomeAssistant()
    hub = ModernFormsHub(hass, _make_hub_entry())
    coord = _make_coordinator(hass, hub, client_id="MF_LOCAL1", host="192.168.1.50")

    class FakeLocalClient:
        def __init__(self, device: Device) -> None:
            self._device = device

        async def light(self, **kwargs: Any) -> None:
            self._device.update_from_dict(state_data={"lightOn": bool(kwargs["on"])})

        async def fan(self, **kwargs: Any) -> None:
            self._device.update_from_dict(state_data={"fanOn": bool(kwargs["on"])})

        async def away(self, *, away: bool) -> None:
            self._device.update_from_dict(state_data={"awayModeEnabled": away})

        async def adaptive_learning(self, *, adaptive_learning: bool) -> None:
            self._device.update_from_dict(
                state_data={"adaptiveLearning": adaptive_learning}
            )

    local_device = _make_device(client_id="MF_LOCAL1", fan_on=False)
    coord.modern_forms = FakeLocalClient(local_device)  # type: ignore[assignment]
    coord.data = local_device

    # Cloud push copies coord.data, detaching it from modern_forms._device.
    push_doc = ShadowDocument(
        client_id="MF_LOCAL1",
        topic="$aws/things/MF_LOCAL1/shadow/update/documents",
        previous=None,
        current=ShadowState(fan_speed=4),
    )
    await coord.async_handle_cloud_push(push_doc)
    assert coord.data is not local_device

    await coord.async_control_light(None, on=True)
    assert coord.data is local_device
    assert coord.data.state.light_on is True

    await coord.async_shutdown()
