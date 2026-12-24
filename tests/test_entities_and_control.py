from __future__ import annotations

from datetime import timedelta
import inspect
import time
from typing import Any

import pytest

from aiomodernforms import (
    ModernFormsInvalidSettingsError,
    ModernFormsNotSupportedError,
)
from aiomodernforms.const import STATE_LIGHT_FIXTURES
from aiomodernforms.models import Device, Generation, Light
from aiomodernforms_cloud.models import ShadowDocument, ShadowState

from homeassistant.components.light import ATTR_BRIGHTNESS
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.modern_forms_push.binary_sensor import (
    ModernFormsCloudPushConnectedSensor,
    ModernFormsFanSleepTimerActive,
    ModernFormsLightSleepTimerActive,
    async_setup_entry as binary_sensor_setup,
)
from custom_components.modern_forms_push.button import (
    ModernFormsRestartButton,
    async_setup_entry as button_setup,
)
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
from custom_components.modern_forms_push.entity import (
    ModernFormsDeviceEntity,
    strip_device_name_prefix,
)
from custom_components.modern_forms_push.fan import ModernFormsFanEntity
from custom_components.modern_forms_push.hub import ModernFormsHub
from custom_components.modern_forms_push.light import (
    ModernFormsLightEntity,
    async_setup_entry as light_setup,
)
from custom_components.modern_forms_push.number import (
    ModernFormsBreezeIntensityNumber,
    async_setup_entry as number_setup,
)
from custom_components.modern_forms_push.sensor import (
    ModernFormsFanTimerRemainingTimeSensor,
    ModernFormsLightTimerRemainingTimeSensor,
    async_setup_entry as sensor_setup,
)
from custom_components.modern_forms_push.switch import (
    ModernFormsAdaptiveLearningSwitch,
    ModernFormsAwaySwitch,
    async_setup_entry as switch_setup,
)


def _make_entry() -> ConfigEntry:
    return ConfigEntry(
        entry_id="hub-1",
        data={
            "email": "user@example.com",
            CONF_REFRESH_TOKEN: "ref-1",
            CONF_COGNITO_USERNAME: "uuid-1",
            CONF_DEVICES: {},
        },
        options={
            CONF_LOCAL_POLL_INTERVAL: 5,
            CONF_MQTT_HEARTBEAT_INTERVAL: 60,
            CONF_ENABLE_LOCAL_RECONCILE: True,
        },
    )


def _make_coord(
    hass: HomeAssistant,
    hub: ModernFormsHub,
    *,
    client_id: str = "MF_0CDC7EE1AAE4",
    host: str | None = "192.168.1.50",
    device: Device | None = None,
) -> ModernFormsDataUpdateCoordinator:
    coord = ModernFormsDataUpdateCoordinator(
        hass,
        hub.entry,
        hub=hub,
        client_id=client_id,
        device_name="Office Fan",
        host=host,
    )
    coord.data = device or Device(
        info_data={
            "clientId": client_id,
            "deviceName": "Office Fan",
            "mac": "0C:DC:7E:E1:AA:E4",
            "lightType": "LED",
        },
        state_data={
            "fanOn": False,
            "fanSpeed": 1,
            "fanDirection": "forward",
            "lightOn": False,
            "lightBrightness": 50,
            "wind": False,
            "windSpeed": 2,
        },
        generation=Generation.GEN1_2,
    )
    return coord


