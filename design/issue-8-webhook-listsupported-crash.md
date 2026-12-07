# Issue #8 — Shelly firmware upgrade crashes app on startup (`Webhook.ListSupported` returns -113)

**Issue:** [Shelly firmware upgrade crashes app on startup: Webhook.ListSupported returns -113 (Response bigger than 2000)](https://github.com/Spello-Consulting/sc-smart-device/issues/8)

## Problem

A Shelly firmware upgrade on Gen3 energy-meter devices (e.g. `ShellyEMG3`) made
`Webhook.ListSupported` return more than the device's 2000-byte RPC limit. The
device then replies with `-113 "Response bigger than 2000!!"`, which
`_set_supported_webhooks()` re-raises as a fatal `RuntimeError`. That propagates
out of `initialize_settings()` and kills the host app — even in PowerController,
which doesn't use webhooks at all — producing a crash/restart loop.

## Root cause (confirmed in code)

1. [`initialize_settings()`](../src/sc_smart_device/providers/shelly_provider.py) (lines 79–87)
   calls `_set_supported_webhooks()` **unconditionally**. Only `_install_webhooks()`
   has an internal `webhook_enabled` guard, so the enumeration runs even when
   webhooks are disabled.
2. `_set_supported_webhooks()` (lines 889–915) treats **any** failure of
   `Webhook.ListSupported` — the `-113` included — as fatal, re-raising as
   `RuntimeError` in both the `TimeoutError` and `RuntimeError` branches.
3. `_rpc_request()` (lines 1060–1115) surfaces a Shelly device error as a
   `RuntimeError` whose message ends `(code -113)`.

## Fixes (mapped to the issue's requests)

### (a) Don't touch webhook methods when webhooks are disabled

In `initialize_settings()`, gate **both** calls behind `self.webhook_enabled`:

```python
if self.webhook_enabled:
    self._set_supported_webhooks()
    self._install_webhooks()
```

Also harden the per-device path in `_get_device_status()` (line 811) so the
"install pending" re-enumeration only fires when `self.webhook_enabled`. (With
the gate above, `WebhookInstallPending` can no longer be set when webhooks are
off, but gating the call site too makes the invariant explicit and safe.)

### (b) Don't call `Webhook.ListSupported` for meter-only devices

Add a small helper and skip the enumeration for devices that have **no input or
output components** (meter-only devices such as `ShellyEMG3`). Meters don't need
installed webhooks the way inputs/outputs do, and these are exactly the devices
that overflow the 2000-byte limit.

```python
def _device_has_controllable_components(self, device: dict) -> bool:
    """Return True if the device has any input or output components."""
    return any(
        c["DeviceIndex"] == device["Index"]
        for c in self._inputs + self._outputs
    )
```

In `_set_supported_webhooks()`, `continue` (logging at debug) when a device has
no controllable components.

### (c) Handle oversized / failed `Webhook.ListSupported` gracefully

In `_set_supported_webhooks()`, change the `TimeoutError` and `RuntimeError`
branches to **log and continue** instead of re-raising — matching the existing
non-fatal `if not result:` branch. One device that can't enumerate its supported
webhooks must never crash the app.

Detect the oversized-response case specifically for a clearer log message, using
a named module constant:

```python
RPC_RESPONSE_TOO_LARGE_CODE = -113  # Shelly "Response bigger than 2000!!"
```

When `f"code {RPC_RESPONSE_TOO_LARGE_CODE}"` appears in the error text, log a
`warning` explaining the device's response exceeded its RPC limit and that
webhook enumeration is skipped for it; otherwise log the generic failure at
`error`. Either way the device keeps an empty `SupportedWebhooks` list and the
loop continues to the next device.

> Note: I'll detect `-113` via the `RuntimeError` message (which already carries
> `(code -113)`) rather than re-plumbing `_rpc_request`'s `tuple[bool, dict]`
> return across all its call sites — that keeps the blast radius to the webhook
> code. Flag if you'd prefer `_rpc_request` to surface the numeric code instead.

