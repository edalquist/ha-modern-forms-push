"""Pure helpers for merging AWS IoT shadow updates onto aiomodernforms Device models."""

from __future__ import annotations

import copy
from typing import Any

from aiomodernforms.const import (
    INFO_CLIENT_ID,
    INFO_DEVICE_NAME,
    INFO_FIRMWARE_VERSION,
    INFO_MAC,
    INFO_MAIN_MCU_FIRMWARE_VERSION,
    STATE_ADAPTIVE_LEARNING,
    STATE_AWAY_MODE,
    STATE_DECOMMISSION,
    STATE_FAN_DIRECTION,
    STATE_FAN_POWER,
    STATE_FAN_SLEEP_TIMER,
    STATE_FAN_SPEED,
    STATE_FAN_TIMER,
    STATE_LIGHT_BRIGHTNESS,
    STATE_LIGHT_COLOR_TEMP,
    STATE_LIGHT_FIXTURES,
    STATE_LIGHT_POWER,
    STATE_LIGHT_SLEEP_TIMER,
    STATE_LIGHT_TIMER,
    STATE_WIND_POWER,
    STATE_WIND_SPEED,
)
from aiomodernforms.models import (
    Device as ModernFormsDeviceState,
    Generation,
    Light,
    State,
)
from aiomodernforms_cloud.models import ShadowDocument, ShadowState

_TRACKED_STATE_ATTRS = (
    "fan_on",
    "fan_speed",
    "fan_direction",
    "fan_sleep_timer",
    "fan_timer",
    "light_on",
    "light_brightness",
    "light_color_temp_kelvin",
    "light_sleep_timer",
    "light_timer",
    "away_mode_enabled",
    "adaptive_learning_enabled",
    "wind",
    "wind_speed",
    "decommission",
)

_SHADOW_STATE_FIELDS = (
    "device_name",
    "mac",
    "firmware_version",
    "fan_on",
    "fan_speed",
    "fan_direction",
    "fan_sleep_timer",
    "fan_timer",
    "wind",
    "wind_speed",
    "light_on",
    "light_brightness",
    "light_color_temp_kelvin",
    "light_sleep_timer",
    "light_timer",
    "away_mode",
    "adaptive_learning",
    "decommission",
    "main_mcu_firmware_version",
    "firmware_url",
    "firmware_md5",
    "fan_gen",
    "is_uvc_fan",
    "local_ip",
    "connected",
    "wifi_signal",
)


def _values_equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b


def extract_shadow_patch(doc: ShadowDocument) -> ShadowState | None:
    """Extract only fields whose reported values changed in a shadow document."""
    raw_curr = doc.raw.get("current")
    raw_prev = doc.raw.get("previous")
    if isinstance(raw_curr, dict):
        curr_state = raw_curr.get("state")
        prev_state = raw_prev.get("state") if isinstance(raw_prev, dict) else None
        if isinstance(curr_state, dict):
            if not isinstance(curr_state.get("reported"), dict):
                return None
            curr_reported = curr_state["reported"]
            prev_reported = (
                prev_state["reported"]
                if isinstance(prev_state, dict)
                and isinstance(prev_state.get("reported"), dict)
                else {}
            )
            changed_reported = {
                k: v
                for k, v in curr_reported.items()
                if k not in prev_reported or not _values_equal(prev_reported[k], v)
            }
            if not changed_reported:
                return None
            return ShadowState.from_dict(changed_reported, client_id=doc.client_id)

    if doc.previous is not None:
        changed_fields: dict[str, Any] = {}
        for field_name in _SHADOW_STATE_FIELDS:
            curr_val = getattr(doc.current, field_name)
            prev_val = getattr(doc.previous, field_name)
            if curr_val is not None and not _values_equal(prev_val, curr_val):
                changed_fields[field_name] = curr_val
        if not changed_fields:
            return None
        return ShadowState(client_id=doc.client_id, **changed_fields)

    return doc.current


def normalize_client_id(
    info_client_id: str | None,
    mac_address: str | None,
) -> str | None:
    """Resolve the AWS IoT Core ``thingName`` (``MF_<MAC>``) for a local device."""
    if info_client_id:
        return info_client_id.strip()
    if mac_address:
        cleaned = mac_address.replace(":", "").replace("-", "").strip().upper()
        if cleaned:
            return f"MF_{cleaned}"
    return None


