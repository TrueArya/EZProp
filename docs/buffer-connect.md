# Set up public Connect Buffer

The standard Windows app stays bound to localhost. The optional public callback hands a one-time Buffer authorization code back to this PC. Code exchange and draft uploads happen on your PC. The hosted page has no verifier, client secret, credentials, or video.

1. Host the two files in `deploy/buffer` at your chosen HTTPS host, keeping them together. Use a host you control, disable analytics and request-query logging for the callback if possible, and do not add tracking scripts.
2. Register the exact HTTPS address ending in `callback.html` in Buffer on a **public** app client. Request only `account:read`, `posts:write`, and `assets:write`. Never ship or paste a personal API key.
3. Set `BUFFER_OAUTH_CLIENT_ID` to the public client ID and `BUFFER_OAUTH_REDIRECT_URI` to the registered HTTPS address. Open the normal `http://localhost:<port>` launcher address. Start the local app again after changing these settings.
4. On a clean install, run Connect Buffer, approve, and verify account/channel selection. Sign-out, expired sessions, tampered state and cancellation should not send a draft. A real draft test needs explicit approval.

The manual key option remains available. The existing local HTTPS test can use `BUFFER_OAUTH_ORIGIN` instead of the public callback. Do not publish a release merely to enable sign-in.