## Behavioural result

- PowerController (webhooks disabled) never calls any `Webhook.*` method → no
  crash.
- A webhook-enabled app with a meter-only Gen3 device skips `ListSupported` for
  that device and continues; its inputs/outputs (if any) still get webhooks.
- Any `ListSupported` failure (oversized, timeout, offline) is logged, not fatal.

## Tests (new — `tests/test_webhook_listsupported.py`)

Using a `ShellyProvider` with monkeypatched `_rpc_request`:

1. **Disabled webhooks** — `initialize_settings` with `ShellyWebhooks.Enabled`
   off never calls `Webhook.ListSupported` and never raises.
2. **`-113` is non-fatal** — `_rpc_request` raising `RuntimeError(... code -113)`
   for a webhook-enabled device is logged and swallowed; `initialize_settings`
   completes, `SupportedWebhooks` stays `[]`.
3. **Generic failure is non-fatal** — a `TimeoutError` / other `RuntimeError`
   from `ListSupported` is logged and the loop continues to the next device.
4. **Meter-only device skipped** — a device with only meter components doesn't
   trigger a `Webhook.ListSupported` call at all; a device with an input does.
5. **Success path unchanged** — a normal `types` payload still populates
   `SupportedWebhooks`.

Existing `tests/test_webhooks.py` continues to pass unchanged.

## Docs

- `docs/shelly_webhooks.md`: add a short "Oversized / unsupported devices" note —
  meter-only devices skip `Webhook.ListSupported`, and a device that can't
  enumerate (e.g. `-113` on newer firmware) is logged and skipped rather than
  crashing the app.
- `README.md` / mkdocs: no structural change expected; will confirm during impl.

## (d) Prefer `Webhook.ListAllSupported`, fall back to `Webhook.ListSupported`

Added after the initial fixes, in the same PR.

**Why the responses grew:** `Webhook.ListSupported` returns every supported
event type in a single `types` object. Newer Gen3 firmware (2.x) advertises many
more event types (energy-meter `em1.*`, BTHome sensor and button events, …),
pushing the one-shot response past the device's 2000-byte RPC cap (`-113`).
Shelly deprecated `Webhook.ListSupported` as of firmware `2.0.0` in favour of
`Webhook.ListAllSupported`, which paginates via an `offset` parameter and returns
`offset`/`total` — precisely to avoid oversized responses.

**Implementation** — `_fetch_supported_webhooks()` orchestrates:

1. `_list_all_supported_webhooks()` — pages through `Webhook.ListAllSupported`
   (`offset` → `offset + len(types)` until `offset >= total`), capped at
   `MAX_WEBHOOK_LISTALL_PAGES` for safety. Its `types` is an **array** of
   single-key objects (vs. the deprecated method's `types` **dict**), normalized
   through a shared `_webhook_type_entry()` helper.
2. On a method-not-found reply (`_is_method_not_supported()`: Shelly's
   `404 "No handler"`, via new constant `RPC_METHOD_NOT_FOUND_CODE`), it returns
   `None` to signal fallback to the deprecated `_list_supported_webhooks()`.
3. **Fallback is only for unsupported firmware.** Timeouts, `-113`, and other
   RPC errors are logged (`_log_webhook_enum_failure()`, keeping the `-113`
   warning) and skip the device — no fallback — so a transient error doesn't
   silently retry with the deprecated method.

The meter-only skip (b) still applies: those devices are skipped before either
method is called.

## Out of scope

- Re-plumbing `_rpc_request` to return structured error codes (the `-113` and
  `404` cases are still detected via the error message text).
- Changing how/whether meter webhooks are installed beyond skipping the
  supported-webhook enumeration for meter-only devices.

## Git / workflow

- Feature branch: `issue-8-webhook-listsupported-crash`.
- Commit, push, open PR against `main`; do **not** merge.
