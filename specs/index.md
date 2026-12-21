# Design/planning docs

- `plans/2026-12-21-command-refusals.md` — record `MQTT <verb> refused: <reason>` lines from `{site}/Log` on the
  transport (`last_refusal`, `raise_if_refused`, `CommandRefused` with `.local` for the cabinet key on Local), so
  clients fail at once instead of timing out. Consumer: pyobs-brot.
- `plans/2026-12-18-pointing-model.md` — `POINTING.MODEL.*` telemetry, log-topic listener API and
  `set_pointing_model`/`reset_pointing_model` for the PLC's runtime `pm_*` set, closing pyBROT#51 and #52.
- `plans/2026-10-08-influx-timestamp-parsing.md` — parse the optional trailing Influx timestamp on
  telemetry lines so retained values from BROTLib#38 don't read as `False`/raise, closing pyBROT#40.
- `plans/2026-09-22-weather-sources.md` — pluggable `WeatherSource` (pyobs-weather + local
  JSON/YAML) and a `WeatherPublisher` that publishes temperature/humidity/pressure onto
  `{site}/Telescope/SET`, closing pyBROT#32.
- `plans/2026-09-14-mqtt-reconnect.md` — fix `MQTTTransport` to auto-reconnect on disconnect and
  stop lying about connection state, closing pyobs-brot#68.
- `pyobs-core/specs/plans/2026-09-14-brot-settle-loop-staleness-and-resend.md` (`pyobs/pyobs-core`,
  not this repo) — adds `Transport.telemetry_age()` here, used by a `pyobs-brot`-side settle-loop
  helper to detect stalled telemetry and resend idempotent setpoints; addresses pyobs-brot#61.
