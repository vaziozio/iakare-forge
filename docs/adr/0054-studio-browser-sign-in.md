# ADR-0054: Studio sign-in in the browser: the API as Backend-for-Frontend

- Status: accepted
- Date: 2026-12-15
- Implements: ADR-0032 phase A4 (sign-in; the members screen is still to do)
- Guidance read first: RFC 10017 *OAuth 2.0 for Browser-Based Applications* (BCP 212, August 2026),
  §6.1 and §7.1

## Context
In OIDC mode the API accepts bearer tokens, but the studio had no way to get one. A production installation
(ADR-0053) could serve applications and API clients, not people in a browser.

RFC 10017 ranks three patterns, from most to least secure:
1. A Backend-for-Frontend (BFF).
2. A token-mediating backend.
3. A client that runs entirely in the browser.

The browser-only client is "not recommended" for business applications or ones that handle personal data; this
studio is both. Here the studio and the API share one origin: nginx serves the studio and proxies `/api`. §7.1 says
such an application can keep cookie-based sessions with the backend and use OIDC only to sign the person in.

## Decision
**The API is the BFF.** It is a confidential client of the configured issuer.

- **Settings:** `IAKARE_OIDC_CLIENT_ID`, `IAKARE_OIDC_CLIENT_SECRET` and `IAKARE_PUBLIC_URL`. The redirect URI is
  `<public URL>/auth/callback`, an exact registered value.
- **`GET /auth/login?next=`** sends the browser to the issuer's `authorization_endpoint` with:
  - authorization code, PKCE S256, `state` and `nonce`, each from 32 random bytes;
  - the scopes `openid profile email`.

  The state, nonce, code verifier and return path go into a cookie `__Host-Http-iakare-login`: Secure, HttpOnly,
  SameSite=Lax (the provider returns with a cross-site top-level GET), 10 minutes. It is encrypted and authenticated
  with a key derived (HKDF) from the secret-store master key, never the master key itself.
- **`GET /auth/callback`:**
  1. Checks `state` against the cookie in constant time.
  2. Exchanges the code at the `token_endpoint` with the client secret and the code verifier (no redirects, 10 s
     timeout).
  3. Verifies the ID token: issuer, audience = this client, `azp` when there are several audiences, an allowed
     asymmetric algorithm, expiry, and nonce.

  Any failure returns the browser to `/#signin=failed`; the reason is logged, never the code or a token.
  `next` must be a path on this site: no scheme, no `//`, no backslash, no control character.
- **Session.**
  - The browser gets `__Host-Http-iakare-session`: Secure, HttpOnly, SameSite=Strict, Path=/, no Domain (§6.1.3.2).
    It holds 32 random bytes.
  - `browser_sessions` stores only their SHA-256. A session ends:
    - after `IAKARE_BROWSER_SESSION_HOURS` (default 8);
    - after `IAKARE_BROWSER_SESSION_IDLE_MINUTES` of disuse (default 60);
    - at sign-out.
  - A new sign-in revokes the previous session (fixation).
  - **No token from the identity provider is kept.** The API calls no other API on the person's behalf, so it needs
    none.
- **CSRF (§6.1.3.3).**
  - A request authenticated by the session cookie must carry `X-Iakare-Client: studio`. A cross-site page cannot add
    a custom header without a CORS preflight, which the API grants only to its configured origins.
  - SameSite=Strict is a second barrier.
  - A bearer token still takes precedence: the CLI and applications are unchanged.
- **Roles** are read from `memberships` on every request, as for tokens. Removing a grant ends access at the next
  request. `via` in the audit log is `session`.
- **`POST /auth/logout`** revokes the session, clears the cookie, and returns the issuer's `end_session_endpoint`
  (RP-initiated logout with `client_id` and `post_logout_redirect_uri`) when the issuer publishes one.
- **Audit and housekeeping.** Sign-in and sign-out are audited (`auth.sign_in`, `auth.sign_out`, actor the user, no
  detail) in each tenant where the person has a role. The worker deletes sessions that ended more than a day ago.
- **`GET /auth/me`** tells the studio who is signed in and with which roles, or that sign-in is needed. It never
  answers 401.
- **The studio.**
  - In OIDC mode it shows the studio only to a signed-in person with a role. Otherwise it shows *Sign in*, the
    reason for a failed sign-in, or "no role yet".
  - A thin bar shows the person, their roles and *Sign out*.
  - A 401 during work brings back the sign-in screen; drafts stay in the browser.
  - *Ask as* defaults to oneself (the user id) and is remembered per person, so it is never recorded as
    impersonation by accident (ADR-0052).
  - Local mode is unchanged.
- **Preflight (ADR-0053):**
  - a client id without a secret, or a public URL that is not an https origin, is an error;
  - no client id is a warning (the studio cannot sign in).

## Consequences
- In the browser, a script injected into the page cannot read the session or any provider token. It could still
  make requests from that page while it runs, which no browser pattern prevents (RFC 10017 §5).
- The installation needs a client registered with its identity provider. The runbook gives the redirect and
  post-logout URIs.
- Signing out at the provider does not end the studio session at once. It ends at the idle or absolute limit. The
  RFC ties session lifetime to refresh tokens; this design keeps none, and keeps the limits short instead.
  Back-channel logout can come later.
- **Still to do:**
  - the members screen (grants are still made with `dbadmin grant`);
  - a tenant switch for a person in several tenants (the studio works in the first one);
  - a live run against a real identity provider (A5). This one was checked against a test provider with a private
    CA, through the production package, in Chromium.
