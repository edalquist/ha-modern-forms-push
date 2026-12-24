"""Shared Modern Forms Hub managing one cloud push connection and all fan coordinators."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import copy
import logging
import re
from typing import Any

from aiomodernforms_cloud import (
    AuthTokens,
    AwsCredentials,
    CloudConfig,
    LatestFirmwareInfo,
    ModernFormsAuthError,
    ModernFormsAuthorizationError,
    ModernFormsCloudAuth,
    ModernFormsCloudClient,
    ModernFormsCloudPushClient,
    ShadowDocument,
    ShadowState,
)

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_HOST, CONF_MAC
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import ssl as ssl_util

from .const import (
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_COGNITO_USERNAME,
    CONF_DEVICE_NAME,
    CONF_DEVICES,
    CONF_REFRESH_TOKEN,
    DEFAULT_FIRMWARE_CHECK_INTERVAL,
    DOMAIN,
)
from .coordinator import ModernFormsDataUpdateCoordinator
from .shadow_merge import shadow_to_device

_LOGGER = logging.getLogger(__name__)
_CLIENT_ID_RE = re.compile(r"MF_[0-9A-Fa-f]{6,16}")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")

StatusListener = Callable[[], None]


class ModernFormsHub:
    """One-time account hub owning all fan coordinators and shared MQTT push."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.email: str = entry.data[CONF_EMAIL]
        self._refresh_token: str = entry.data[CONF_REFRESH_TOKEN]
        self._cognito_username: str = entry.data[CONF_COGNITO_USERNAME]

        secret_override = entry.data.get(CONF_CLIENT_SECRET) or None
        config = (
            CloudConfig(client_secret=secret_override)
            if secret_override
            else CloudConfig()
        )
        session = async_get_clientsession(hass)
        self._auth = ModernFormsCloudAuth(config, session=session)
        self._cloud_client = ModernFormsCloudClient(self._auth, session=session)
        self._push = ModernFormsCloudPushClient(
            self._auth,
            refresh_token=self._refresh_token,
            cognito_username=self._cognito_username,
            ssl_context=ssl_util.get_default_context(),
        )

        self._creds_lock = asyncio.Lock()
        self._cached_creds: AwsCredentials | None = None
        self.coordinators: dict[str, ModernFormsDataUpdateCoordinator] = {}
        self._unsubscribers: dict[str, Callable[[], None]] = {}
        self._push_tasks: set[asyncio.Task[Any]] = set()
        self._status_listeners: list[StatusListener] = []
        self._firmware_listeners: list[StatusListener] = []
        self._latest_firmware: LatestFirmwareInfo | None = None
        self._firmware_task: asyncio.Task[Any] | None = None
        self._hydrate_task: asyncio.Task[Any] | None = None
        self._is_connected = False
        self._last_error: str | None = None
        self._stopping = False
        self._setup_complete = False
        self._reload_scheduled = False
        self._reload_snapshot = self._extract_reload_snapshot(entry)
        self.hub_device_id: str | None = None

        self._unsub_conn = self._push.register_connection_listener(
            self._on_connection_change
        )
        self._unsub_auth = self._push.register_auth_error_listener(
            self._on_auth_error
        )
        self._unsub_token = self._push.register_token_listener(
            self._on_token_refresh
        )

    @staticmethod
    def _extract_reload_snapshot(
        entry: ConfigEntry,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        return (
            copy.deepcopy(dict(entry.options)),
            copy.deepcopy(dict(entry.data.get(CONF_DEVICES) or {})),
        )

    @callback
    def should_reload_for_entry_update(self, entry: ConfigEntry) -> bool:
        """Return True only if reload-relevant options or devices changed."""
        if self._stopping or self._reload_scheduled:
            return False
        new_snapshot = self._extract_reload_snapshot(entry)
        if new_snapshot == self._reload_snapshot:
            return False
        self._reload_snapshot = new_snapshot
        self._reload_scheduled = True
        return True

    @property
    def is_connected(self) -> bool:
        """Return True when MQTT-over-WSS is actively connected."""
        return self._is_connected

    @property
    def last_error(self) -> str | None:
        """Return the last MQTT/auth error message, if any."""
        return self._last_error

    @property
    def setup_complete(self) -> bool:
        """Return True after platforms have finished forwarding for this entry."""
        return self._setup_complete

    @callback
    def mark_setup_complete(self) -> None:
        """Mark initial platform setup complete so promotions can schedule reload."""
        self._setup_complete = True

    @callback
    def schedule_reload_for_promotion(self) -> None:
        """Schedule a one-shot config entry reload after cloud-to-local promotion."""
        if self._stopping or self._reload_scheduled:
            return
        self._reload_scheduled = True
        self.hass.config_entries.async_schedule_reload(self.entry.entry_id)

    @property
    def sanitized_last_error(self) -> str | None:
        """Return a redacted, length-bounded summary of ``last_error``."""
        if not self._last_error:
            return None
        cleaned = _EMAIL_RE.sub("<redacted>", self._last_error)
        cleaned = _CLIENT_ID_RE.sub("<device>", cleaned)
        cleaned = _IPV4_RE.sub("<ip>", cleaned)
        if len(cleaned) > 120:
            cleaned = cleaned[:117] + "..."
        return cleaned

    @property
    def subscribed_devices(self) -> list[str]:
        """Return sorted list of subscribed fan ``clientId``s."""
        return sorted(self.coordinators)

    @property
    def has_any_local_coordinators(self) -> bool:
        """Return True if any managed fan has a local LAN connection."""
        return any(c.has_local_connection for c in self.coordinators.values())

    @callback
    def register_status_listener(self, listener: StatusListener) -> Callable[[], None]:
        """Register a callback notified whenever hub connectivity changes."""
        self._status_listeners.append(listener)

        def _unregister() -> None:
            try:
                self._status_listeners.remove(listener)
            except ValueError:
                pass

        return _unregister

    @property
    def latest_firmware(self) -> LatestFirmwareInfo | None:
        """Return the cached cloud firmware target catalog, if fetched."""
        return self._latest_firmware

    @callback
    def register_firmware_listener(
        self, listener: StatusListener
    ) -> Callable[[], None]:
        """Register a callback notified whenever firmware catalog updates."""
        self._firmware_listeners.append(listener)

        def _unregister() -> None:
            try:
                self._firmware_listeners.remove(listener)
            except ValueError:
                pass

        return _unregister

    @callback
    def _notify_firmware_listeners(self) -> None:
        for listener in list(self._firmware_listeners):
            listener()

    @callback
    def _notify_status_listeners(self) -> None:
        for listener in list(self._status_listeners):
            listener()

    async def _async_get_credentials(
        self, *, force_refresh: bool = False
    ) -> AwsCredentials:
        async with self._creds_lock:
            if (
                not force_refresh
                and self._cached_creds is not None
                and not self._cached_creds.is_expiring(skew_seconds=120)
            ):
                return self._cached_creds
            prev_identity_id = (
                self._cached_creds.identity_id
                if self._cached_creds is not None and not force_refresh
                else None
            )
            tokens = await self._auth.refresh(
                self._refresh_token,
                username=self._cognito_username,
            )
            self._refresh_token = tokens.refresh_token
            self._cognito_username = tokens.cognito_username
            self._push.update_tokens(self._refresh_token, self._cognito_username)
            self._persist_refresh_token_if_changed()
            self._cached_creds = await self._auth.get_aws_credentials(
                tokens.id_token, identity_id=prev_identity_id
            )
            return self._cached_creds

    async def async_get_shadow(self, client_id: str) -> ShadowState:
        """Fetch a device's current AWS IoT shadow via REST."""
        creds = await self._async_get_credentials()
        try:
            return await self._cloud_client.get_shadow(client_id, creds)
        except ModernFormsAuthorizationError:
            self._cached_creds = None
            creds = await self._async_get_credentials(force_refresh=True)
            return await self._cloud_client.get_shadow(client_id, creds)

    async def async_update_shadow(
        self, client_id: str, desired: dict[str, Any]
    ) -> ShadowState:
        """Update a device's desired AWS IoT shadow via REST."""
        creds = await self._async_get_credentials()
        try:
            return await self._cloud_client.update_shadow(client_id, desired, creds)
        except ModernFormsAuthorizationError:
            self._cached_creds = None
            creds = await self._async_get_credentials(force_refresh=True)
            return await self._cloud_client.update_shadow(client_id, desired, creds)

    async def async_get_latest_firmware(self) -> LatestFirmwareInfo:
        """Fetch the latest firmware release catalog via ``windermierGetLatestFirmware2``."""
        creds = await self._async_get_credentials()
        try:
            return await self._cloud_client.get_latest_firmware(creds)
        except ModernFormsAuthorizationError:
            self._cached_creds = None
            creds = await self._async_get_credentials(force_refresh=True)
            return await self._cloud_client.get_latest_firmware(creds)

    async def async_refresh_latest_firmware(self) -> LatestFirmwareInfo | None:
        """Best-effort refresh of cached firmware catalog; never breaks local operation."""
        try:
            info = await self.async_get_latest_firmware()
        except ModernFormsAuthError as err:
            self.handle_auth_error(err)
            return self._latest_firmware
        except Exception as err:
            _LOGGER.debug("Failed to refresh Modern Forms firmware catalog: %s", err)
            return self._latest_firmware

        if info != self._latest_firmware:
            self._latest_firmware = info
            self._notify_firmware_listeners()
        return self._latest_firmware

    @callback
    def persist_device_host(
        self, client_id: str, host: str, mac: str | None = None
    ) -> None:
        """Persist a verified local LAN IP into ``entry.data`` without reloading."""
        devices = {
            cid: dict(info)
            for cid, info in (self.entry.data.get(CONF_DEVICES) or {}).items()
        }
        info = dict(devices.get(client_id) or {CONF_CLIENT_ID: client_id})
        changed = False
        if info.get(CONF_HOST) != host:
            info[CONF_HOST] = host
            changed = True
        if mac and not info.get(CONF_MAC):
            info[CONF_MAC] = mac
            changed = True
        if not changed:
            return
        devices[client_id] = info
        new_data = dict(self.entry.data)
        new_data[CONF_DEVICES] = devices
        # Sync reload snapshot before updating entry so we do not trigger a reload loop.
        self._reload_snapshot = (
            copy.deepcopy(dict(self.entry.options)),
            copy.deepcopy(devices),
        )
        self.hass.config_entries.async_update_entry(self.entry, data=new_data)

    async def async_initialize_devices(self) -> None:
        """Create and prime a coordinator for every device in ``entry.data['devices']``."""
        devices_cfg: dict[str, dict[str, Any]] = dict(
            self.entry.data.get(CONF_DEVICES) or {}
        )
        auth_error: ModernFormsAuthError | None = None

        for client_id, info in devices_cfg.items():
            name = str(info.get(CONF_DEVICE_NAME) or client_id)
            host = info.get(CONF_HOST) or None
            mac = info.get(CONF_MAC) or None
            coordinator = ModernFormsDataUpdateCoordinator(
                self.hass,
                self.entry,
                hub=self,
                client_id=client_id,
                device_name=name,
                host=host,
                mac_address=mac,
            )
            try:
                await coordinator.async_config_entry_first_refresh()
            except ConfigEntryAuthFailed as err:
                auth_error = (
                    err.__cause__
                    if isinstance(err.__cause__, ModernFormsAuthError)
                    else ModernFormsAuthError(str(err))
                )
                await coordinator.async_shutdown()
                continue
            except Exception as err:
                _LOGGER.warning(
                    "Initial refresh failed for %s (%s): %s; attempting cloud shadow bootstrap",
                    name,
                    client_id,
                    err,
                )
                try:
                    shadow = await self.async_get_shadow(client_id)
                    coordinator.data = shadow_to_device(
                        shadow,
                        client_id=client_id,
                        device_name=name,
                        mac_address=mac,
                    )
                    coordinator.mark_cloud_bootstrap(shadow)
                except ModernFormsAuthError as auth_err:
                    auth_error = auth_err
                    _LOGGER.warning(
                        "Cloud shadow bootstrap auth failed for %s (%s): %s",
                        name,
                        client_id,
                        auth_err,
                    )
                    await coordinator.async_shutdown()
                    continue
                except Exception as cloud_err:
                    _LOGGER.warning(
                        "Cloud shadow bootstrap also failed for %s (%s): %s; "
                        "skipping until next reload",
                        name,
                        client_id,
                        cloud_err,
                    )
                    await coordinator.async_shutdown()
                    continue

            self.attach_coordinator(coordinator)
            if coordinator.cloud_local_ip and (
                not coordinator.has_local_connection
                or not coordinator.last_update_success
            ):
                await coordinator.async_try_adopt_local_ip(coordinator.cloud_local_ip)

        if devices_cfg and not self.coordinators:
            if auth_error is not None:
                raise ConfigEntryAuthFailed(
                    f"Modern Forms authentication failed: {auth_error}"
                ) from auth_error
            raise ConfigEntryNotReady(
                "Could not initialize any Modern Forms devices; retrying"
            )

        if auth_error is not None:
            self.handle_auth_error(auth_error)

    @callback
    def attach_coordinator(self, coordinator: ModernFormsDataUpdateCoordinator) -> None:
        """Register a fan coordinator on the shared MQTT push client."""
        client_id = coordinator.client_id
        if client_id in self._unsubscribers:
            self._unsubscribers.pop(client_id)()

        def _handle_doc(doc: ShadowDocument) -> None:
            if self._stopping:
                return
            task = self.hass.async_create_task(
                coordinator.async_handle_cloud_push(doc)
            )
            self._push_tasks.add(task)
            task.add_done_callback(self._push_tasks.discard)

        self.coordinators[client_id] = coordinator
        self._unsubscribers[client_id] = self._push.register_device(
            client_id, _handle_doc
        )
        coordinator.set_cloud_push_active(self._is_connected)
        self._notify_status_listeners()

    @callback
    def detach_coordinator(self, coordinator: ModernFormsDataUpdateCoordinator) -> None:
        """Unsubscribe a fan coordinator and revert it to fallback polling."""
        client_id = coordinator.client_id
        if client_id in self._unsubscribers:
            self._unsubscribers.pop(client_id)()
        self.coordinators.pop(client_id, None)
        coordinator.set_cloud_push_active(False)
        self._notify_status_listeners()

    @callback
    def _on_token_refresh(self, tokens: AuthTokens) -> None:
        """Persist Cognito tokens rotated by the MQTT push supervisor."""
        self._refresh_token = tokens.refresh_token
        self._cognito_username = tokens.cognito_username
        self._persist_refresh_token_if_changed()

    @callback
    def _on_connection_change(self, connected: bool, error: str | None) -> None:
        self._is_connected = connected
        self._last_error = error
        for coordinator in list(self.coordinators.values()):
            coordinator.set_cloud_push_active(connected)
        self._notify_status_listeners()

    @callback
    def handle_auth_error(self, error: ModernFormsAuthError) -> None:
        """Invalidate cached credentials and start HA reauth while keeping LAN active."""
        self._cached_creds = None
        self._on_auth_error(error)

    @callback
    def _on_auth_error(self, error: ModernFormsAuthError) -> None:
        _LOGGER.warning(
            "Modern Forms cloud authentication failed (%s); "
            "starting reauth while keeping local control active",
            error,
        )
        self._is_connected = False
        self._last_error = str(error)
        for coordinator in list(self.coordinators.values()):
            coordinator.set_cloud_push_active(False)
        self._notify_status_listeners()
        self.entry.async_start_reauth(self.hass)

    @callback
    def _persist_refresh_token_if_changed(self) -> None:
        if (
            self._refresh_token
            and (
                self._refresh_token != self.entry.data.get(CONF_REFRESH_TOKEN)
                or self._cognito_username != self.entry.data.get(CONF_COGNITO_USERNAME)
            )
        ):
            new_data = dict(self.entry.data)
            new_data[CONF_REFRESH_TOKEN] = self._refresh_token
            new_data[CONF_COGNITO_USERNAME] = self._cognito_username
            self.hass.config_entries.async_update_entry(self.entry, data=new_data)

    @callback
    def register_hub_device(self) -> str:
        """Register the shared Hub device in HA's device registry."""
        dev_reg = dr.async_get(self.hass)
        hub_device = dev_reg.async_get_or_create(
            config_entry_id=self.entry.entry_id,
            identifiers={(DOMAIN, self.entry.entry_id)},
            name="Modern Forms Hub",
            manufacturer="Modern Forms",
            model="AWS IoT Core MQTT-over-WSS",
            entry_type=dr.DeviceEntryType.SERVICE,
        )
        self.hub_device_id = hub_device.id
        return hub_device.id

    async def _firmware_refresh_loop(self) -> None:
        while not self._stopping:
            await self.async_refresh_latest_firmware()
            try:
                await asyncio.sleep(DEFAULT_FIRMWARE_CHECK_INTERVAL)
            except asyncio.CancelledError:
                return

    async def _async_hydrate_cloud_metadata(self) -> None:
        for coordinator in list(self.coordinators.values()):
            if self._stopping:
                return
            if coordinator.has_cloud_metadata:
                continue
            try:
                shadow = await self.async_get_shadow(coordinator.client_id)
            except ModernFormsAuthError as err:
                self.handle_auth_error(err)
                return
            except Exception as err:
                _LOGGER.debug(
                    "Best-effort cloud metadata hydration failed for %s: %s",
                    coordinator.client_id,
                    err,
                )
                continue
            if self._stopping:
                return
            if coordinator.apply_cloud_shadow_metadata(
                shadow, full_snapshot=True, mark_hydrated=True
            ):
                coordinator.async_update_listeners()
            if (
                coordinator.cloud_local_ip
                and (
                    not coordinator.has_local_connection
                    or not coordinator.last_update_success
                )
            ):
                await coordinator.async_try_adopt_local_ip(coordinator.cloud_local_ip)

    async def async_start(self) -> None:
        """Start the shared MQTT push supervisor task."""
        await self._push.start()
        if not self._stopping:
            self._firmware_task = self.entry.async_create_background_task(
                self.hass,
                self._firmware_refresh_loop(),
                name=f"{DOMAIN}_{self.entry.entry_id}_firmware",
            )
            self._hydrate_task = self.entry.async_create_background_task(
                self.hass,
                self._async_hydrate_cloud_metadata(),
                name=f"{DOMAIN}_{self.entry.entry_id}_hydrate",
            )

    async def async_stop(self) -> None:
        """Stop MQTT push and shut down all fan coordinators cleanly."""
        self._stopping = True
        self._unsub_conn()
        self._unsub_auth()
        self._unsub_token()
        for bg_task in (self._firmware_task, self._hydrate_task):
            if bg_task is not None and not bg_task.done():
                bg_task.cancel()
        bg_pending = [
            t for t in (self._firmware_task, self._hydrate_task) if t is not None
        ]
        if bg_pending:
            await asyncio.gather(*bg_pending, return_exceptions=True)
        self._firmware_task = None
        self._hydrate_task = None
        await self._push.stop()
        self._persist_refresh_token_if_changed()
        self._is_connected = False
        for unsub in list(self._unsubscribers.values()):
            unsub()
        self._unsubscribers.clear()

        pending_tasks = list(self._push_tasks)
        for task in pending_tasks:
            task.cancel()
        if pending_tasks:
            await asyncio.gather(*pending_tasks, return_exceptions=True)
        self._push_tasks.clear()

        for coordinator in list(self.coordinators.values()):
            await coordinator.async_shutdown()
        self.coordinators.clear()
        self._notify_status_listeners()