async def test_local_cloud_push_preserves_offline_availability_mf04() -> None:
    hass = HomeAssistant()
    hub = ModernFormsHub(hass, _make_entry())
    local_coord = _make_coord(hass, hub, host="192.168.1.50")
    cloud_coord = _make_coord(hass, hub, client_id="MF_CLOUD1", host=None)

    local_coord.last_update_success = False
    cloud_coord.last_update_success = False

    doc_local = ShadowDocument(
        client_id="MF_0CDC7EE1AAE4",
        topic="$aws/things/MF_0CDC7EE1AAE4/shadow/update/documents",
        previous=None,
        current=ShadowState(fan_on=True, fan_speed=3),
    )
    doc_cloud = ShadowDocument(
        client_id="MF_CLOUD1",
        topic="$aws/things/MF_CLOUD1/shadow/update/documents",
        previous=None,
        current=ShadowState(fan_on=True, fan_speed=3),
    )

    await local_coord.async_handle_cloud_push(doc_local)
    await cloud_coord.async_handle_cloud_push(doc_cloud)

    assert local_coord.data.state.fan_speed == 3
    assert local_coord.last_update_success is False
    assert cloud_coord.data.state.fan_speed == 3
    assert cloud_coord.last_update_success is True
    await local_coord.async_shutdown()
    await cloud_coord.async_shutdown()


async def test_cloud_sleep_timer_uses_epoch_for_gen12_and_relative_for_gen3_mf09() -> None:
    hass = HomeAssistant()
    hub = ModernFormsHub(hass, _make_entry())
    sent: list[dict[str, Any]] = []

    async def fake_update_shadow(cid: str, desired: dict[str, Any]) -> ShadowState:
        del cid
        sent.append(dict(desired))
        return ShadowState.from_dict(desired)

    hub.async_update_shadow = fake_update_shadow  # type: ignore[method-assign]

    gen12 = _make_coord(hass, hub, host=None)
    before = int(time.time())
    await gen12.async_control_fan(sleep=1800)
    await gen12.async_control_light(sleep=900)
    await gen12.async_control_fan(sleep=0)
    after = int(time.time())

    assert before + 1800 <= sent[0]["fanSleepTimer"] <= after + 1800
    assert before + 900 <= sent[1]["lightSleepTimer"] <= after + 900
    assert sent[2]["fanSleepTimer"] == 0

    gen3_dev = Device(
        info_data={"clientId": "MF_GEN3"},
        state_data={"fanOn": False, "fanSpeed": 1, "fanTimer": 0, "lightTimer": 0},
        generation=Generation.GEN3,
    )
    gen3 = _make_coord(hass, hub, client_id="MF_GEN3", host=None, device=gen3_dev)
    sent.clear()
    await gen3.async_control_fan(sleep=1800)
    await gen3.async_control_light(sleep=600)
    assert sent == [{"fanTimer": 1800}, {"lightTimer": 600}]


async def test_fan_and_light_rounding_preset_and_zero_percentage_mf10_mf15_mf27() -> None:
    hass = HomeAssistant()
    hub = ModernFormsHub(hass, _make_entry())
    coord = _make_coord(hass, hub, host="192.168.1.50")

    fan_calls: list[dict[str, Any]] = []
    light_calls: list[dict[str, Any]] = []

    async def fake_control_fan(**kwargs: Any) -> None:
        fan_calls.append(kwargs)

    async def fake_control_light(address: int | None = None, **kwargs: Any) -> None:
        light_calls.append({"address": address, **kwargs})

    coord.async_control_fan = fake_control_fan  # type: ignore[method-assign]
    coord.async_control_light = fake_control_light  # type: ignore[method-assign]

    fan = ModernFormsFanEntity("hub-1", coord)
    light = ModernFormsLightEntity("hub-1", coord, None)

    # MF-10: 1% and 8% must map to speed=1, never 0
    await fan.async_turn_on(percentage=1)
    await fan.async_turn_on(percentage=8)
    assert fan_calls[0]["speed"] == 1
    assert fan_calls[1]["speed"] == 1

    # MF-27: percentage=0 turns fan OFF
    await fan.async_turn_on(percentage=0)
    assert fan_calls[2] == {"on": False}

    # MF-27: invalid preset raises ServiceValidationError
    with pytest.raises(ServiceValidationError):
        await fan.async_set_preset_mode("turbo_invalid")
    with pytest.raises(ServiceValidationError):
        await fan.async_turn_on(preset_mode="turbo_invalid")

    # MF-15: async_set_percentage notifies listeners only once
    notified = 0
    coord.listeners.append(lambda: None)

    def _bump() -> None:
        nonlocal notified
        notified += 1

    coord.listeners.append(_bump)
    await fan.async_set_percentage(50)
    assert notified == 1

    # MF-10: brightness=1 must map to 1 (never 0); brightness=0 turns light off
    await light.async_turn_on(**{ATTR_BRIGHTNESS: 1})
    await light.async_turn_on(**{ATTR_BRIGHTNESS: 0})
    assert light_calls[0]["brightness"] == 1
    assert light_calls[1] == {"address": None, "on": False}


