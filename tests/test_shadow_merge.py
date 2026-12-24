from __future__ import annotations

from aiomodernforms.const import STATE_LIGHT_FIXTURES
from aiomodernforms.models import Device, Generation, Light
from aiomodernforms_cloud.models import ShadowState

from custom_components.modern_forms_push.shadow_merge import (
    apply_shadow_to_device,
    normalize_client_id,
    shadow_to_device,
)


def _make_gen1_device() -> Device:
    return Device(
        info_data={
            "clientId": "MF_0CDC7EE1AAE4",
            "deviceName": "Living Room",
            "mac": "0C:DC:7E:E1:AA:E4",
            "lightType": "LED",
            "fanType": "Axis",
        },
        state_data={
            "fanOn": False,
            "fanSpeed": 1,
            "fanDirection": "forward",
            "fanSleepTimer": 0,
            "lightOn": False,
            "lightBrightness": 20,
            "lightSleepTimer": 0,
            "adaptiveLearning": False,
        },
        generation=Generation.GEN1_2,
    )


def test_normalize_client_id() -> None:
    assert normalize_client_id("MF_0CDC7EE1AAE4", "0c:dc:7e:e1:aa:e4") == "MF_0CDC7EE1AAE4"
    assert normalize_client_id("", "0c:dc:7e:e1:aa:e4") == "MF_0CDC7EE1AAE4"
    assert normalize_client_id(None, "0c-dc-7e-e1-aa-e4") == "MF_0CDC7EE1AAE4"
    assert normalize_client_id(None, None) is None


def test_shadow_to_device_builds_full_device() -> None:
    shadow = ShadowState.from_dict(
        {
            "fanOn": True,
            "fanSpeed": 3,
            "fanDirection": "reverse",
            "lightOn": True,
            "lightBrightness": 65,
            "lightType": "LED",
            "mac": "0C:DC:7E:E1:AA:E4",
        },
        client_id="MF_0CDC7EE1AAE4",
    )
    device = shadow_to_device(
        shadow,
        client_id="MF_0CDC7EE1AAE4",
        device_name="Den Fan",
    )
    assert device.info.client_id == "MF_0CDC7EE1AAE4"
    assert device.info.device_name == "Den Fan"
    assert device.info.mac_address == "0C:DC:7E:E1:AA:E4"
    assert device.info.light_type == "LED"
    assert device.state.fan_on is True
    assert device.state.fan_speed == 3
    assert device.state.light_on is True
    assert device.state.light_brightness == 65
    assert device.state.light_fixtures[0].on is True


def test_apply_shadow_updates_gen1_fan_and_single_light_fixture() -> None:
    device = _make_gen1_device()
    shadow = ShadowState(
        fan_on=True,
        fan_speed=4,
        fan_direction="reverse",
        light_on=True,
        light_brightness=85,
        adaptive_learning=True,
    )
    updated, changed = apply_shadow_to_device(device, shadow)

    assert changed is True
    assert device.state.fan_on is False
    assert device.state.light_fixtures[0].on is False

    assert updated.generation == Generation.GEN1_2
    assert updated.info.client_id == "MF_0CDC7EE1AAE4"
    assert updated.state.fan_on is True
    assert updated.state.fan_speed == 4
    assert updated.state.fan_direction == "reverse"
    assert updated.state.light_on is True
    assert updated.state.light_brightness == 85
    assert updated.state.adaptive_learning_enabled is True
    assert len(updated.state.light_fixtures) == 1
    assert updated.state.light_fixtures[0].address is None
    assert updated.state.light_fixtures[0].on is True
    assert updated.state.light_fixtures[0].brightness == 85


def test_apply_shadow_identical_echo_is_noop() -> None:
    device = _make_gen1_device()
    echo = ShadowState(fan_on=False, fan_speed=1, light_on=False, light_brightness=20)
    updated, changed = apply_shadow_to_device(device, echo)
    assert changed is False
    assert updated is device


