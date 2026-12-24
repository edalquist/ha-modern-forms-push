"""Coordinator for a single Modern Forms fan within the shared Hub integration."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import ipaddress
import logging
import math
import time
from typing import TYPE_CHECKING, Any, override

from aiomodernforms import (
    ModernFormsDevice,
    ModernFormsError,
    ModernFormsNotSupportedError,
)
from aiomodernforms.models import (
    ConfigInfo,
    Device as ModernFormsDeviceState,
    Generation,
)
from aiomodernforms_cloud.exceptions import (
    ModernFormsAuthError,
    ModernFormsCloudError,
)
from aiomodernforms_cloud.models import ShadowDocument, ShadowState

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_ENABLE_LOCAL_RECONCILE,
    CONF_LOCAL_POLL_INTERVAL,
    CONF_MQTT_HEARTBEAT_INTERVAL,
    DEFAULT_CLOUD_FALLBACK_POLL_INTERVAL,
    DEFAULT_CLOUD_POLL_INTERVAL,
    DEFAULT_CONFIG_POLL_INTERVAL,
    DEFAULT_ENABLE_LOCAL_RECONCILE,
    DEFAULT_LOCAL_COMMAND_COOLDOWN_SECONDS,
    DEFAULT_LOCAL_IP_PROBE_COOLDOWN,
    DEFAULT_LOCAL_POLL_INTERVAL,
    DEFAULT_MQTT_HEARTBEAT_INTERVAL,
    DEFAULT_RECONCILE_DEBOUNCE_SECONDS,
    DOMAIN,
)
from .shadow_merge import (
    apply_shadow_to_device,
    extract_shadow_patch,
    normalize_client_id,
    shadow_to_device,
)

if TYPE_CHECKING:
    from .hub import ModernFormsHub

_LOGGER = logging.getLogger(__name__)

type ModernFormsConfigEntry = ConfigEntry[ModernFormsHub]


def _is_valid_lan_ipv4(value: str | None) -> str | None:
    """Validate and normalize a usable LAN IPv4 address string."""
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        addr = ipaddress.IPv4Address(text)
    except ipaddress.AddressValueError:
        return None
    if (
        addr.is_loopback
        or addr.is_unspecified
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_link_local
    ):
        return None
    return str(addr)


def _parse_wifi_signal(value: str | None) -> int | None:
    """Parse a raw Wi-Fi signal string (dBm or percentage) into an integer."""
    if not value:
        return None
    cleaned = value.strip()
    for suffix in ("dbm", "%"):
        if cleaned.lower().endswith(suffix):
            cleaned = cleaned[: -len(suffix)].strip()
    if not cleaned:
        return None
    try:
        num = float(cleaned)
    except ValueError:
        return None
    if not math.isfinite(num):
        return None
    return round(num)


class ModernFormsDataUpdateCoordinator(DataUpdateCoordinator[ModernFormsDeviceState]):
    """Manages local polling, cloud fallback, and hybrid MQTT push for one fan."""

    config_entry: ModernFormsConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ModernFormsConfigEntry,
        *,
        hub: ModernFormsHub,
        client_id: str,
        device_name: str,
        host: str | None = None,
        mac_address: str | None = None,
    ) -> None:
        """Initialize the coordinator for a single Modern Forms device."""
        self.hub = hub
        self._client_id = client_id
        self._device_name = device_name
        self.host = (host or "").strip() or None
        self._mac_address = mac_address or ""
        self.modern_forms: ModernFormsDevice | None = (
            ModernFormsDevice(self.host, session=async_get_clientsession(hass))
            if self.host
            else None
        )

        options = config_entry.options
        self._local_poll_interval = float(
            options.get(CONF_LOCAL_POLL_INTERVAL, DEFAULT_LOCAL_POLL_INTERVAL)
        )
        self._mqtt_heartbeat_interval = float(
            options.get(CONF_MQTT_HEARTBEAT_INTERVAL, DEFAULT_MQTT_HEARTBEAT_INTERVAL)
        )
        self._enable_local_reconcile = bool(
            options.get(CONF_ENABLE_LOCAL_RECONCILE, DEFAULT_ENABLE_LOCAL_RECONCILE)
        )
        self._cloud_push_active = False
        self._bootstrapped_from_cloud = False
        self._shadow_has_light = False
        self._local_config: ConfigInfo | None = None
        self._last_config_poll_ts: float = 0.0
        self._cloud_connected: bool | None = None
        self._cloud_wifi_signal: str | None = None
        self._cloud_local_ip: str | None = None
        self._cloud_firmware_version: str | None = None
        self._cloud_firmware_url: str | None = None
        self._cloud_fan_gen: int | None = None
        self._cloud_is_uvc_fan: bool | None = None
        self._has_cloud_metadata = False
        self._local_ip_probe_failures: dict[str, float] = {}
        self._local_ip_probe_task: asyncio.Task[Any] | None = None
        self._shutdown = False
        self._last_local_command_ts: float = 0.0
        self._command_cooldown = DEFAULT_LOCAL_COMMAND_COOLDOWN_SECONDS
        self._reconcile_debouncer = Debouncer(
            hass,
            _LOGGER,
            cooldown=DEFAULT_RECONCILE_DEBOUNCE_SECONDS,
            immediate=False,
            function=self.async_request_refresh,
        )

        initial_interval = (
            self._local_poll_interval
            if self.has_local_connection
            else float(DEFAULT_CLOUD_FALLBACK_POLL_INTERVAL)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN}_{client_id}",
            update_interval=timedelta(seconds=initial_interval),
        )

    @property
    def client_id(self) -> str:
        """Return the fan's AWS IoT Core ``clientId`` (``MF_<MAC>``)."""
        return self._client_id

    @property
    def device_name(self) -> str:
        """Return the fan's configured/display name."""
        if self.data is not None and self.data.info.device_name:
            return self.data.info.device_name
        return self._device_name

    @property
    def device_identifier(self) -> str:
        """Immutable HA device/entity identifier derived from AWS IoT clientId."""
        return self._client_id.strip().upper()

    @property
    def has_local_connection(self) -> bool:
        """Return True when this fan has a configured local LAN HTTP client."""
        return self.modern_forms is not None

    @property
    def has_light(self) -> bool:
        """Return True when this fan exposes a light kit."""
        if self.data is None:
            return False
        if self.data.info.light_type:
            return True
        if self.data.generation == Generation.GEN4:
            return bool(self.data.state.light_fixtures)
        if not self.has_local_connection or self._bootstrapped_from_cloud:
            return self._shadow_has_light
        return False

    @property
    def cloud_push_active(self) -> bool:
        """Return True when backed by an active MQTT-over-WSS push session."""
        return self._cloud_push_active

    @property
    def has_cloud_metadata(self) -> bool:
        """Return True once at least one cloud shadow metadata snapshot was seen."""
        return self._has_cloud_metadata

    @property
    def cloud_connected(self) -> bool | None:
        """Return the device's AWS IoT shadow ``connected`` flag, if known."""
        return self._cloud_connected

    @property
    def cloud_local_ip(self) -> str | None:
        """Return the validated LAN IPv4 advertised in the cloud shadow, if any."""
        return self._cloud_local_ip

    @property
    def installed_firmware_version(self) -> str | None:
        """Return installed firmware version, preferring local info over cloud."""
        if self.data is not None and self.data.info.firmware_version:
            return self.data.info.firmware_version
        return self._cloud_firmware_version

    @property
    def firmware_update_in_progress(self) -> bool:
        """Return True if local or cloud reports an active firmware download URL."""
        local_url = self.data.info.firmware_url if self.data is not None else ""
        return bool(local_url or self._cloud_firmware_url)

    @property
    def fan_generation_number(self) -> int | None:
        """Return numeric fan generation (1/2/3/4) for firmware target matching."""
        if self.data is not None and self.data.generation == Generation.GEN4:
            return 4
        if self._cloud_fan_gen is not None:
            return self._cloud_fan_gen
        if self.data is not None:
            if self.data.generation == Generation.GEN3:
                return 3
            if self.data.generation == Generation.GEN1_2:
                return 2
        return None

    @property
    def is_uvc_fan(self) -> bool:
        """Return True when cloud metadata marks this device as a UVC fan."""
        return bool(self._cloud_is_uvc_fan)

    @property
    def wifi_signal_raw(self) -> str | None:
        """Return raw Wi-Fi signal strength, preferring live local ``/config-read``."""
        if (
            self.has_local_connection
            and self.last_update_success
            and self._local_config is not None
            and self._local_config.wifi_strength
        ):
            return self._local_config.wifi_strength
        if self._cloud_wifi_signal:
            return self._cloud_wifi_signal
        if self._local_config is not None and self._local_config.wifi_strength:
            return self._local_config.wifi_strength
        return None

    @property
    def wifi_signal_value(self) -> int | None:
        """Return parsed numeric Wi-Fi signal strength, if available."""
        return _parse_wifi_signal(self.wifi_signal_raw)

    @property
    def wifi_signal_is_dbm(self) -> bool:
        """Return True when Wi-Fi signal is reported in dBm (Gen 3/4), else percentage."""
        if self.data is not None and self.data.generation in (
            Generation.GEN3,
            Generation.GEN4,
        ):
            return True
        if self._cloud_fan_gen == 3:
            return True
        val = self.wifi_signal_value
        return val is not None and val < 0

    @callback
    def apply_cloud_shadow_metadata(
        self, shadow: ShadowState, *, full_snapshot: bool = True
    ) -> bool:
        """Store supplemental diagnostic metadata from a cloud shadow snapshot."""
        changed = False
        if not self._has_cloud_metadata:
            self._has_cloud_metadata = True

        if shadow.connected is not None and shadow.connected != self._cloud_connected:
            self._cloud_connected = shadow.connected
            changed = True
        if (
            shadow.wifi_signal is not None
            and shadow.wifi_signal != self._cloud_wifi_signal
        ):
            self._cloud_wifi_signal = shadow.wifi_signal
            changed = True
        if shadow.local_ip is not None:
            valid_ip = _is_valid_lan_ipv4(shadow.local_ip)
            if valid_ip is not None and valid_ip != self._cloud_local_ip:
                self._cloud_local_ip = valid_ip
                changed = True
        if (
            shadow.firmware_version is not None
            and shadow.firmware_version != self._cloud_firmware_version
        ):
            self._cloud_firmware_version = shadow.firmware_version
            changed = True
        if shadow.firmware_url is not None:
            if shadow.firmware_url != self._cloud_firmware_url:
                self._cloud_firmware_url = shadow.firmware_url
                changed = True
        elif full_snapshot or "firmwareUrl" in shadow.raw:
            if self._cloud_firmware_url is not None:
                self._cloud_firmware_url = None
                changed = True
        if shadow.fan_gen is not None and shadow.fan_gen != self._cloud_fan_gen:
            self._cloud_fan_gen = shadow.fan_gen
            changed = True
        if (
            shadow.is_uvc_fan is not None
            and shadow.is_uvc_fan != self._cloud_is_uvc_fan
        ):
            self._cloud_is_uvc_fan = shadow.is_uvc_fan
            changed = True
        return changed

    @callback
    def mark_cloud_bootstrap(self, shadow: ShadowState) -> None:
        """Record that initial state came from an AWS IoT shadow document."""
        self._bootstrapped_from_cloud = True
        self._shadow_has_light = shadow.light_on is not None
        self.apply_cloud_shadow_metadata(shadow, full_snapshot=True)

    def _schedule_local_ip_probe(self, candidate_ip: str) -> None:
        if self._shutdown:
            return
        if self._local_ip_probe_task is not None and not self._local_ip_probe_task.done():
            return
        self._local_ip_probe_task = asyncio.create_task(
            self.async_try_adopt_local_ip(candidate_ip)
        )

    async def async_try_adopt_local_ip(self, candidate_ip: str) -> bool:
        """Probe a cloud-advertised LAN IP and promote to local-first if verified."""
        valid_ip = _is_valid_lan_ipv4(candidate_ip)
        if valid_ip is None:
            return False
        if (
            self.has_local_connection
            and self.last_update_success
            and valid_ip == self.host
        ):
            return False

        now = time.monotonic()
        last_fail = self._local_ip_probe_failures.get(valid_ip)
        if last_fail is not None and (now - last_fail) < DEFAULT_LOCAL_IP_PROBE_COOLDOWN:
            return False

        probe = ModernFormsDevice(valid_ip, session=async_get_clientsession(self.hass))
        try:
            async with asyncio.timeout(5.0):
                device = await probe.update(full_update=True)
        except Exception as err:
            self._local_ip_probe_failures[valid_ip] = time.monotonic()
            _LOGGER.debug(
                "Local IP probe failed for %s at %s: %s",
                self._client_id,
                valid_ip,
                err,
            )
            return False

        probed_cid = normalize_client_id(
            device.info.client_id, device.info.mac_address
        )
        if probed_cid and probed_cid.upper() != self.device_identifier:
            self._local_ip_probe_failures[valid_ip] = time.monotonic()
            _LOGGER.debug(
                "Rejecting cloud localIP %s for %s: responded as %s",
                valid_ip,
                self._client_id,
                probed_cid,
            )
            return False

        cfg: ConfigInfo | None = None
        try:
            async with asyncio.timeout(5.0):
                cfg = await probe.config()
        except Exception as err:
            _LOGGER.debug(
                "Best-effort /config-read failed during local IP probe for %s at %s: %s",
                self._client_id,
                valid_ip,
                err,
            )

        self.host = valid_ip
        self.modern_forms = probe
        self._bootstrapped_from_cloud = False
        self._local_config = cfg
        if cfg is not None:
            self._last_config_poll_ts = time.monotonic()
        self._local_ip_probe_failures.pop(valid_ip, None)

        target_seconds = (
            self._mqtt_heartbeat_interval
            if self._cloud_push_active
            else self._local_poll_interval
        )
        self.update_interval = timedelta(seconds=target_seconds)
        self.hub.persist_device_host(
            self._client_id,
            valid_ip,
            device.info.mac_address or None,
        )
        self.async_set_updated_data(device)
        _LOGGER.info(
            "Adopted verified local LAN IP %s for %s (local-first active)",
            valid_ip,
            self._client_id,
        )
        return True

    @callback
    def note_local_command(self) -> None:
        """Record a local HA command timestamp to suppress brief cloud echo flicker."""
        self._last_local_command_ts = time.monotonic()

    @callback
    def set_cloud_push_active(
        self, active: bool, *, reschedule: bool = True
    ) -> None:
        """Toggle between relaxed heartbeat polling and fast fallback polling."""
        if self._cloud_push_active == active:
            return
        self._cloud_push_active = active
        if self.has_local_connection:
            target_seconds = (
                self._mqtt_heartbeat_interval if active else self._local_poll_interval
            )
        else:
            target_seconds = (
                float(DEFAULT_CLOUD_POLL_INTERVAL)
                if active
                else float(DEFAULT_CLOUD_FALLBACK_POLL_INTERVAL)
            )
        self.update_interval = timedelta(seconds=target_seconds)
        _LOGGER.debug(
            "Fan %s cloud_push_active=%s (local=%s); poll interval now %.1fs",
            self._client_id,
            active,
            self.has_local_connection,
            target_seconds,
        )
        if not active and reschedule and not self._shutdown:
            schedule = getattr(self, "_schedule_refresh", None)
            if callable(schedule):
                schedule()

    async def async_handle_cloud_push(self, doc: ShadowDocument) -> None:
        """Apply an incoming AWS IoT shadow document using the hybrid strategy."""
        if self._shutdown:
            return
        meta_changed = self.apply_cloud_shadow_metadata(
            doc.current, full_snapshot=doc.topic.endswith("/documents")
        )
        if (
            self._cloud_local_ip
            and (not self.has_local_connection or not self.last_update_success)
        ):
            self._schedule_local_ip_probe(self._cloud_local_ip)

        if self.data is None:
            new_dev = shadow_to_device(
                doc.current,
                client_id=self._client_id,
                device_name=self._device_name,
                mac_address=self._mac_address,
            )
            self.mark_cloud_bootstrap(doc.current)
            if self.has_local_connection:
                self.data = new_dev
                self.async_update_listeners()
                if self._enable_local_reconcile:
                    await self._reconcile_debouncer.async_call()
            else:
                self.async_set_updated_data(new_dev)
            return

        patch = extract_shadow_patch(doc)
        if patch is None:
            if meta_changed:
                self.async_update_listeners()
                return
            _LOGGER.debug(
                "Ignoring shadow document with no reported changes for %s",
                self._client_id,
            )
            return

        updated_device, changed = apply_shadow_to_device(self.data, patch)
        if not changed:
            if meta_changed:
                self.async_update_listeners()
            return

        if self.has_local_connection:
            elapsed = time.monotonic() - self._last_local_command_ts
            if self._last_local_command_ts > 0 and elapsed < self._command_cooldown:
                _LOGGER.debug(
                    "Suppressing cloud echo patch for %s (%.2fs after local command)",
                    self._client_id,
                    elapsed,
                )
                if meta_changed:
                    self.async_update_listeners()
                if self._enable_local_reconcile:
                    await self._reconcile_debouncer.async_call()
                return

            # Preserve local LAN availability (last_update_success) and poll schedule.
            self.data = updated_device
            self.async_update_listeners()
            if self._enable_local_reconcile:
                await self._reconcile_debouncer.async_call()
            return

        self.async_set_updated_data(updated_device)

    async def _async_apply_desired_shadow(self, desired: dict[str, Any]) -> None:
        if not desired:
            return
        await self.hub.async_update_shadow(self._client_id, desired)
        if self.data is not None:
            patch = ShadowState.from_dict(desired, client_id=self._client_id)
            updated, changed = apply_shadow_to_device(self.data, patch)
            if changed:
                self.async_set_updated_data(updated)

    def _sleep_shadow_payload(
        self, epoch_key: str, relative_key: str, sleep: int
    ) -> dict[str, int]:
        """Encode sleep timer seconds into the appropriate AWS IoT shadow field."""
        if self.data is not None and self.data.has_relative_timers():
            return {relative_key: 0 if sleep <= 0 else sleep}
        if sleep <= 0:
            return {epoch_key: 0}
        return {epoch_key: int(time.time()) + sleep}

    def _sync_local_device_state(self) -> None:
        """Re-sync coordinator.data to modern_forms._device after local commands."""
        if self.modern_forms is None:
            return
        device = getattr(self.modern_forms, "_device", None)
        if device is not None:
            self.data = device

    async def async_control_fan(
        self,
        *,
        on: bool | None = None,
        speed: int | None = None,
        direction: str | None = None,
        wind: bool | None = None,
        wind_speed: int | None = None,
        sleep: int | None = None,
    ) -> None:
        """Control the fan over local LAN if available, else via AWS IoT shadow."""
        if self.modern_forms is not None:
            kwargs: dict[str, Any] = {}
            if on is not None:
                kwargs["on"] = on
            if speed is not None:
                kwargs["speed"] = speed
            if direction is not None:
                kwargs["direction"] = direction
            if wind is not None:
                kwargs["wind"] = wind
            if wind_speed is not None:
                kwargs["wind_speed"] = wind_speed
            if sleep is not None:
                kwargs["sleep"] = sleep
            await self.modern_forms.fan(**kwargs)
            self._sync_local_device_state()
            return

        if wind is not None or wind_speed is not None:
            raise ModernFormsNotSupportedError(
                "Breeze mode controls require a local LAN connection"
            )
        desired: dict[str, Any] = {}
        if on is not None:
            desired["fanOn"] = on
        if speed is not None:
            desired["fanSpeed"] = speed
        if direction is not None:
            desired["fanDirection"] = direction
        if sleep is not None:
            desired.update(
                self._sleep_shadow_payload("fanSleepTimer", "fanTimer", sleep)
            )
        await self._async_apply_desired_shadow(desired)

    async def async_control_light(
        self,
        address: int | None = None,
        *,
        on: bool | None = None,
        brightness: int | None = None,
        color_temp_kelvin: int | None = None,
        sleep: int | None = None,
    ) -> None:
        """Control the light over local LAN if available, else via AWS IoT shadow."""
        if self.modern_forms is not None:
            kwargs: dict[str, Any] = {}
            if on is not None:
                kwargs["on"] = on
            if brightness is not None:
                kwargs["brightness"] = brightness
            if color_temp_kelvin is not None:
                kwargs["color_temp_kelvin"] = color_temp_kelvin
            if sleep is not None:
                kwargs["sleep"] = sleep
            if address is None:
                await self.modern_forms.light(**kwargs)
            else:
                await self.modern_forms.light_fixture(address, **kwargs)
            self._sync_local_device_state()
            return

        if address is not None or color_temp_kelvin is not None:
            raise ModernFormsNotSupportedError(
                "Addressed light fixtures and color temperature require a local LAN connection"
            )
        desired: dict[str, Any] = {}
        if on is not None:
            desired["lightOn"] = on
        if brightness is not None:
            desired["lightBrightness"] = brightness
        if sleep is not None:
            desired.update(
                self._sleep_shadow_payload("lightSleepTimer", "lightTimer", sleep)
            )
        await self._async_apply_desired_shadow(desired)

    async def async_set_away(self, away: bool) -> None:
        """Toggle Away mode over local LAN if available, else via shadow."""
        if self.modern_forms is not None:
            await self.modern_forms.away(away=away)
            self._sync_local_device_state()
            return
        await self._async_apply_desired_shadow({"awayModeEnabled": away})

    async def async_set_adaptive_learning(self, enabled: bool) -> None:
        """Toggle Adaptive Learning over local LAN if available, else via shadow."""
        if self.modern_forms is not None:
            await self.modern_forms.adaptive_learning(adaptive_learning=enabled)
            self._sync_local_device_state()
            return
        await self._async_apply_desired_shadow({"adaptiveLearning": enabled})

    async def async_reboot(self) -> None:
        """Reboot the fan over local LAN."""
        if self.modern_forms is None:
            raise ModernFormsNotSupportedError(
                "Local connection required to reboot device"
            )
        await self.modern_forms.reboot()

    @override
    async def async_shutdown(self) -> None:
        """Cancel any pending local reconcile timer or IP probe on unload."""
        self._shutdown = True
        self._reconcile_debouncer.async_cancel()
        if self._local_ip_probe_task is not None and not self._local_ip_probe_task.done():
            self._local_ip_probe_task.cancel()
            try:
                await self._local_ip_probe_task
            except asyncio.CancelledError:
                pass
        self._local_ip_probe_task = None
        await super().async_shutdown()

    @override
    async def _async_update_data(self) -> ModernFormsDeviceState:
        """Fetch device state locally when configured, else from AWS IoT shadow."""
        if self.modern_forms is not None:
            try:
                device = await self.modern_forms.update(
                    full_update=not self.last_update_success
                )
            except ModernFormsError as error:
                raise UpdateFailed(f"Invalid response from API: {error}") from error
            self._bootstrapped_from_cloud = False
            now = time.monotonic()
            if (
                self._local_config is None
                or not self.last_update_success
                or (now - self._last_config_poll_ts) >= DEFAULT_CONFIG_POLL_INTERVAL
            ):
                try:
                    self._local_config = await self.modern_forms.config()
                    self._last_config_poll_ts = now
                except ModernFormsError as err:
                    _LOGGER.debug(
                        "Best-effort local /config-read failed for %s: %s",
                        self._client_id,
                        err,
                    )
            return device

        try:
            shadow = await self.hub.async_get_shadow(self._client_id)
        except ModernFormsAuthError as error:
            self.hub.handle_auth_error(error)
            if not self.hub.has_any_local_coordinators:
                raise ConfigEntryAuthFailed(
                    f"Modern Forms cloud authentication failed: {error}"
                ) from error
            raise UpdateFailed(f"Cloud authentication failed: {error}") from error
        except ModernFormsCloudError as error:
            raise UpdateFailed(f"Cloud shadow fetch failed: {error}") from error
        self.mark_cloud_bootstrap(shadow)
        return shadow_to_device(
            shadow,
            client_id=self._client_id,
            device_name=self._device_name,
            mac_address=self._mac_address,
        )