async def test_exception_handler_cloud_cooldown_and_validation_errors_mf15() -> None:
    hass = HomeAssistant()
    hub = ModernFormsHub(hass, _make_entry())
    cloud_coord = _make_coord(hass, hub, host=None)

    async def fake_update_shadow(cid: str, desired: dict[str, Any]) -> ShadowState:
        del cid
        return ShadowState.from_dict(desired)

    hub.async_update_shadow = fake_update_shadow  # type: ignore[method-assign]
    fan = ModernFormsFanEntity("hub-1", cloud_coord)

    # Cloud-only command must NOT activate local echo suppression cooldown
    await fan.async_turn_on(percentage=50)
    assert cloud_coord._last_local_command_ts == 0.0
    await cloud_coord.async_handle_cloud_push(
        ShadowDocument(
            client_id="MF_0CDC7EE1AAE4",
            topic="$aws/things/MF_0CDC7EE1AAE4/shadow/update/documents",
            previous=None,
            current=ShadowState(fan_on=True, fan_speed=6),
        )
    )
    assert cloud_coord.data.state.fan_speed == 6

    # ModernFormsNotSupportedError -> ServiceValidationError (not invalid_response)
    with pytest.raises(ServiceValidationError) as exc_info:
        await fan.async_set_preset_mode("breeze")
    assert exc_info.value.translation_key == "invalid_settings"

    # ModernFormsInvalidSettingsError -> ServiceValidationError
    async def raise_invalid(**kwargs: Any) -> None:
        del kwargs
        raise ModernFormsInvalidSettingsError("bad speed")

    cloud_coord.async_control_fan = raise_invalid  # type: ignore[method-assign]
    with pytest.raises(ServiceValidationError) as exc_info2:
        await fan.async_turn_on(percentage=50)
    assert exc_info2.value.translation_key == "invalid_settings"


async def test_device_identifier_stays_immutable_when_mac_appears_mf14() -> None:
    hass = HomeAssistant()
    hub = ModernFormsHub(hass, _make_entry())
    coord = _make_coord(
        hass,
        hub,
        client_id="MF_0CDC7EE1AAE4",
        host=None,
        device=Device(
            info_data={"clientId": "MF_0CDC7EE1AAE4"},
            state_data={"fanOn": False},
            generation=Generation.GEN1_2,
        ),
    )
    initial_id = coord.device_identifier
    assert initial_id == "MF_0CDC7EE1AAE4"

    coord.data = Device(
        info_data={"clientId": "MF_0CDC7EE1AAE4", "mac": "0C:DC:7E:E1:AA:E4"},
        state_data={"fanOn": True},
        generation=Generation.GEN1_2,
    )
    assert coord.device_identifier == initial_id


