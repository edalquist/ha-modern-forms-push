"""One-time Hub + Multi-Device config flow for Modern Forms Push."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
import re
from typing import Any, override

from aiomodernforms import ModernFormsDevice, ModernFormsError
from aiomodernforms_cloud import (
    CloudConfig,
    ModernFormsAuthError,
    ModernFormsCloudAuth,
    ModernFormsCloudClient,
    ModernFormsCloudError,
)
from homeassistant.components.zeroconf import async_get_async_instance
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_EMAIL, CONF_HOST, CONF_MAC, CONF_PASSWORD
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
import probatio
from zeroconf import IPVersion, ServiceStateChange
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo

from .const import (
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_COGNITO_USERNAME,
    CONF_DEVICE_NAME,
    CONF_DEVICES,
    CONF_ENABLE_LOCAL_RECONCILE,
    CONF_LOCAL_POLL_INTERVAL,
    CONF_MQTT_HEARTBEAT_INTERVAL,
    CONF_REFRESH_TOKEN,
    CONF_SYNC_CLOUD_DEVICES,
    DEFAULT_ENABLE_LOCAL_RECONCILE,
    DEFAULT_LOCAL_POLL_INTERVAL,
    DEFAULT_MQTT_HEARTBEAT_INTERVAL,
    DEFAULT_ZEROCONF_SCAN_SECONDS,
    DOMAIN,
)
from .coordinator import _is_valid_lan_ipv4
from .shadow_merge import normalize_client_id

_LOGGER = logging.getLogger(__name__)
_EASYLINK_SERVICE_TYPE = "_easylink._tcp.local."
_KNOWN_PREFIX_MAC_RE = re.compile(
    r"(?:^|[^A-Za-z0-9])(?:mf_fan|mf|wac)[_-]?([0-9A-Fa-f][0-9A-Fa-f:-]{4,16}[0-9A-Fa-f])$",
    re.IGNORECASE,
)

ACCOUNT_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_EMAIL): str,
        probatio.Required(CONF_PASSWORD): str,
    }
)
REAUTH_SCHEMA = probatio.Schema({probatio.Required(CONF_PASSWORD): str})


def _extract_zeroconf_mac(properties: Mapping[Any, Any] | None) -> str:
    """Case-insensitively extract the MAC TXT property from Zeroconf properties."""
    if not properties:
        return ""
    for key, value in properties.items():
        key_str = key.decode("utf-8", errors="ignore") if isinstance(key, bytes) else str(key)
        if key_str.lower() == CONF_MAC and value:
            if isinstance(value, bytes):
                return value.decode("utf-8", errors="ignore").strip()
            return str(value).strip()
    return ""


def _extract_mac_suffix(service_name: str) -> str | None:
    """Extract a MAC suffix only from known Modern Forms / EasyLink service names."""
    short = service_name.removesuffix(f".{_EASYLINK_SERVICE_TYPE}").removesuffix(".")
    match = _KNOWN_PREFIX_MAC_RE.search(short)
    if match:
        mac = match.group(1).replace(":", "").replace("-", "").upper()
        if 6 <= len(mac) <= 12:
            return mac
    return None


def _probed_device_matches(client_id: str, device: ModernFormsDevice) -> bool:
    """Verify a locally probed fan matches the target AWS IoT ``client_id``."""
    probed_cid = normalize_client_id(
        device.info.client_id, device.info.mac_address
    )
    if not probed_cid:
        return False
    return probed_cid.upper() == client_id.strip().upper()


async def _async_discover_lan_ips(
    hass: HomeAssistant,
    timeout: float = DEFAULT_ZEROCONF_SCAN_SECONDS,
) -> dict[str, str]:
    """Scan ``_easylink._tcp.local.`` via HA's Zeroconf and return ``{MAC_SUFFIX: IP}``."""
    found: dict[str, str] = {}
    service_names: set[str] = set()
    try:
        aiozc = await async_get_async_instance(hass)

        def _on_state_change(
            zeroconf: object,
            service_type: str,
            name: str,
            state_change: ServiceStateChange,
        ) -> None:
            del zeroconf, service_type
            if state_change in (ServiceStateChange.Added, ServiceStateChange.Updated):
                service_names.add(name)

        browser = AsyncServiceBrowser(
            aiozc.zeroconf,
            _EASYLINK_SERVICE_TYPE,
            handlers=[_on_state_change],
        )
        try:
            await asyncio.sleep(timeout)

            async def _probe_service(name: str) -> tuple[str | None, str | None]:
                info = AsyncServiceInfo(_EASYLINK_SERVICE_TYPE, name)
                loaded = await info.async_request(aiozc.zeroconf, 1500)
                if not loaded:
                    return None, None
                ipv4 = [
                    addr
                    for addr in info.parsed_addresses(version=IPVersion.V4Only)
                    if not addr.startswith("127.")
                ]
                if not ipv4:
                    return None, None
                txt_mac = _extract_zeroconf_mac(getattr(info, "properties", None))
                mac_hint = (
                    txt_mac.replace(":", "").replace("-", "").upper()
                    if txt_mac
                    else _extract_mac_suffix(name)
                )
                return mac_hint, ipv4[0]

            results = await asyncio.gather(
                *(_probe_service(name) for name in sorted(service_names)),
                return_exceptions=True,
            )
            for res in results:
                if isinstance(res, tuple):
                    mac_suffix, ip = res
                    if mac_suffix and ip:
                        found[mac_suffix] = ip
        finally:
            await browser.async_cancel()
    except Exception as err:
        _LOGGER.debug("Zeroconf scan skipped/failed during setup: %s", err)
    return found


