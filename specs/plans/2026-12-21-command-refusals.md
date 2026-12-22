# Plan: record command refusals from the PLC log topic

Status: implemented and released in 1.12.0 (2026-12-21). Tested on MONET/N with the key on Local (2026-12-21).

Repos: pybrotlib, pyobs-brot (consumer, `pyobs-brot/specs/plans/2026-12-21-command-refusals.md`)

Issues: none for pyBROT. Related: [BROTLib/MONETcommon#346](https://github.com/BROTLib/MONETcommon/issues/346)
(publish `TELESCOPE.STATUS.LOCAL_MODE`).

Legend: **[read]** seen in the code (BROTLib, MONETcommon, MONETN in `~/code/brotlib` as of 2026-12-21),
**[inferred]** follows from the code, **[unverified]** not checked, test on a PLC before relying on it.

## Problem

With the cabinet key on Local, the PLC refuses every MQTT verb that moves or resets something
(`F_MqttVerbIsMotion`: `power`, `park`, `gohome`, `track`, `slew`, `focus`, `cover_*`, `dome_*` except `dome_stop`,
`filter`, `nasmyth`, the offsets, `reset`, `pm_apply`, `pm_reset`). Only `stop`/`dome_stop` and the data fields
pass. [read] Local means local: people may be working at the telescope, so this stays as it is, including
`dome_close`.

The PLC answers a refused command only on `{site}/Log`. pyBROT's commands are fire-and-forget and only
`set_pointing_model` reads the log topic, so a client sees nothing but telemetry that does not change. pyobs-brot then
waits for its timeouts (120 s init, 180 s park, 300 s roof and moves). [read]

## PLC interface

From `FB_Comm_MQTT_Influx._Refuse` (BROTLib): [read]

- Level `WARNING`, message `MQTT <verb> refused: <reason>` or `MQTT <verb> rejected: <reason>`, a detail may follow
  after `: `. Local: `MQTT <verb> refused: cabinet switch on Local`.
- The same text goes to the log topic at most once per `tRefusalRepeat` (`T#5S`). The next one after that carries
  ` (<n> repeats not shown)`. A repeated command within 5 s is refused without a new log line.
- A few refusals have no verb in this form (`MQTT command: fields must be separated by commas, ignored`,
  `MQTT more than 8 fields in one message ...`, `MQTT pointing field refused: ...`). Those don't match and are
  ignored here; `set_pointing_model` still handles the pointing ones.

## Design

Record refusals as state on the transport, don't wait for an answer per command:

- A per-command wait would miss a retry within 5 s (no new line), and would add latency to every command.
- Commands stay fire-and-forget, so no caller changes behaviour.

API (`transport/transport.py`, `exceptions.py`):

- `Transport._emit_log` first calls `_record_refusal`: a `WARNING`/`ERROR` line matching
  `^MQTT (\S+) (?:refused|rejected): (.+)$` is stored as `CommandRefusal(verb, reason, message, at)`, the latest
  per verb, `at` = `time.monotonic()`. A Local refusal is also logged as a warning.
- `Transport.last_refusal(verbs, since=None) -> CommandRefusal | None`: the most recent refusal of one of `verbs`.
  `since` is taken just before the command is sent; refusals older than `since - REFUSAL_REPEAT` (5 s) are ignored.
- `Transport.raise_if_refused(verbs, since=None)`: raises `CommandRefused(verb, reason, message)`.
- `CommandRefused.local` / `CommandRefusal.local`: reason starts with `LOCAL_REASON` (`cabinet switch on Local`).
- Exported: `pybrotlib.CommandRefused`, `pybrotlib.transport.CommandRefusal`.

## Known limits

- The 5 s window counts a refusal up to 5 s before the command. A command sent less than 5 s after the key went back
  to Remote can be reported as refused. Accepted. [inferred]
- Refusals are keyed by verb only, not by site. Fine with one PLC per broker; two sites on one broker would mix.
  [inferred]
- Only the log topic tells about Local, and only after a command. A telemetry flag is asked for in MONETcommon#346;
  `Telemetry.TELESCOPE.STATUS.LOCAL_MODE` already exists here. [read]

## Tests

`tests/test_transport_refusals.py`: Local and other reasons, repeat suffix, non-matching lines and INFO level ignored,
verb filter, `since` window, most recent of several verbs, `raise_if_refused`, listeners still called.

## Open

- [x] Commit, release (1.12.0).
- [x] Check on MONET/N with the key on Local that the log lines arrive as expected. 2026-12-21, one `power=1` with
  1.12.0 from the mn venv: the PLC (`CX-83FB9F`) answered `MQTT power refused: cabinet switch on Local` (WARNING) on
  `MONETN/Log`, `last_refusal("power", since)` returned it after 0.1 s with `local=True`, `READY_STATE` stayed 0.
  Repeats within 5 s were not tested.