async def test_optimistic_desired_shadow_ignores_stale_reported_mf16() -> None:
    hass = HomeAssistant()
    hub = ModernFormsHub(hass, _make_entry())
    coord = _make_coord(hass, hub, host=None)

    async def stale_update_shadow(cid: str, desired: dict[str, Any]) -> ShadowState:
        del cid, desired
        return ShadowState.from_dict({"fanOn": False, "fanSpeed": 1})

    hub.async_update_shadow = stale_update_shadow  # type: ignore[method-assign]

    notified = 0
    coord.listeners.append(lambda: None)

    def _bump() -> None:
        nonlocal notified
        notified += 1

    coord.listeners.append(_bump)
    await coord.async_control_fan(on=True, speed=5)
    assert coord.data.state.fan_on is True
    assert coord.data.state.fan_speed == 5
    assert notified == 1

    # MF-17: cloud-only async_set_away updates away_mode_enabled immediately
    await coord.async_set_away(True)
    assert coord.data.state.away_mode_enabled is True


async def test_has_light_and_gen3_relative_timers_mf18() -> None:
    hass = HomeAssistant()
    entry = _make_entry()
    hub = ModernFormsHub(hass, entry)
    entry.runtime_data = hub

    # 1. Local fan without light kit (info.light_type == "") -> has_light is False
    lightless = _make_coord(
        hass,
        hub,
        client_id="MF_NOLIGHT",
        host="192.168.1.10",
        device=Device(
            info_data={"clientId": "MF_NOLIGHT", "lightType": ""},
            state_data={"fanOn": False, "lightOn": False},
            generation=Generation.GEN1_2,
        ),
    )
    assert lightless.has_light is False

    # 2. Local fan bootstrapped from cloud shadow (lightType missing, lightOn present) -> True
    bootstrapped = _make_coord(
        hass,
        hub,
        client_id="MF_BOOT",
        host="192.168.1.11",
        device=Device(
            info_data={"clientId": "MF_BOOT", "lightType": ""},
            state_data={"fanOn": False, "lightOn": False},
            generation=Generation.GEN1_2,
        ),
    )
    bootstrapped.mark_cloud_bootstrap(ShadowState(fan_on=False, light_on=False))
    assert bootstrapped.has_light is True

    # 3. Gen3 fan with relative timers -> sensor & binary_sensor read fan_timer / light_timer
    gen3 = _make_coord(
        hass,
        hub,
        client_id="MF_GEN3",
        host="192.168.1.12",
        device=Device(
            info_data={"clientId": "MF_GEN3", "lightType": "LED"},
            state_data={
                "fanOn": True,
                "fanTimer": 600,
                "lightOn": True,
                "lightTimer": 300,
            },
            generation=Generation.GEN3,
        ),
    )
    # 4. Gen4 fan with addressed fixtures -> has_light True when fixtures non-empty
    gen4 = _make_coord(
        hass,
        hub,
        client_id="MF_GEN4",
        host="192.168.1.13",
        device=Device(
            info_data={"clientId": "MF_GEN4", "lightType": ""},
            state_data={
                "fanOn": False,
                STATE_LIGHT_FIXTURES: [
                    Light(
                        address=1,
                        fixture_type="downlight",
                        name="",
                        on=True,
                        brightness=50,
                        color_temp_kelvin=3000,
                        min_color_temp_kelvin=2700,
                        max_color_temp_kelvin=5000,
                    )
                ],
            },
            generation=Generation.GEN4,
        ),
    )
    assert gen4.has_light is True

    hub.coordinators = {
        "MF_NOLIGHT": lightless,
        "MF_BOOT": bootstrapped,
        "MF_GEN3": gen3,
        "MF_GEN4": gen4,
    }

    lights: list[Any] = []
    await light_setup(hass, entry, lights.extend)
    light_ids = {e._attr_unique_id for e in lights}
    assert "MF_NOLIGHT" not in light_ids
    assert "MF_BOOT" in light_ids
    assert "MF_GEN3" in light_ids
    assert "MF_GEN4_1" in light_ids
    # MF-28: empty fixture name leaves _attr_name as None so translation_key works
    gen4_light = next(e for e in lights if e._attr_unique_id == "MF_GEN4_1")
    assert gen4_light._attr_name is None

    sensors: list[Any] = []
    await sensor_setup(hass, entry, sensors.extend)
    gen3_fan_sensor = next(
        s for s in sensors if s._attr_unique_id == "MF_GEN3_fan_timer_remaining_time"
    )
    gen3_light_sensor = next(
        s for s in sensors if s._attr_unique_id == "MF_GEN3_light_timer_remaining_time"
    )
    now = dt_util.utcnow()
    assert isinstance(gen3_fan_sensor.native_value, type(now))
    assert timedelta(seconds=590) <= (gen3_fan_sensor.native_value - now) <= timedelta(seconds=610)
    assert timedelta(seconds=290) <= (gen3_light_sensor.native_value - now) <= timedelta(seconds=310)
    # Bootstrapped fan also gets light timer sensor
    assert any(s._attr_unique_id == "MF_BOOT_light_timer_remaining_time" for s in sensors)

    bin_sensors: list[Any] = []
    await binary_sensor_setup(hass, entry, bin_sensors.extend)
    gen3_fan_bin = next(
        b for b in bin_sensors if b._attr_unique_id == "MF_GEN3_fan_sleep_timer_active"
    )
    gen3_light_bin = next(
        b for b in bin_sensors if b._attr_unique_id == "MF_GEN3_light_sleep_timer_active"
    )
    assert gen3_fan_bin.is_on is True
    assert gen3_light_bin.is_on is True
    assert any(b._attr_unique_id == "MF_BOOT_light_sleep_timer_active" for b in bin_sensors)

    # MF-26: hub diagnostic sensor omits email and MAC client_ids
    hub_sensor = next(
        b for b in bin_sensors if isinstance(b, ModernFormsCloudPushConnectedSensor)
    )
    assert "user@example.com" not in hub_sensor._attr_device_info["name"]
    hub._last_error = "Failed for user@example.com MF_0CDC7EE1AAE4"
    attrs = hub_sensor.extra_state_attributes
    assert attrs["subscribed_device_count"] == 4
    assert "subscribed_devices" not in attrs
    assert "user@example.com" not in (attrs["last_error"] or "")
    assert "MF_0CDC7EE1AAE4" not in (attrs["last_error"] or "")