def _match_ip_for_client_id(client_id: str, lan_ips: dict[str, str]) -> str:
    suffix = client_id.replace("MF_", "").replace(":", "").replace("-", "").upper()
    if suffix in lan_ips:
        return lan_ips[suffix]
    for mac_hint, ip in lan_ips.items():
        if suffix.endswith(mac_hint) or mac_hint.endswith(suffix):
            return ip
    return ""


async def _async_fetch_shadow_hints(
    client: Any,
    creds: Any,
    client_ids: list[str],
) -> dict[str, tuple[str, str]]:
    """Best-effort lookup of ``(localIP, mac)`` from AWS IoT shadows."""
    get_shadow = getattr(client, "get_shadow", None)
    if not callable(get_shadow) or not client_ids:
        return {}
    results = await asyncio.gather(
        *(get_shadow(cid, creds) for cid in client_ids),
        return_exceptions=True,
    )
    hints: dict[str, tuple[str, str]] = {}
    for cid, res in zip(client_ids, results, strict=True):
        if isinstance(res, BaseException):
            _LOGGER.debug("Shadow IP hint lookup failed for %s: %s", cid, res)
            continue
        valid_ip = _is_valid_lan_ipv4(getattr(res, "local_ip", None))
        mac = str(getattr(res, "mac", None) or "").strip()
        if valid_ip or mac:
            hints[cid] = (valid_ip or "", mac)
    return hints


def _device_label(client_id: str, name: str) -> str:
    """Return a human-friendly device label containing both name and ID."""
    if name and name != client_id:
        return f"{name} ({client_id})"
    return client_id


def _device_name_field_key(client_id: str, name: str) -> str:
    """Return the form field key for a fan's display name."""
    return f"{_device_label(client_id, name)} — Name"


def _device_host_field_key(client_id: str, name: str) -> str:
    """Return the form field key for a fan's local IP or hostname."""
    return f"{_device_label(client_id, name)} — Local IP"