def _shadow_updates(shadow: ShadowState) -> dict[str, Any]:
    """Extract normalized non-None ``aiomodernforms.State`` fields from ``shadow``."""
    updates: dict[str, Any] = {}
    if shadow.fan_on is not None:
        updates[STATE_FAN_POWER] = shadow.fan_on
    if shadow.fan_speed is not None:
        updates[STATE_FAN_SPEED] = shadow.fan_speed
    if shadow.fan_direction is not None:
        updates[STATE_FAN_DIRECTION] = shadow.fan_direction
    if shadow.fan_sleep_timer is not None:
        updates[STATE_FAN_SLEEP_TIMER] = shadow.fan_sleep_timer
    if shadow.fan_timer is not None:
        updates[STATE_FAN_TIMER] = shadow.fan_timer
    if shadow.light_on is not None:
        updates[STATE_LIGHT_POWER] = shadow.light_on
    if shadow.light_brightness is not None:
        updates[STATE_LIGHT_BRIGHTNESS] = round(shadow.light_brightness)
    if shadow.light_color_temp_kelvin is not None:
        updates[STATE_LIGHT_COLOR_TEMP] = shadow.light_color_temp_kelvin
    if shadow.light_sleep_timer is not None:
        updates[STATE_LIGHT_SLEEP_TIMER] = shadow.light_sleep_timer
    if shadow.light_timer is not None:
        updates[STATE_LIGHT_TIMER] = shadow.light_timer
    if shadow.away_mode is not None:
        updates[STATE_AWAY_MODE] = shadow.away_mode
    if shadow.adaptive_learning is not None:
        updates[STATE_ADAPTIVE_LEARNING] = shadow.adaptive_learning
    if shadow.wind is not None:
        updates[STATE_WIND_POWER] = shadow.wind
    if shadow.wind_speed is not None:
        updates[STATE_WIND_SPEED] = shadow.wind_speed
    if shadow.decommission is not None:
        updates[STATE_DECOMMISSION] = shadow.decommission
    return updates


def shadow_to_device(
    shadow: ShadowState,
    *,
    client_id: str,
    device_name: str | None = None,
    mac_address: str | None = None,
) -> ModernFormsDeviceState:
    """Construct an ``aiomodernforms.models.Device`` from a cloud ``ShadowState``."""
    raw = dict(shadow.raw)
    info_data = dict(raw)
    info_data.setdefault(INFO_CLIENT_ID, client_id)
    if not info_data.get(INFO_DEVICE_NAME):
        info_data[INFO_DEVICE_NAME] = device_name or client_id
    if not info_data.get(INFO_MAC):
        info_data[INFO_MAC] = mac_address or shadow.mac or ""
    if shadow.firmware_version and not info_data.get(INFO_FIRMWARE_VERSION):
        info_data[INFO_FIRMWARE_VERSION] = shadow.firmware_version
    if shadow.main_mcu_firmware_version and not info_data.get(
        INFO_MAIN_MCU_FIRMWARE_VERSION
    ):
        info_data[INFO_MAIN_MCU_FIRMWARE_VERSION] = shadow.main_mcu_firmware_version

    state_data = dict(raw)
    raw_fixtures = state_data.get(STATE_LIGHT_FIXTURES)
    if raw_fixtures is not None and not (
        isinstance(raw_fixtures, list)
        and all(isinstance(item, Light) for item in raw_fixtures)
    ):
        state_data.pop(STATE_LIGHT_FIXTURES, None)

    state_data.update(_shadow_updates(shadow))
    generation: Generation | None = None
    if shadow.fan_gen == 4:
        generation = Generation.GEN4
    elif shadow.fan_gen == 3:
        generation = Generation.GEN3
    elif shadow.fan_gen in (1, 2):
        generation = Generation.GEN1_2
    elif shadow.fan_timer is not None or shadow.light_timer is not None:
        generation = Generation.GEN3
    return ModernFormsDeviceState(
        state_data=state_data, info_data=info_data, generation=generation
    )


def apply_shadow_to_device(
    device: ModernFormsDeviceState,
    shadow: ShadowState,
) -> tuple[ModernFormsDeviceState, bool]:
    """Return a new ``Device`` with non-None ``shadow`` fields applied and a change flag.

    Does not mutate ``device`` in place.

    For Gen1/2/3 single-light fans, ``STATE_LIGHT_FIXTURES`` is dropped from the
    rebuilt dict so ``State.from_dict()`` regenerates the single ``Light`` fixture
    with the updated power, brightness, and color temperature. For Gen4
    multi-fixture fans, the existing ``light_fixtures`` list is preserved until
    the debounced local refresh reconciles individual addressed fixtures.
    """
    updates = _shadow_updates(shadow)
    if not updates:
        return device, False

    state_dict: dict[str, Any] = device.state.to_dict()
    state_dict.update(updates)

    fixtures = device.state.light_fixtures
    is_single_unaddressed = (
        device.generation != Generation.GEN4
        and len(fixtures) == 1
        and fixtures[0].address is None
    )
    if is_single_unaddressed:
        state_dict.pop(STATE_LIGHT_FIXTURES, None)

    new_state = State.from_dict(state_dict)

    changed = any(
        getattr(device.state, attr) != getattr(new_state, attr)
        for attr in _TRACKED_STATE_ATTRS
    )
    if not changed:
        return device, False

    new_device = copy.copy(device)
    new_device.state = new_state
    return new_device, True
