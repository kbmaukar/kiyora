# Paid backend setup

Kiyora's Paid scope can address a ComfyUI-compatible backend supplied by the
operator. The core ships no enabled paid host, credentials, private model files,
or provider-specific account data.

## Configure a backend

1. Copy `backends.example.json` to the configured backend file.
2. Keep the Local entry and add a remote ComfyUI URL.
3. Store any bearer token in the environment variable named by `token_env`;
   do not put credentials in tracked JSON.
4. Use the standard workflow set from `workflows/`. Model filenames in custom
   workflows must be compatible with the target ComfyUI installation.
5. Restart Kiyora and use **Settings → Paid → Test** before queuing work.

Paid routing is a location choice, not a content-policy exception. The backend
and selected workflow must remain allowed by the server-side rating policy.
Rated user extensions are never selected by setup and require an explicit
advanced opt-in plus a caller-supplied overlay entry.

## Cost controls

The local ledger estimates cost from the backend's `estimate_usd`, `hourly_usd`
and `max_usd` values. It is not a provider invoice. Start with `paid_confirm`
enabled and verify the backend's own billing and shutdown controls.

## Acceptable use

Use models according to their licences and the backend provider's acceptable-use
policy. Configure only lawful content and respect third-party rights.
