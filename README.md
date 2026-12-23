# ha-modern-forms-push

Home Assistant custom integration (`modern_forms_push`) combining local LAN
control via `aiomodernforms` with real-time AWS IoT Core MQTT-over-WSS push via
`aiomodernforms-cloud`. Fails safe to pure local polling if MQTT is unavailable.