def test_apply_shadow_preserves_gen3_relative_timers() -> None:
    device = Device(
        info_data={"clientId": "MF_GEN3", "mac": "AA:BB:CC:00:00:03"},
        state_data={
            "fanOn": False,
            "fanSpeed": 2,
            "fanTimer": 1200,
            "lightTimer": 600,
            "lightOn": False,
            "lightBrightness": 50,
        },
        generation=Generation.GEN3,
    )
    updated, changed = apply_shadow_to_device(device, ShadowState(fan_on=True, fan_speed=5))
    assert changed is True
    assert updated.generation == Generation.GEN3
    assert updated.state.fan_timer == 1200
    assert updated.state.light_timer == 600
    assert updated.state.fan_on is True
    assert updated.state.fan_speed == 5


def test_apply_shadow_preserves_gen4_addressed_light_fixtures() -> None:
    fixtures = [
        Light(
            address=1,
            fixture_type="downlight",
            name="Downlight",
            on=False,
            brightness=30,
            color_temp_kelvin=3000,
            min_color_temp_kelvin=2700,
            max_color_temp_kelvin=5000,
        ),
        Light(
            address=2,
            fixture_type="uplight",
            name="Uplight",
            on=True,
            brightness=60,
            color_temp_kelvin=4000,
            min_color_temp_kelvin=2700,
            max_color_temp_kelvin=5000,
        ),
    ]
    device = Device(
        info_data={"clientId": "MF_GEN4", "mac": "AA:BB:CC:00:00:04"},
        state_data={"fanOn": False, "fanSpeed": 1, STATE_LIGHT_FIXTURES: fixtures},
        generation=Generation.GEN4,
    )
    updated, changed = apply_shadow_to_device(
        device, ShadowState(fan_on=True, fan_speed=3, light_on=True, light_brightness=90)
    )
    assert changed is True
    assert updated.generation == Generation.GEN4
    assert updated.state.fan_on is True
    assert updated.state.fan_speed == 3
    assert len(updated.state.light_fixtures) == 2
    assert updated.state.light_fixtures[0].address == 1
    assert updated.state.light_fixtures[1].address == 2


def test_shadow_to_device_sanitizes_raw_dict_light_fixtures_and_float_brightness_mf21() -> None:
    shadow = ShadowState.from_dict(
        {
            "fanOn": True,
            "lightOn": True,
            "lightBrightness": 50.5,
            "lightFixtures": [{"addr": 1, "name": "Bad Raw Dict"}],
        },
        client_id="MF_0CDC7EE1AAE4",
    )
    device = shadow_to_device(shadow, client_id="MF_0CDC7EE1AAE4", device_name="Den")
    assert len(device.state.light_fixtures) == 1
    assert isinstance(device.state.light_fixtures[0], Light)
    assert isinstance(device.state.light_brightness, int)
    assert device.state.light_brightness == round(50.5)

    updated, changed = apply_shadow_to_device(
        _make_gen1_device(),
        ShadowState(light_brightness=74.6),
    )
    assert changed is True
    assert isinstance(updated.state.light_brightness, int)
    assert updated.state.light_brightness == 75


def test_apply_shadow_merges_expanded_fields_mf17() -> None:
    device = Device(
        info_data={"clientId": "MF_GEN3", "mac": "AA:BB:CC:00:00:03"},
        state_data={
            "fanOn": False,
            "fanSpeed": 1,
            "fanTimer": 0,
            "lightOn": False,
            "lightBrightness": 40,
            "lightColorTemp": 3000,
            "lightTimer": 0,
            "awayModeEnabled": False,
            "wind": False,
            "windSpeed": 1,
        },
        generation=Generation.GEN3,
    )
    shadow = ShadowState.from_dict(
        {
            "awayModeEnabled": True,
            "wind": True,
            "windSpeed": 3,
            "lightColorTemp": 4000,
            "fanTimer": 900,
            "lightTimer": 450,
        },
        client_id="MF_GEN3",
    )
    updated, changed = apply_shadow_to_device(device, shadow)
    assert changed is True
    assert updated.state.away_mode_enabled is True
    assert updated.state.wind is True
    assert updated.state.wind_speed == 3
    assert updated.state.light_color_temp_kelvin == 4000
    assert updated.state.light_fixtures[0].color_temp_kelvin == 4000
    assert updated.state.fan_timer == 900
    assert updated.state.light_timer == 450
