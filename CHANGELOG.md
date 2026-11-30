# Changelog

## [1.6.4] — 2026-11-30 — release

### Added

- **Auto-purge of dead codes** — codes that fail redemption as expired/invalid (retcode -2001/-2003) and were never redeemed are now automatically deleted, and scans no longer re-add them. Stops the same dead code being re-tested on every refresh.

## [1.6.3] — 2026-11-30 — release