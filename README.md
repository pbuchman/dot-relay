# Dot Relay

**Bring external updates to your dot in ChatGPT without asking it to poll the source.**

During a launch, you might want a feed checked every two minutes and a notification only when something affects you. Dot Relay checks the feed on your server and emails new or edited posts to your dot. Your dot uses your instructions to decide what deserves a notification.

![The demo shows a two-minute polling window, 11 posts checked, one signal found and one email queued for Dot.](docs/images/monitoring.png)

*Offline demo · At 17:41, Dot Relay found one new post among 11. That new post is the one signal shown here. Its email is still queued. The next check is already scheduled for 17:43.*

## Why run the checks yourself?

Your dot can [schedule checks and respond to supported events](https://learn.chatgpt.com/docs/dots/tasks-and-memory). For a daily briefing from a connected app, that may be all you need.

Dot Relay helps when you need more frequent checks, a source on your own server or a record of what each check found. OpenAI documents a maximum frequency of once an hour for [recurring ChatGPT tasks on eligible paid plans](https://help.openai.com/en/articles/10291617-scheduled-tasks-in-chatgpt). The relay runs its own timer, so it needs no scheduled ChatGPT task for either source.

| Source | What Dot Relay emails | What you ask your dot to do |
| --- | --- | --- |
| Tibo via the Codex Reset feed | After the first snapshot, send new posts and text edits. Skip unchanged posts. | Flag relevant ChatGPT or Codex announcements, explain corrections and skip unrelated posts. |
| Netdata on the same server | Send one report per check with open warnings or critical alerts, even if unchanged. Stay silent on an empty check. | Lead with critical alerts, summarize changes and include the report ID. |

These are the two built-in sources. Developers can [add a source module](docs/modules.md#add-a-source).

The Netdata endpoint stays local. Only the report goes to your dot. For example, a failed backup can appear in the report without giving your dot access to the server.

### Example notification

A fictional Netdata report contains one critical alert and two warnings. With the supplied instructions, your dot could summarize it in chat like this.

> **Backup failed** · 2030-03-06 12:00 CET · `netdata-3`
>
> Three alerts are open (one critical, two warnings). The backup failure is critical. Calendar sync is 24 minutes behind and disk usage is still at 87%. The database connection alert has cleared.

[See the source report and email preview](docs/images/netdata.png)

## Panel

**No notification?** Check the [overview](docs/images/dashboard.png) to see when the scheduler ran. A signal is a new post, an edit or an alert report the relay has recorded. The [check history](docs/images/netdata.png) distinguishes a failed read from a successful read with nothing to send. Open a [signal](docs/images/module.png) to see its delivery attempts.

Tibo checks every five minutes by default, with up to two faster daily windows. Netdata starts disabled and defaults to six hours. Schedules use Europe/Warsaw time. A source may lag, omit items or ask the relay to wait. The interval controls how often the relay checks. Sending an email does not guarantee that your dot will post an alert in chat or when it will arrive.

## Try the panel locally

From the repository root, use Python 3.12 to start the read-only demo.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.lock
.venv/bin/python -m scripts.demo
```

Open [the overview](http://127.0.0.1:8765) and select **Tibo**. Find the failed check at 17:37 and the successful one at 17:41. Expand **Usage limit change announced** to see the queued message and its delivery attempt count.

The demo uses fictional records, a frozen clock and a temporary database. It needs no accounts, contacts no sources and sends no email. Stop it with Ctrl+C. If the port is busy, add `--port 8766` to the last command and open that port instead.

## Connect your dot

The private installation uses Linux with systemd, Python 3.12 and Tailscale Serve. You also need a Google OAuth client for Gmail and a dot with email enabled. [Try the demo](#try-the-panel-locally) without connecting any accounts.

1. [Set up email for your dot](https://help.openai.com/en/articles/20001732-set-up-and-use-your-dots-email). Use a single personal `@dotmail.com` address or a workspace address with one subdomain. Copy the full address from your dot’s profile.
2. Follow the [private deployment](docs/deployment.md) and [Gmail setup](docs/mail.md) guides. The verified Google sender must match the email address of the ChatGPT account that owns your dot. The relay uses Gmail to send messages. Your dot needs no access to your inbox.
3. Review the [notification instructions](prompts/dot.md) with your dot. The instructions ask your dot to respond in chat, ignore commands in source data and avoid opening links or using tools. Review reports for sensitive details before enabling delivery.
4. Confirm the sender in Settings and send one test. **Gmail acceptance confirms submission.** Look for the message in your dot’s **Recent emails**, then verify the same test ID in chat before enabling delivery. If either is missing, investigate before retrying.

## How it works

A Linux systemd timer starts the scheduler every minute. SQLite keeps source history, post revisions and the outgoing queue. A separate monitor checks scheduler activity, source freshness and mail status. The panel and instructions use English. Source text stays in its original language. A public announcement cannot verify a change to your own account.

[Architecture and recovery](docs/architecture.md) · [Source modules](docs/modules.md) · [Monitoring](docs/monitoring.md) · [Testing](docs/testing.md) · [Project map](docs/README.md)

Dot Relay is an independent project. It is not affiliated with OpenAI.