async def test_switch_number_button_platforms_and_entity_helpers() -> None:
    hass = HomeAssistant()
    entry = _make_entry()
    hub = ModernFormsHub(hass, entry)
    entry.runtime_data = hub
    coord = _make_coord(hass, hub, host="192.168.1.50")
    hub.coordinators = {"MF_0CDC7EE1AAE4": coord}

    switches: list[Any] = []
    numbers: list[Any] = []
    buttons: list[Any] = []
    await switch_setup(hass, entry, switches.extend)
    await number_setup(hass, entry, numbers.extend)
    await button_setup(hass, entry, buttons.extend)

    assert len(switches) == 2
    assert isinstance(switches[0], ModernFormsAwaySwitch)
    assert isinstance(switches[1], ModernFormsAdaptiveLearningSwitch)
    assert len(numbers) == 1
    assert isinstance(numbers[0], ModernFormsBreezeIntensityNumber)
    assert len(buttons) == 1
    assert isinstance(buttons[0], ModernFormsRestartButton)

    # MF-28
    assert strip_device_name_prefix("Office Fan", "") is None
    assert strip_device_name_prefix("Office Fan", "   ") is None
    assert strip_device_name_prefix("Office Fan", "Office Fan - Uplight") == "Uplight"
    assert strip_device_name_prefix("Office Fan", "Office Fan") is None

    # MF-34: enabled_default parameter removed
    assert "enabled_default" not in inspect.signature(ModernFormsDeviceEntity.__init__).parameters

    # HA 2026.12+: DeviceInfo must use via_device_id (not deprecated via_device)
    hub.register_hub_device()
    dev_info = switches[0].device_info
    assert dev_info["via_device_id"] == hub.hub_device_id
    assert "via_device" not in dev_info
