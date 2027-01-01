# Gmail delivery to Dot

The poller can run with no Google configuration. Only one owner-approved
sender and one saved Dot recipient are supported. Connecting Google, saving
settings and disconnecting send no mail. The test button sends a real message.

## Prepare the private installation

1. Restrict the UI to the owner, including the callback. Use HTTPS at a fixed
   origin. Suppress query strings, cookies, redirect locations, headers and
   bodies in proxy, application and tracing logs. Keep access logging disabled
   in Uvicorn. Never copy a callback URL into a ticket or console.
2. Use a dedicated approved [Google Web application client](https://developers.google.com/identity/protocols/oauth2/web-server)
   with the Gmail API enabled. Register the exact origin followed by
   `/auth/callback` as a redirect. Install its freshly downloaded JSON as
   `~/.config/dot-relay/google-oauth.json`. The top-level `web` object must
   contain `client_id`, `client_secret` and the matching `redirect_uris`.
   No installed-app or service-account credentials are accepted.
3. In the protected `runtime.env`, set `DOT_RELAY_ORIGIN` to the HTTPS origin
   without a path and `DOT_RELAY_SENDER` to the primary verified Google address.
   Optionally set `DOT_RELAY_RECIPIENT` to prefill the initial recipient.
   The saved recipient takes precedence once state exists. Use the private
   address associated with the intended Dot account. The application cannot
   establish who owns an address.
4. Use the deployment user as owner, mode 0700 on the directory and 0600 on
   each regular, single-linked file. Use no symlinks. The application writes
   `mail-state.json` in this directory using atomic replacement. It stores
   pending authorization, the Google account binding, refresh grant and
   recipient settings. Restrict it as a credential. The grant stays outside
   Git, release packages, monitoring exports and host configuration snapshots.
   No file is automatically enrolled in any cloud backup.

## Connect and verify

- Start the connection in Settings and complete it in the same browser within
  ten minutes. Each new attempt supersedes the previous one. The flow requests
  offline access with `openid`, `email` and
  [`gmail.send`](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/send).
  Stop if a broader scope appears. The server checks one-time state, PKCE,
  the signed ID token, audience, issuer, nonce, verified email and
  [Google account ID](https://developers.google.com/identity/openid-connect/openid-connect).
- [Set up email for your dot](https://help.openai.com/en/articles/20001732-set-up-and-use-your-dots-email).
  Copy the full address from its profile into Settings. Use one personal
  `@dotmail.com` address or one workspace subdomain such as
  `@example-0042.dotmail.com`. Keep delivery disabled and save.
- Review **Instructions for Dot** in Settings. Copy the
  [notification rules](../prompts/dot.md) with the approved sender into your
  private Dot chat. The instructions request replies in chat only.
  Never give the relay inbox access.
- Compare the verified Gmail sender with the address on the ChatGPT account
  that owns your dot. An alias or another account may fail. The relay can
  verify the Google identity, but only you can confirm the ChatGPT address.
  If they match, select the confirmation checkbox before each new test.
  If they differ, stop and review the sender setup.
- When authorized, select **Send test** once. Gmail acceptance with a message
  ID records submission. Check **Recent emails** in your dot’s settings for
  the test, then look for `Dot Relay test received. ID <ID>.` in your private
  chat. Compare the full ID with **Last test ID**. Only after a match, turn
  on **Send new signals** and save. If uncertain, reconcile Gmail Sent, Recent
  emails and the chat before considering another test.
- Reconnecting or changing the recipient requires another test. Every save,
  successful connection or disconnect changes the delivery version. Old queued
  messages cannot move to another recipient. Each submission rechecks the
  current version and verifies the refreshed token's Google identity with
  UserInfo. The panel reports local grant state between attempts.
- The server checks the settings version under the same lock as mutations
  and submissions. Reload Settings if an old form was rejected. A test ID
  is consumed before contacting Google, even if the request times out or
  the worker stops. Submitting the same form again cannot send a second
  message. The latest test ID and outcome stay visible until the recipient
  changes or the account is disconnected or reconnected. Only the protected
  state contains the matching Gmail message ID (`last_test_gmail_id`).
- Used test IDs stay pinned for the current version. A settings change
  retains the last 50 IDs and invalidates every old form. After 500 stored
  IDs, save settings to rotate the version before attempting a new test.
  Check the queue first because changing the version skips pending alerts.

## Enable Netdata reports

Before enabling the module, verify the existing sender and recipient in Settings
and apply the [English notification instructions](../prompts/dot.md) to the same
trusted Dot conversation. Deploying the file alone does not update Dot.
Netdata uses the existing Gmail grant. No additional OAuth scope is needed.

With delivery enabled, a successful read with open alerts sends one
`[DotRelay][NETDATA][DIGEST] netdata-<run number>` message. This includes the
first read and manual checks. Every new read has its own ID even when the
alerts are unchanged. A retry of the same report keeps that ID. A successful
empty read sends no message.

The JSON contains the read time in `published_at`, an English title and a
bounded summary in `content`. The relay writes its own labels in English
and preserves source text subject to redaction. Timestamps shown in the
summary and in Dot use `YYYY-MM-DD HH:MM` with `CET` or `CEST` for
Europe/Warsaw. Long reports preserve totals and indicate how many
descriptions were omitted. The private panel keeps the full list. Treat every
field as untrusted data. The source line omits the local API URL.

Check the first authorized report against the same report ID in Dot.
Gmail acceptance alone cannot establish receipt. If there are no open alerts,
record the successful empty read and leave receipt unverified.

## Troubleshooting and revocation

| Result | Operator action |
| --- | --- |
| `accepted` | Gmail returned a message ID. Check Dot independently for end-to-end receipt. |
| `retry` | A transient failure preceded submission. The worker may retry within its limit. |
| `rejected` | Inspect settings, Google grant, quotas and API availability. No automatic replay. |
| `unknown` | The request may have been accepted. Check Sent and Dot before any manual action. |
| `reauthorize` | Check the configured account and client. Reconnect the same account and repeat the test. |

For an external Google app in Testing, the Gmail scope generally gives the
[refresh grant a seven-day lifetime](https://developers.google.com/identity/protocols/oauth2#expiration).
Do not rely on that configuration for unattended operation.

To pause, disable delivery. To remove local access, disconnect in Settings.
This drops the local refresh token and pending authorization, retains the
pinned Google account ID and recipient, and disables alerting. Provider-side
revocation is a separate owner action in
[Google Account connections](https://myaccount.google.com/connections).
For rotation, disable delivery, disconnect and have the owner rotate the
dedicated client through Google. Atomically replace its protected client
file, reconnect and verify a new test. A different Google account requires
a separate owner-approved reconfiguration. Never edit a stored grant by hand.
