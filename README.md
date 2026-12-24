# Modern Forms Push (Home Assistant Custom Integration)

A HACS-compatible Home Assistant custom integration (`modern_forms_push`)
targeting **Home Assistant `2026.12.0+`** (tested on `2026.12.3`) that combines:

- **[`aiomodernforms`](https://github.com/wonderslug/aiomodernforms)** (`>=0.3.1,<0.4`) for local LAN control and polling.
- **`aiomodernforms-cloud`** for real-time AWS IoT Core MQTT-over-WSS push updates.

## Architecture Highlights

- **Hybrid Push Strategy:**
  1. When AWS IoT pushes a `/shadow/update/documents` event, changed fan/light fields are immediately patched into `coordinator.data` for near-instant UI & automation reactivity.
  2. A coalesced **250 ms debounced local refresh** then reconciles authoritative local state (preserving Gen3/Gen4-specific fields like breeze mode, multi-fixture lights, and CCT).
  3. Recent local HA commands apply a short echo cooldown (~1.0s) so intermediate ramping echoes don't flicker UI sliders.
- **Pure-Local Fail-Safe:**
  - For fans with a configured local LAN IP, all commands go directly over local LAN HTTP and entity availability depends strictly on local LAN reachability.
  - Fans without a local IP fall back to cloud shadow control/polling until a local IP is provided or discovered via Zeroconf.
  - While MQTT push is connected, local polling relaxes to a **60s heartbeat** (configurable).
  - If MQTT disconnects or fails auth, local polling immediately reverts to **5s fast local polling** (configurable).
- **One Shared Hub Connection & No Stored Password:**
  - Sign in once to add **one** Modern Forms Push Hub entry — all fans on your account are discovered automatically and matched to local LAN IPs via Zeroconf (or entered manually in setup/Options).
  - Your password is used once during setup/reauth/reconfigure to acquire a Cognito `refresh_token` and is discarded immediately.
  - A diagnostic `Cloud push connected` binary sensor reports real-time MQTT status.

## Setup in Home Assistant

### Install via HACS (Recommended)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=edalquist&repository=ha-modern-forms-push&category=integration)

Or add manually:

1. In Home Assistant, open **HACS → ⋮ → Custom repositories**.
2. Add `https://github.com/edalquist/ha-modern-forms-push` with category **Integration**.
3. Find **Modern Forms Push** in HACS, click **Download**, and restart Home Assistant.
4. Go to **Settings → Devices & Services → Add Integration → Modern Forms Push**:
   - Sign in once with your Modern Forms **email** and **password** — all fans on your account are discovered automatically.
   - Review or confirm each fan's local IP address (Zeroconf auto-fills them when mDNS is available on the HA host network).

   [![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=modern_forms_push)

### Manual Install

Copy `custom_components/modern_forms_push` into your Home Assistant `<config>/custom_components/` directory, restart Home Assistant, and follow step 4 above.

## Running Tests

```bash
uv sync --python 3.13
uv run --python 3.13 pytest -v
```