class ModernFormsPushFlowHandler(ConfigFlow, domain=DOMAIN):  # type: ignore[call-arg]
    """One-time Hub setup discovering all fans on a Modern Forms account."""

    VERSION = 1

    def __init__(self) -> None:
        self._email: str = ""
        self._refresh_token: str = ""
        self._cognito_username: str = ""
        self._discovered_devices: dict[str, dict[str, str]] = {}
        self._reauth_entry: ConfigEntry | None = None

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow for editing local IPs and polling intervals."""
        del config_entry
        return ModernFormsPushOptionsFlow()

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: Sign in once to discover all fans and set up shared MQTT push."""
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]

            await self.async_set_unique_id(email.lower())
            self._abort_if_unique_id_configured()

            session = async_get_clientsession(self.hass)
            config = CloudConfig()
            auth = ModernFormsCloudAuth(config, session=session)
            client = ModernFormsCloudClient(auth, session=session)
            try:
                tokens = await auth.authenticate(email, password)
                creds = await auth.get_aws_credentials(tokens.id_token)
                cloud_devices = await client.list_devices(email, creds)
            except ModernFormsAuthError:
                errors["base"] = "invalid_auth"
            except ModernFormsCloudError:
                errors["base"] = "cannot_connect"
            else:
                lan_ips = await _async_discover_lan_ips(self.hass)
                matched_ips = {
                    dev.client_id: _match_ip_for_client_id(dev.client_id, lan_ips)
                    for dev in cloud_devices
                }
                missing_ids = [
                    cid for cid, ip in matched_ips.items() if not ip
                ]
                shadow_hints = await _async_fetch_shadow_hints(
                    client, creds, missing_ids
                )
                devices: dict[str, dict[str, str]] = {}
                for dev in cloud_devices:
                    hint_ip, hint_mac = shadow_hints.get(dev.client_id, ("", ""))
                    devices[dev.client_id] = {
                        CONF_CLIENT_ID: dev.client_id,
                        CONF_DEVICE_NAME: dev.device_name or dev.client_id,
                        CONF_HOST: matched_ips[dev.client_id] or hint_ip,
                        CONF_MAC: hint_mac,
                    }
                self._email = email
                self._refresh_token = tokens.refresh_token
                self._cognito_username = tokens.cognito_username
                self._discovered_devices = devices

                if not devices:
                    return self.async_create_entry(
                        title=f"Modern Forms ({email})",
                        data={
                            CONF_EMAIL: email,
                            CONF_REFRESH_TOKEN: tokens.refresh_token,
                            CONF_COGNITO_USERNAME: tokens.cognito_username,
                            CONF_DEVICES: {},
                        },
                    )
                return await self.async_step_devices()

        return self.async_show_form(
            step_id="user",
            data_schema=ACCOUNT_SCHEMA,
            errors=errors,
        )

    async def async_step_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2: Review discovered fans and optionally confirm/enter local LAN IPs."""
        errors: dict[str, str] = {}

        if user_input is not None:
            session = async_get_clientsession(self.hass)
            final_devices: dict[str, dict[str, str]] = {}
            for client_id, info in self._discovered_devices.items():
                stored_name = info.get(CONF_DEVICE_NAME, client_id)
                name_key = _device_name_field_key(client_id, stored_name)
                host_key = _device_host_field_key(client_id, stored_name)
                entered_name = (
                    str(user_input.get(name_key) or "").strip()
                    if name_key in user_input
                    else stored_name
                )
                host = str(user_input.get(host_key) or "").strip()
                mac = info.get(CONF_MAC, "")
                if host:
                    device = ModernFormsDevice(host, session=session)
                    try:
                        device = await device.update()
                    except ValueError:
                        errors[host_key] = "invalid_host"
                        continue
                    except ModernFormsError:
                        errors[host_key] = "cannot_connect"
                        continue
                    if not _probed_device_matches(client_id, device):
                        errors[host_key] = "wrong_device"
                        continue
                    mac = device.info.mac_address or mac
                    resolved_name = (
                        entered_name
                        if (entered_name and entered_name != client_id)
                        else (device.info.device_name or stored_name or client_id)
                    )
                else:
                    resolved_name = entered_name or stored_name or client_id
                final_devices[client_id] = {
                    CONF_CLIENT_ID: client_id,
                    CONF_DEVICE_NAME: resolved_name,
                    CONF_HOST: host,
                    CONF_MAC: mac,
                }

            if not errors:
                # Password is never stored; only refresh_token is persisted.
                return self.async_create_entry(
                    title=f"Modern Forms ({self._email})",
                    data={
                        CONF_EMAIL: self._email,
                        CONF_REFRESH_TOKEN: self._refresh_token,
                        CONF_COGNITO_USERNAME: self._cognito_username,
                        CONF_DEVICES: final_devices,
                    },
                )

        schema_dict: dict[Any, Any] = {}
        device_lines: list[str] = []
        for client_id, info in self._discovered_devices.items():
            stored_name = info.get(CONF_DEVICE_NAME, client_id)
            name_key = _device_name_field_key(client_id, stored_name)
            host_key = _device_host_field_key(client_id, stored_name)
            default_name = (
                str(user_input.get(name_key) or "")
                if user_input is not None and name_key in user_input
                else stored_name
            )
            default_ip = (
                str(user_input.get(host_key) or "")
                if user_input is not None
                else info.get(CONF_HOST, "")
            )
            schema_dict[probatio.Optional(name_key, default=default_name)] = str
            schema_dict[probatio.Optional(host_key, default=default_ip)] = str
            status = (
                f"auto-matched {default_ip}"
                if default_ip
                else "no local IP yet (cloud fallback)"
            )
            device_lines.append(f"- {stored_name} (`{client_id}`): {status}")

        return self.async_show_form(
            step_id="devices",
            data_schema=probatio.Schema(schema_dict),
            errors=errors,
            description_placeholders={
                "count": str(len(self._discovered_devices)),
                "devices_list": "\n".join(device_lines),
            },
        )

    @override
    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """Auto-update a matching fan's local IP on an existing Hub entry."""
        host = _is_valid_lan_ipv4(discovery_info.host)
        if host is None:
            return self.async_abort(reason="cannot_connect")
        mac = _extract_zeroconf_mac(discovery_info.properties)
        mac_clean = mac.replace(":", "").replace("-", "").upper()
        name_suffix = _extract_mac_suffix(discovery_info.name) or ""

        unique_hint = (
            f"MF_{mac_clean}"
            if mac_clean
            else f"MF_{name_suffix}"
            if name_suffix
            else discovery_info.name
        )
        await self.async_set_unique_id(unique_hint)

        for entry in self._async_current_entries():
            devices = dict(entry.data.get(CONF_DEVICES) or {})
            for client_id, info in devices.items():
                cid_suffix = client_id.replace("MF_", "").upper()
                info_mac = (
                    (info.get(CONF_MAC) or "").replace(":", "").replace("-", "").upper()
                )
                matched = (
                    (mac_clean and mac_clean in (cid_suffix, info_mac))
                    or (name_suffix and cid_suffix.endswith(name_suffix))
                )
                if matched:
                    if info.get(CONF_HOST) != host or (mac and not info.get(CONF_MAC)):
                        updated_info = dict(info)
                        updated_info[CONF_HOST] = host
                        if mac:
                            updated_info[CONF_MAC] = mac
                        devices[client_id] = updated_info
                        new_data = dict(entry.data)
                        new_data[CONF_DEVICES] = devices
                        # Update listener handles reloading the hub entry once.
                        self.hass.config_entries.async_update_entry(
                            entry, data=new_data
                        )
                    return self.async_abort(reason="already_configured")

        return self.async_abort(reason="no_hub_configured")

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle reauthentication when the Cognito refresh token expires."""
        del entry_data
        self._reauth_entry = self._get_reauth_entry()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Prompt for password to obtain a fresh Cognito refresh token."""
        assert self._reauth_entry is not None
        email: str = self._reauth_entry.data[CONF_EMAIL]
        secret_override: str | None = (
            self._reauth_entry.data.get(CONF_CLIENT_SECRET) or None
        )
        errors: dict[str, str] = {}

        if user_input is not None:
            session = async_get_clientsession(self.hass)
            config = (
                CloudConfig(client_secret=secret_override)
                if secret_override
                else CloudConfig()
            )
            auth = ModernFormsCloudAuth(config, session=session)
            try:
                tokens = await auth.authenticate(email, user_input[CONF_PASSWORD])
            except ModernFormsAuthError:
                errors["base"] = "invalid_auth"
            except ModernFormsCloudError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    self._reauth_entry,
                    data_updates={
                        CONF_REFRESH_TOKEN: tokens.refresh_token,
                        CONF_COGNITO_USERNAME: tokens.cognito_username,
                    },
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            description_placeholders={"email": email},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow the user to refresh cloud credentials via Reconfigure."""
        reconfigure_entry = self._get_reconfigure_entry()
        email: str = reconfigure_entry.data[CONF_EMAIL]
        secret_override: str | None = (
            reconfigure_entry.data.get(CONF_CLIENT_SECRET) or None
        )
        errors: dict[str, str] = {}

        if user_input is not None:
            session = async_get_clientsession(self.hass)
            config = (
                CloudConfig(client_secret=secret_override)
                if secret_override
                else CloudConfig()
            )
            auth = ModernFormsCloudAuth(config, session=session)
            try:
                tokens = await auth.authenticate(email, user_input[CONF_PASSWORD])
            except ModernFormsAuthError:
                errors["base"] = "invalid_auth"
            except ModernFormsCloudError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    reconfigure_entry,
                    data_updates={
                        CONF_REFRESH_TOKEN: tokens.refresh_token,
                        CONF_COGNITO_USERNAME: tokens.cognito_username,
                    },
                    reason="reconfigure_successful",
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=REAUTH_SCHEMA,
            description_placeholders={"email": email},
            errors=errors,
        )


class ModernFormsPushOptionsFlow(OptionsFlow):
    """Edit fan local IPs, sync newly added cloud devices, and tune polling intervals."""

    @override
    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show hub options form."""
        devices: dict[str, dict[str, str]] = {
            cid: dict(info)
            for cid, info in (self.config_entry.data.get(CONF_DEVICES) or {}).items()
        }
        errors: dict[str, str] = {}
        refreshed_token: str | None = None
        refreshed_username: str | None = None

        if user_input is not None:
            session = async_get_clientsession(self.hass)
            for client_id, info in devices.items():
                stored_name = info.get(CONF_DEVICE_NAME, client_id)
                name_key = _device_name_field_key(client_id, stored_name)
                host_key = _device_host_field_key(client_id, stored_name)
                entered_name = (
                    str(user_input.get(name_key) or "").strip()
                    if name_key in user_input
                    else stored_name
                )
                host = str(user_input.get(host_key) or "").strip()
                if host:
                    device = ModernFormsDevice(host, session=session)
                    try:
                        device = await device.update()
                    except ValueError:
                        errors[host_key] = "invalid_host"
                        continue
                    except ModernFormsError:
                        errors[host_key] = "cannot_connect"
                        continue
                    if not _probed_device_matches(client_id, device):
                        errors[host_key] = "wrong_device"
                        continue
                    info[CONF_MAC] = device.info.mac_address or info.get(CONF_MAC, "")
                    info[CONF_DEVICE_NAME] = (
                        entered_name
                        if (entered_name and entered_name != client_id)
                        else (device.info.device_name or stored_name or client_id)
                    )
                else:
                    info[CONF_DEVICE_NAME] = entered_name or stored_name or client_id
                info[CONF_HOST] = host

            if not errors and user_input.get(CONF_SYNC_CLOUD_DEVICES):
                try:
                    secret_override = (
                        self.config_entry.data.get(CONF_CLIENT_SECRET) or None
                    )
                    config = (
                        CloudConfig(client_secret=secret_override)
                        if secret_override
                        else CloudConfig()
                    )
                    auth = ModernFormsCloudAuth(config, session=session)
                    client = ModernFormsCloudClient(auth, session=session)
                    tokens = await auth.refresh(
                        self.config_entry.data[CONF_REFRESH_TOKEN],
                        username=self.config_entry.data[CONF_COGNITO_USERNAME],
                    )
                    refreshed_token = tokens.refresh_token
                    refreshed_username = tokens.cognito_username
                    creds = await auth.get_aws_credentials(tokens.id_token)
                    cloud_devices = await client.list_devices(
                        self.config_entry.data[CONF_EMAIL], creds
                    )
                    lan_ips = await _async_discover_lan_ips(self.hass)
                    new_cloud = [
                        dev for dev in cloud_devices if dev.client_id not in devices
                    ]
                    matched_ips = {
                        dev.client_id: _match_ip_for_client_id(dev.client_id, lan_ips)
                        for dev in new_cloud
                    }
                    missing_ids = [
                        cid for cid, ip in matched_ips.items() if not ip
                    ]
                    shadow_hints = await _async_fetch_shadow_hints(
                        client, creds, missing_ids
                    )
                    for dev in new_cloud:
                        hint_ip, hint_mac = shadow_hints.get(dev.client_id, ("", ""))
                        devices[dev.client_id] = {
                            CONF_CLIENT_ID: dev.client_id,
                            CONF_DEVICE_NAME: dev.device_name or dev.client_id,
                            CONF_HOST: matched_ips[dev.client_id] or hint_ip,
                            CONF_MAC: hint_mac,
                        }
                except ModernFormsAuthError:
                    errors["base"] = "invalid_auth"
                except ModernFormsCloudError:
                    errors["base"] = "cannot_connect"

            if not errors:
                new_data = dict(self.config_entry.data)
                new_data[CONF_DEVICES] = devices
                if refreshed_token:
                    new_data[CONF_REFRESH_TOKEN] = refreshed_token
                if refreshed_username:
                    new_data[CONF_COGNITO_USERNAME] = refreshed_username
                new_options = {
                    CONF_LOCAL_POLL_INTERVAL: user_input[CONF_LOCAL_POLL_INTERVAL],
                    CONF_MQTT_HEARTBEAT_INTERVAL: user_input[
                        CONF_MQTT_HEARTBEAT_INTERVAL
                    ],
                    CONF_ENABLE_LOCAL_RECONCILE: user_input[
                        CONF_ENABLE_LOCAL_RECONCILE
                    ],
                }
                if new_data != dict(self.config_entry.data):
                    self.hass.config_entries.async_update_entry(
                        self.config_entry,
                        data=new_data,
                        options=new_options,
                    )
                return self.async_create_entry(
                    title="",
                    data=new_options,
                )

        options = self.config_entry.options
        default_local_poll = (
            user_input.get(CONF_LOCAL_POLL_INTERVAL, DEFAULT_LOCAL_POLL_INTERVAL)
            if user_input is not None
            else options.get(CONF_LOCAL_POLL_INTERVAL, DEFAULT_LOCAL_POLL_INTERVAL)
        )
        default_mqtt_hb = (
            user_input.get(
                CONF_MQTT_HEARTBEAT_INTERVAL, DEFAULT_MQTT_HEARTBEAT_INTERVAL
            )
            if user_input is not None
            else options.get(
                CONF_MQTT_HEARTBEAT_INTERVAL, DEFAULT_MQTT_HEARTBEAT_INTERVAL
            )
        )
        default_reconcile = (
            user_input.get(CONF_ENABLE_LOCAL_RECONCILE, DEFAULT_ENABLE_LOCAL_RECONCILE)
            if user_input is not None
            else options.get(
                CONF_ENABLE_LOCAL_RECONCILE, DEFAULT_ENABLE_LOCAL_RECONCILE
            )
        )
        default_sync = (
            bool(user_input.get(CONF_SYNC_CLOUD_DEVICES, False))
            if user_input is not None
            else False
        )
        schema_dict: dict[Any, Any] = {
            probatio.Optional(
                CONF_LOCAL_POLL_INTERVAL,
                default=default_local_poll,
            ): probatio.All(probatio.Coerce(int), probatio.Range(min=2, max=60)),
            probatio.Optional(
                CONF_MQTT_HEARTBEAT_INTERVAL,
                default=default_mqtt_hb,
            ): probatio.All(probatio.Coerce(int), probatio.Range(min=15, max=300)),
            probatio.Optional(
                CONF_ENABLE_LOCAL_RECONCILE,
                default=default_reconcile,
            ): bool,
            probatio.Optional(CONF_SYNC_CLOUD_DEVICES, default=default_sync): bool,
        }
        for client_id, info in devices.items():
            stored_name = info.get(CONF_DEVICE_NAME, client_id)
            name_key = _device_name_field_key(client_id, stored_name)
            host_key = _device_host_field_key(client_id, stored_name)
            default_name = (
                str(user_input.get(name_key) or "")
                if user_input is not None and name_key in user_input
                else stored_name
            )
            default_ip = (
                str(user_input.get(host_key) or "")
                if user_input is not None
                else info.get(CONF_HOST, "")
            )
            schema_dict[probatio.Optional(name_key, default=default_name)] = str
            schema_dict[probatio.Optional(host_key, default=default_ip)] = str

        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(schema_dict),
            errors=errors,
        )
