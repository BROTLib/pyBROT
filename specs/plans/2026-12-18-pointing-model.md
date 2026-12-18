# Plan: send and read back the pointing model

Status: implemented and released in 1.8.0 (2026-12-18). Not yet tested on a PLC (MONET/N).

Issues: [BROTLib/pyBROT#51](https://github.com/BROTLib/pyBROT/issues/51) (send a `pm_*` set),
[BROTLib/pyBROT#52](https://github.com/BROTLib/pyBROT/issues/52) (telemetry `POINTING.MODEL.*`). Consumers:
[BROTLib/BROTgui#18](https://github.com/BROTLib/BROTgui/issues/18) ("Send to PLC" button) and pyobs-brot (FITS header).
Their changes are not part of this plan, only the API they need.

Legend: **[read]** seen in the code (`origin/develop` of BROTLib 0.39.0 at `3f18da0`, MONETcommon 0.37.0 at `6b164cc`,
pyBROT 1.7.1, BROTgui `develop`, all as of 2026-12-18), **[inferred]** follows from the code, **[unverified]** not
checked, test on a PLC before relying on it.

## Problem

pyBROT has no `pm_` support, no access to the log topic and no telemetry fields for the active model:

- `MQTTTransport._process_log` is an empty stub, called for every topic that contains `Log` (substring). BROTgui's
  `MyTransport` overrides it with `str(msg.payload)[2:-2].split(' message="')` and emits a Qt signal; that breaks on
  escaped quotes and on a truncated line. pyobs-brot has no log access. [read]
- `Telemetry.POINTING` has only `OFFSETS` and `SLEWTIME`. [read]
- The PLC answers a set only on the log topic, so publishing alone says nothing about whether it was applied. [read]

## PLC interface (what pyBROT has to match)

From `FB_Comm_MQTT_Influx.TcPOU`, `FB_InfluxMessage`, `F_MqttVerbIsMotion`, `ST_PointingTermSet`,
`FB_PointingModelForward` (BROTLib) and `FB_MonetTelescopeControl` (MONETcommon). This replaces the older draft in
`BROTLib/specs/plans/2026-12-16-altaz-pointing-coefficients-runtime.md` (lowercase names, all in one message, 2 deg).

Commands, topic `{site}/Telescope/SET`, measurement `command`:

- `pm_<TERM>=<value>`, `pm_id=<text>`, `pm_apply=1`, `pm_reset=1`. Term names case sensitive, as the model defines them.
  ALTAZ9 (`FB_PointingModelForward`): `AOFF BNP AN_A AE_A NPAE EOFF AN_E AE_E TF`, the same names BROTgui's
  `altazpointing.py` uses. [read]
- The set is collected over any number of messages; a repeated term: last value wins. [read]
- Several fields per message are comma separated, no spaces (`FB_InfluxMessage`). The data pass runs before the verb
  pass, so `pm_apply` may share the last message with data fields. **At most 8 fields per message** (`MAX_FIELDS`), the
  rest is ignored with a warning. [read] So ALTAZ9 (9 terms + id + apply) needs at least 2 messages.
- Receive buffer `STRING(255)` (`GetPayload` with null termination). A payload of length >= 255 sets `bPayloadCut`:
  every `pm_*` field of that message is refused and the set cleared. So the hard maximum is **254 characters**. [read]
- Value: `_ParseLREAL` with window -10..10 (garbage check), then the model checks finite and its per-term limit:
  `AOFF`/`EOFF` 10 deg, the other seven 2 deg (`fTermLimit` default, a site may pass another). [read] Exponent notation
  (`1e-05`) is accepted by `F_IsNumericValue`. [inferred from its comments]
- The model refuses a set with an unknown term, a missing term (**all terms are required**), a duplicate, a value out of
  range, another model type. [read]
- `pm_id`: `STRING(31)`, longer text is cut silently. `FB_InfluxMessage` does not handle quoted values with commas or
  spaces, so quotes would be stored literally. [read] No `pm_id` in a set means id `''`, which elsewhere means "the
  built-in values". [read]
- Set dropped after: a rejected value, a cut message, a message with space-separated fields, more than 32 terms,
  60 s without a new field or `pm_apply` (`tPointingSetTimeout`), and after every `pm_apply` (applied or not). [read]
- `pm_apply`/`pm_reset` refused with the cabinet switch on Local, and by MONETcommon while a goto, slew, track, gohome,
  park, power-on or stop runs (`telescope busy`). [read] After an accepted change MONETcommon clears the alt/az offsets.
  [read]
- A PLC without `PointingSetup` answers every `pm_*` with `MQTT pm_<x> refused: not understood or no such device`.
  [read] A BROTLib before the refusal logging (BROTLib#74) is silent. [inferred]

Log topic `{site}/Log` (MONETN/MONETS/50cm `MAIN`), QoS 0, not retained, queued on the PLC and sent 5 lines per cycle.
[read] Line format, from `PublishLog`:

```
log,host=<host>,level=<LEVEL> message="<escaped text>"
```

Tags escaped with `F_EscapeInfluxTag`, message with `F_EscapeInfluxString` and truncated to fit 255. [read] Relevant
lines (WARNING unless noted), all via `_Refuse` as `<reason>: <detail>`:

- `MQTT pm_apply refused: cabinet switch on Local` (same for `pm_reset`)
- `MQTT pm_apply refused: <reason>: <term>` with `unknown term`, `term missing`, `term twice`, `value out of range`,
  `set of another model`, `telescope busy` (same for `pm_reset`)
- `MQTT pm_apply refused: no terms collected`, also the answer to a **second delivery of a QoS 1 `pm_apply`**
- `MQTT pm_<x> refused: unrecognized value (want 1)`
- `MQTT pm_<TERM> rejected: not a number or out of range: pm_<TERM>=<value>`
- `MQTT pointing field refused: the message fills the buffer and may be cut` / `not a term name` / `more than 32 terms`
- `MQTT pointing set dropped: no pm_apply in time`
- `MQTT command: fields must be separated by commas, ignored: ...`, `MQTT more than 8 fields in one message, ...`
- `MQTT pm_<x> refused: not understood or no such device`
- Success (MONETcommon only, level INFO): `pointing model changed, id "<old>" -> "<new>", source mqtt` (`source default`
  after `pm_reset`), then one INFO line per changed term. [read]

**Identical refusals are sent at most once per 5 s** (`tRefusalRepeat`), the next one gets `(N repeats not shown)`.
[read] So a retry within 5 s after the same refusal produces no log line at all: "no refusal seen" must not count as
success.

Telemetry (MONETcommon `_PublishPointing`, measurement `telescope`, location `dome`, so topic `{site}/Telemetry/telescope`):
one field per line, `POINTING.MODEL.TYPE`, `.ID`, `.SOURCE` (quoted strings), `POINTING.MODEL.<TERM>` (float, degrees,
name case as in the model). Sent every 30 s and right after a change, QoS 0, not queued: a line the client refuses is
lost until the next 30 s round. [read] Float formatting (digits) of `PublishLREAL` not checked. [unverified]
BROTLib's equatorial terms use mixed case (`C_mAl_tau`, `ST_EqPointingCoefficients`) but have no runtime set yet.
[read]

## Approach

Three steps, each its own commit.

### 1. Telemetry (`telemetry.py`, `mqtttransport.py`), #52

```python
@dataclass
class PointingModel:
    TYPE: str | None = None
    ID: str | None = None
    SOURCE: str | None = None
    TERMS: dict[str, float] = field(default_factory=dict)
```

`Pointing.MODEL: PointingModel`. `None`/empty means "not published", not zero.

- `_process_message`: special case before the generic walk. If `key.upper()` starts with `POINTING.MODEL.` and the rest
  is not `TYPE`/`ID`/`SOURCE`: `TERMS[<rest in original case>] = float(value)`. The original case is kept so the dict
  keys are exactly the `pm_` names. Without the special case the walk would `setattr` a string over `TERMS` for a term
  called `TERMS`, and ignore all others. [read]
- `TYPE`/`ID`/`SOURCE`: the generic walk works: `get_type_hints` gives `str | None`, which falls to the string branch.
  [read] Add a test anyway, it depends on the `else`.
- A change of `TYPE` clears `TERMS`, so a model switch leaves no stale terms. [inferred, no PLC does this yet]
- Term names `TYPE`, `ID`, `SOURCE` are ambiguous in telemetry (upper-cased lookup); none exists today. Refuse them on
  the send side.
- `BROTTelescope.pointing_model -> PointingModel | None`: `None` while `TYPE is None`.

### 2. Log access (`transport.py`, `mqtttransport.py`)

- `LogLine` dataclass: `topic`, `level`, `message`, `host: str | None`.
- `parse_log_line(payload: str) -> tuple[str, str, str | None] | None` in `mqtttransport.py`: split measurement+tags
  from the field at the first unescaped space, tags at unescaped commas, read `level`/`host`; message via
  `_split_field`, strip the quotes, unescape `\"` and `\\`. Malformed: `None`, logged at debug.
- `Transport.add_log_listener(cb)` / `remove_log_listener(cb)`, `_emit_log(line)` (exceptions of a listener are logged,
  not raised). `Transport.watch_log(topic)`: async context manager yielding an `asyncio.Queue[LogLine]` filtered on the
  exact topic. In the base class, so a fake transport in the tests can feed lines.
- `_process_message` parses `Log` topics and calls `_emit_log`, then still `await self._process_log(msg)` (kept as a
  deprecated hook, so BROTgui's override keeps working until it moves to `add_log_listener`).
- The `"Log" in topic` substring check stays for the hook; the watcher for a set filters on `f"{site}/Log"`. The
  transport subscribes to `#` and does not filter by site at all, also for telemetry. [read] Out of scope, noted.

### 3. Send and reset (`components/telescope.py`), #51

```python
async def set_pointing_model(self, terms: dict[str, float], model_id: str, timeout: float = 5.0) -> None
async def reset_pointing_model(self, timeout: float = 5.0) -> None
```

Exceptions (new `pybrotlib/exceptions.py`, exported):

- `PointingModelError(Exception)`: base.
- `PointingModelRefused(PointingModelError)`: a refusal line came back; `.message` holds it.
- `PointingModelUnconfirmed(PointingModelError)`: neither refusal nor success within `timeout`. The set may or may not
  be active; the caller checks `pointing_model`.
- Invalid input: `ValueError`, raised before anything is sent.

Validation (all before the first publish, since a rejected value drops the set):

- term names `^[A-Za-z][A-Za-z0-9_]{0,14}$` (`STRING(15)`), not `TYPE`/`ID`/`SOURCE`/`TERMS`, case kept;
- values finite, `abs(v) <= 10` (the PLC's number window); per-term limits are left to the PLC;
- if telemetry has `TERMS`: the names must equal that set (the PLC requires all terms and refuses unknown ones);
- `model_id` `^[A-Za-z0-9_.:+-]{1,31}$` (no space, comma, quote, `=`, backslash; ASCII; at most 31).

Sending:

- Fields `pm_<TERM>=<repr(value)>` in the given order, then `pm_id=<id>`, then `pm_apply=1`.
- Pack greedily into `command a=1,b=2,...`: at most 8 fields and at most `_MAX_PM_PAYLOAD` characters, counting the whole
  payload (`command ` included, ASCII so characters = bytes). Hard PLC limit 254; constant 240 as margin (see open
  questions). ALTAZ9 gives 2 messages either way.
- `multi_field_commands=False`: one field per message (11 messages for ALTAZ9). Every PLC with `pm_` support parses
  multi-field messages (BROTLib#39 predates #205 [inferred from the version order]), but one field per message is
  correct on any parser, so no reason to raise.
- Publish sequentially with the default QoS 1; `publish()` waits for the PUBACK, so the order on the topic is the order
  sent. [read]

Result:

- Open `watch_log(f"{site}/Log")` **before** the first publish (data-field refusals arrive while still sending).
- The first relevant line decides: a WARNING starting with `MQTT pm_`, `MQTT pointing `, `MQTT command: fields`,
  `MQTT more than 8 fields` raises `PointingModelRefused`; the INFO line `pointing model changed, id "<old>" -> "<model_id>", source mqtt`
  returns. Lines after the decision are ignored (covers the QoS 1 duplicate `no terms collected`).
- `pm_reset`: success is the same INFO line with `source default`.
- Fallback for PLCs without the INFO line: telemetry `POINTING.MODEL.SOURCE == "mqtt"` and `ID == model_id` (for a
  reset: `SOURCE == "default"`) counts as success, if it arrives within `timeout` and no refusal came first.
  Best effort only (QoS 0, not queued). No term-by-term read-back for the decision.
- Nothing within `timeout` after `pm_apply`: `PointingModelUnconfirmed`. Default 5 s: the PLC applies `pm_apply` in the
  cycle it reads it and drains 5 log lines per cycle [read]; broker round trip on the site LAN well under 1 s
  [unverified]. A parameter, since a PLC that just reconnected may have a log backlog.
- Not counted as success: absence of a refusal (5 s dedup, PLCs without the INFO line).
- `asyncio.Lock` per `BROTTelescope`, so two calls in one process cannot interleave fields. Another process (BROTgui and
  pyobs on the same site) cannot be locked: its set would merge with ours on the PLC. Documented, not solved.
- Lost connection mid-set: `publish()` raises `TimeoutError`/`MqttError` after 10 s [read]; let it propagate, no retry.
  The partial set stays on the PLC until 60 s pass (then a `pointing set dropped` WARNING). Since every call sends all
  terms and `pm_id`, leftovers are overwritten by the next call; only a leftover term name the next set does not
  contain survives (and gets the next set refused with `unknown term`). [inferred]
- The 60 s drop window does not matter for one call (2 messages, each bounded by the 10 s publish timeout).

Compatibility: PLCs without `pm_*` or without `POINTING.MODEL` telemetry keep working; the new fields stay `None`, and
`set_pointing_model` ends in `PointingModelRefused` (`no such device`) or `PointingModelUnconfirmed` (silent old PLC).
Release as 1.8.0 (new API). Floor bumps in BROTgui and pyobs-brot, BROTgui switching to `add_log_listener`, and the FITS
header in pyobs-brot are follow-ups, not part of this change.

## Checklist

- [x] `PointingModel` + `Pointing.MODEL`; `TERMS` special case and `TYPE` change in `_process_message`;
      `BROTTelescope.pointing_model`.
- [x] Tests (`tests/test_pointing_model_telemetry.py`): `TYPE`/`ID`/`SOURCE` with quotes and empty `""`; terms in original case,
      also mixed case (`C_mAl_tau`); `data` has the raw keys; no model fields: everything `None`/empty; int suffix and
      trailing timestamp on a term; `TYPE` change clears `TERMS`.
- [x] `LogLine`, `parse_log_line`, listeners, `watch_log`; `_process_log` hook still called.
- [x] Tests (`tests/test_mqtttransport_log.py`): WARNING and INFO lines; escaped quote and backslash in the message;
      escaped space/comma in host; truncated line without closing quote; missing `level`; non-UTF-8 payload; listener
      exception does not stop others; `watch_log` filters on the topic and unregisters on exit.
- [x] `exceptions.py`; `set_pointing_model`, `reset_pointing_model`; export from `pybrotlib`.
- [x] Tests (`tests/test_telescope_pointing.py`, fake transport as in `test_telescope_commands.py`, feeding log lines from
      `publish()`): chunking at 254/255/256 characters (against the hard limit) and at the margin constant; 8-field cap;
      `pm_apply` last; field order; `multi_field_commands=False` one per message; validation (NaN, inf, > 10, bad name,
      `ID` as term, id with space/comma/quote/32 chars, names differ from telemetry `TERMS`) sends nothing; refusal
      raises with the line; success returns; duplicate `no terms collected` after success ignored; timeout raises
      `PointingModelUnconfirmed`; lines of another site ignored; publish error propagates; lock serialises two calls.
- [x] README: "Pointing model" section (send, reset, read, exceptions, the cross-process caveat, offsets cleared).
- [x] `ruff`, `black`, `pyrefly`, `pytest`.
- [ ] Test on a PLC (MONET/N): one set, a set with the cabinet on Local, a reset, and check the telemetry float digits.
- [x] File the BROTLib issue for `pm_clear` (decision 7): [BROTLib/BROTLib#209](https://github.com/BROTLib/BROTLib/issues/209).
- [x] Bump to 1.8.0, `specs/index.md` status; close #51 and #52 with the release.

Suggested split: PR 1 telemetry (#52, usable by pyobs-brot on its own); PR 2 log API, then send/reset (#51).

## Decisions (2026-12-18)

1. Timeout: 5 s default, as a parameter. Measure on MONET/N and adjust.
2. Payload margin: 240 characters (hard PLC limit 254), as a constant.
3. `model_id` required. An empty id reads as "built-in values" on the PLC.
4. Success: the MONETcommon INFO line, with the telemetry fallback above. No term-by-term read-back.
5. Log watcher in `Transport` (`add_log_listener`, `watch_log`), no separate `LogMonitor`.
6. No `motion_state` check in pyBROT. The PLC refuses with `telescope busy`; the README mentions it.
7. File a BROTLib issue for `pm_clear` (or clearing the set on a new `pm_id`), low priority. It removes the leftover
   term problem after an aborted set. Not a blocker for this plan.

## Non-goals

- BROTgui button, table and confirmation dialog (BROTgui#18); unit conversion of the fit (BROTgui side).
- pyobs-brot FITS header.
- Site filtering of telemetry in the transport.
- Equatorial model terms (no runtime set on the PLC yet).
