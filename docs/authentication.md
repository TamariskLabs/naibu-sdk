# Authentication

The SDK supports API-key, OAuth2 client-credentials, and browser-based user authentication.

API Keys for Server Side Applications <br>
 or <br>
User Credentials for Client Side Applications <br>

## API key / bearer token

**Getting your API Key** <br>
To obtain an API key for your application you can go to: <br>
[Naibu.io API Keys](naibu.io/settings/api_keys)

**Using your API Key** <br>
The API Key can be used either by setting the env var NAIBU_API_KY
or by setting it in application.<br>

__Setting your key in application__
```python
from naibu import NaibuClient

client = NaibuClient(api_key="sk_live_...")
```

__Using the NAIBU_API_KY env var__ <br>

Set the env var in your .env file or in terminal using:
```bash
export NAIBU_API_KEY=sk_live_...
```

The API Key will then be loaded when calling :
```python
client = NaibuClient()  # reads NAIBU_API_KEY
```

## OAuth2 client credentials

The SDK fetches an access token from your token endpoint and refreshes it
automatically before expiry.

```python
from naibu import NaibuClient

client = NaibuClient(
    client_id="...",
    client_secret="...",
    token_url="https://auth.naibu.com/oauth/token",
    scope="erp.read erp.write",
)
```

Environment variables:

| Variable              | Purpose              |
| --------------------- | -------------------- |
| `NAIBU_CLIENT_ID`     | OAuth2 client id     |
| `NAIBU_CLIENT_SECRET` | OAuth2 client secret |
| `NAIBU_TOKEN_URL`     | Token endpoint       |
| `NAIBU_SCOPE`         | Scope (optional)     |

## Browser sign-in for desktop and CLI applications

### Qt desktop example

To open a Qt window with a **Sign in** button:

```bash
python -m pip install -e ".[desktop]"
python examples/browser_login.py
```

Run these commands from the repository root. The optional `desktop` extra installs
PySide6 and qasync; neither is required for normal SDK use.

The [example](../examples/browser_login.py) opens your system browser through the
SDK, waits for the redirect without blocking the window, then fetches `/sdk/me`
and displays the returned user details as formatted JSON. Passwords and reCAPTCHA
stay in the browser. Closing the window cancels any pending sign-in and revokes
the SDK session; it does not sign you out of the browser. Errors appear in the
window, and a failed sign-in can be retried.

Set `NAIBU_BASE_URL` before launching to use a different deployed HTTPS server
origin. The default is `https://api.naibu.io`. The updated server and database
migration described below must be deployed for sign-in to work.

### Using the SDK directly

```python
from naibu import BrowserLoginAuth, NaibuClient

auth = BrowserLoginAuth(login_timeout=300).login()
with NaibuClient(auth=auth, base_url=auth.base_url) as client:
    result = client.request("GET", "/sdk/me")
auth.logout()
```

Async equivalent:

```python
from naibu import AsyncNaibuClient, BrowserLoginAuth

auth = BrowserLoginAuth()
await auth.async_login()
async with AsyncNaibuClient(auth=auth, base_url=auth.base_url) as client:
    result = await client.request("GET", "/sdk/me")
await auth.async_logout()
```

1. The SDK starts a temporary listener at `http://127.0.0.1:<random-port>/callback`.
2. It opens `https://api.naibu.io/sdk/authorize` with random state and an S256
   PKCE challenge. The user signs in and completes reCAPTCHA in the browser.
3. The server returns a one-time authorization code to the callback. The SDK
   validates state and exchanges the code plus its private verifier at `/sdk/token`.
4. API calls use `Authorization: Bearer <access-token>`. Access tokens last
   15 minutes; refresh tokens rotate before expiry. The SDK session has an absolute
   30-day lifetime. Tokens stay in memory and are never placed in callback URLs.

`GET /sdk/me` returns your user ID, email, first/last name, and organization ID.

Constructing `BrowserLoginAuth` does not open a browser. Login must be explicit.
It times out after five minutes by default and closes its listener on success,
timeout, or cancellation. For a custom server use an HTTPS origin in `base_url=`
and use that same origin on the client. A `browser_opener=` callable can replace
the system browser launcher.

The session is bound to the organization selected at authorization, or the user's
first membership. Sign in again to choose a different organization or after a
password change, removed membership, revoked session, or expired refresh token.
Use one provider with sync or async clients, not both concurrently. Do not retry
a failed refresh manually: the server rejects reused refresh tokens.

`logout()` / `async_logout()` revoke the SDK session and clear local tokens;
closing the API client only closes HTTP connections. Browser login remains intact.
If revocation fails, an SDK exception is raised and local tokens are still cleared.

This flow requires the updated server and its database migration to be deployed.
Existing API-key and OAuth2 client-credentials providers remain available; this
change does not implement client-credentials issuance or new resource routes.

## Resolution order

1. An explicit `auth=` provider.
2. `api_key=` / `NAIBU_API_KEY`.
3. OAuth2 client-credentials parameters / `NAIBU_*` env vars.
