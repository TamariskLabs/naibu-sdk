# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]
## [0.1.1] - <12/10/26>

### Added

- Optional PySide6 desktop example with browser sign-in, a responsive user-details
  display, and SDK-session cleanup on close. Install with `.[desktop]`.
- The browser sign-in redirect page is now a white, Naibu-branded HTML page
  with success, cancelled and error states. The logo is bundled and the page
  loads no external resources.
- `BrowserLoginAuth` for desktop/CLI browser sign-in with reCAPTCHA, PKCE and a
  bounded loopback callback. Supports sync/async login, automatic rotating-token
  refresh and SDK-session logout. Credentials remain in memory.

### Changed

- Correct the default API origin to `https://api.naibu.io`.
- Removed the "Naibu SDK sign-in" footer from the browser redirect page.

## [0.1.0] - 2026-11-09

### Added

- Initial release of the Naibu Python SDK.
- Synchronous `NaibuClient` and asynchronous `AsyncNaibuClient`.
- Authentication providers: `ApiKeyAuth` and `OAuth2ClientCredentials`
  (with automatic token caching/refresh).
- Automatic retries with exponential backoff + jitter for transient failures.
- Typed exception hierarchy mapped from HTTP status codes.
- Auto-paginating list helpers (`SyncPage` / `AsyncPage`).
- Example resources: customers, products, orders, invoices.
- Full typing support (`py.typed`).

[Unreleased]: https://github.com/TamariskLabs/naibu-sdk/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/TamariskLabs/naibu-sdk/releases/tag/v0.1.0
