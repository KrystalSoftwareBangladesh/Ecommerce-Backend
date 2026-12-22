# Deployment: Celery worker and Celery Beat

Storefront orders and email delivery depend on two background processes
besides Gunicorn. The units must be installed and managed on each server;
the GitHub deploy workflows only restart them (see
[Deploy implications](#deploy-implications)).

## What runs where

| Process | Command | Needed for |
|---|---|---|
| Gunicorn | a systemd unit such as `gunicorn-best-computer-hub.service` (restarted by the deploy workflow) | the API |
| Celery worker | `celery -A EcommerceBackend worker --loglevel=INFO` | sending emails, running scheduled tasks |
| Celery Beat | `celery -A EcommerceBackend beat --loglevel=INFO --schedule <writable path>/celerybeat-schedule` | scheduling the periodic tasks below |
| Redis | broker at `CELERY_BROKER_URL_SETTINGS` | both Celery processes |

Run **exactly one** Beat process per deployment (database). Two Beat
processes enqueue every task twice; the tasks are idempotent, but it wastes
work. Workers can be scaled freely.

## Scheduled tasks (`CELERY_BEAT_SCHEDULE` in `EcommerceBackend/settings.py`)

| Entry | Task | Every | What it does |
|---|---|---|---|
| `expire-pending-orders` | `checkout_api.tasks.expire_pending_orders_task` | 5 min | Cancels PENDING storefront orders whose stock reservation expired, releases their stock and emails the customer. Then releases any other expired reservations. |
| `recover-stale-email-logs` | `email_api.tasks.recover_stale_email_logs_task` | 10 min | Re-dispatches emails stuck in PENDING for 15+ minutes (order emails only; at most 3 times) and marks emails stuck in PROCESSING as FAILED. |
| `recover-stale-sms-logs` | `sms_api.tasks.recover_stale_sms_logs_task` | 10 min | Re-dispatches SMS stuck in PENDING for 15+ minutes (at most 3 times) and marks SMS stuck in PROCESSING as FAILED (never resent: the gateway may already have accepted it). |
| `dispatch-sms-campaigns` | `sms_api.tasks.dispatch_sms_campaigns_task` | 30 s (or the batch gap if shorter, minimum 5 s) | Starts SMS campaigns whose scheduled time is due, then sends the next batch (`SMS_CAMPAIGN_BATCH_SIZE`) of every campaign whose gap (`SMS_CAMPAIGN_BATCH_INTERVAL`) has passed. Needs Beat **and** a worker. Progress lives in the database, so a restart resumes where it stopped and never resends. |
| `dispatch-email-campaigns` | `email_api.tasks.dispatch_email_campaigns_task` | 30 s (or the batch gap if shorter, minimum 5 s) | Same as `dispatch-sms-campaigns`, for bulk email campaigns (`EMAIL_CAMPAIGN_BATCH_SIZE`/`EMAIL_CAMPAIGN_BATCH_INTERVAL`). |
| `cms-publish-scheduled` | `cms_api.tasks.run_scheduled_publishing_task` | 5 min | Runs Wagtail's `publish_scheduled` sweep: publishes `CmsPage`/`CmsSection` revisions whose `go_live_at` is due and unpublishes live pages/sections whose `expire_at` has passed. Creates the same slug-change redirect an explicit API publish would for any `CmsPage` this moves (docs/cms-architecture.md §9, §12). |

All entries are safe to run concurrently and to rerun. The order/email work can
be run by hand:

```bash
python manage.py expire_pending_orders
```

The CMS sweep has no standalone management command of its own; it is
Wagtail's own `publish_scheduled` command, wrapped by
`cms_api.services.scheduling.run_scheduled_publishing` to add the redirect
step, and can be run directly with `python manage.py publish_scheduled` for
the sweep alone (without the redirect step) if needed.

If Beat is not running, expired storefront orders stay PENDING (they still
cannot be confirmed), lost order emails are never retried, and CMS content
scheduled via `go_live_at`/`expire_at` never actually goes live or expires.

## Environment and settings

From `EcommerceBackend/env.py` (copied from `.env.example`; never commit it):

- `CELERY_BROKER_URL_SETTINGS` — Redis URL used by the API, worker and Beat.
  All three must point at the same broker.
- `FRONTEND_BASE_URL_SETTINGS` — storefront URL used in order email links and the unsubscribe link of email campaigns (a campaign cannot be sent while it is empty).
- SMTP settings (`SMTP_*_SETTINGS`, `EMAIL_FROM_SETTINGS`) — used by the
  worker, which is where emails are actually sent.

In `EcommerceBackend/settings.py` (not environment-driven):

- `CHECKOUT_RESERVATION_MINUTES = 30` — how long a storefront order holds
  its stock. Because expired orders are now cancelled automatically, this is
  also the window staff have to confirm a new order.

## Example systemd units

Adjust paths, user and unit names to the server. These are examples only.
Unit names differ per server: the production workflow restarts
`gunicorn-best-computer-hub`, `celery-worker-bestcomputerhub` and
`celery-beat-bestcomputerhub`, and the dev workflow restarts
`gunicorn-best-computer-hub`, `celery-best-computer-hub` and
`celery-best-computer-hub-beat`. A server must provide the unit names its
own workflow restarts.

```ini
# /etc/systemd/system/ecommerce-celery-worker.service
[Unit]
Description=Ecommerce Celery worker
After=network.target redis-server.service

[Service]
User=<deploy user>
WorkingDirectory=<project path>
ExecStart=<project path>/env/bin/celery -A EcommerceBackend worker --loglevel=INFO
Restart=always

[Install]
WantedBy=multi-user.target
```

```ini
# /etc/systemd/system/ecommerce-celery-beat.service
[Unit]
Description=Ecommerce Celery Beat
After=network.target redis-server.service

[Service]
User=<deploy user>
WorkingDirectory=<project path>
ExecStart=<project path>/env/bin/celery -A EcommerceBackend beat --loglevel=INFO --schedule /var/lib/ecommerce/celerybeat-schedule
Restart=always

[Install]
WantedBy=multi-user.target
```

## Deploy implications

- The deploy workflows restart Gunicorn, the Celery worker and Celery Beat
  (`sudo systemctl restart <unit>`), so task code changes (any `tasks.py`,
  `email_api/services/email.py`, `checkout_api/services.py`, settings) go
  live with the deploy.
- Migrations run before the restarts, so the worker and Beat start on the
  migrated schema.
- The workflow scripts run with `set -e`: a unit that does not exist on the
  server fails the deploy at that step. Unit names differ per server, so
  install units under the names the server's workflow restarts before
  deploying there.

## Wagtail CMS site setup (issue #463)

`python manage.py migrate` installs the Wagtail CMS apps and creates a
default `wagtail.sites.Site` pointing at `localhost`. After the first
migrate that includes the CMS, run once per deployment:

```bash
python manage.py setup_cms_site
```

It points the default site at the hostname in `FRONTEND_BASE_URL_SETTINGS`
(override with `--hostname`). The command is idempotent and does not touch
pages. CMS pages themselves are headless: the API serves them and the
Wagtail admin lives at `/cms-admin/`.

The CMS cache uses `CMS_CACHE_URL_SETTINGS` (Redis URL) and falls back to
a local memory cache when it is absent. **`CMS_CACHE_URL_SETTINGS` must
be set to a shared Redis URL in any deployment that runs more than one
process against the same database** — multiple gunicorn workers/pods,
or the Celery worker that runs `cms-publish-scheduled` alongside the
web processes. The fallback local memory cache is per-process: a
publish handled by the Celery worker (or by one gunicorn worker) would
invalidate only that process's own cache, leaving every other process
serving stale public CMS content until the safety-net TTL
(`CMS_PUBLIC_CACHE_TTL`, 5 minutes) expires it. It does not need to be
the same Redis *server* as `CELERY_BROKER_URL_SETTINGS`/
`REDIS_CACHE_URL_SETTINGS`, only reachable from every process that
serves or writes CMS content; using a different database index on the
same server (as those two settings already do) is sufficient.

## SMS gateway (`sms_api`, issue #632)

Optional `env.py` settings (see `.env.example`); without them the
deployment logs SMS instead of sending them:

| Setting | Meaning |
|---|---|
| `USER_PHONE_LOGIN_PREFIX_SETTINGS` | Optional, default `+88`. Completes a local number typed at login (`01712345678`) into the stored form. |
| `USER_PHONE_PATTERN_SETTINGS`, `USER_PHONE_MESSAGE_SETTINGS` | Optional. The stored form of `User.phone` (regex and its error message); defaults to `+88` and 11 digits. |
| `SMS_PROVIDER_SETTINGS` | `console` (default, logs only) or `songbird` |
| `SONGBIRD_SMS_BASE_URL_SETTINGS` | Required with `songbird`; no default in code (`.env.example` has the provider's address). Sending is refused with a "not configured" error while it is blank. |
| `SONGBIRD_SMS_API_KEY_SETTINGS`, `SONGBIRD_SMS_SECRET_KEY_SETTINGS` | From the provider's interconnection mail. Never commit them. |
| `SONGBIRD_SMS_CALLER_ID_SETTINGS` | The sender ID shown on the handset for **masked** SMS (the operator-approved mask, e.g. the store's name). A campaign can instead send non-masked, which omits it (issue #753). Required only for masked sending. |
| `SONGBIRD_SMS_NON_MASKED_CALLER_ID_SETTINGS` | The sender value for non-masked SMS (issue #755): a phone number that is **not** a registered mask. The gateway then delivers from its own number. It refuses an empty value. Required only for non-masked sending. |
| `SMS_CAMPAIGN_BATCH_SIZE_SETTINGS` | Optional, default `100`. Messages of one campaign dispatched per batch (issue #706). |
| `SMS_CAMPAIGN_BATCH_INTERVAL_SETTINGS` | Optional, default `60`. Seconds to wait between two batches of a campaign (the real gap is this plus up to one Beat tick). |
| `SMS_CAMPAIGN_STALL_AFTER_SETTINGS` | Optional, default `300` (minimum `60`). A sending campaign whose next batch is this many seconds overdue, or a scheduled one this long past its time, is shown as stalled in the admin (Beat or the worker is probably stopped). |
| `EMAIL_CAMPAIGN_BATCH_SIZE_SETTINGS` / `_INTERVAL_SETTINGS` / `_STALL_AFTER_SETTINGS` | Optional, same defaults and meaning as the `SMS_CAMPAIGN_*` settings above, for bulk email campaigns (issue #789). |
| `API_BASE_URL_SETTINGS` | Optional, no default. This backend's own public base URL (no trailing slash). Used only to build the one-click unsubscribe link (RFC 8058) a mail client POSTs to directly; left unset, campaign email goes out with no `List-Unsubscribe` header. It is a separate host from `FRONTEND_BASE_URL_SETTINGS` in production. |
| `SMS_CAMPAIGN_TIMEZONE_SETTINGS` | Optional, default `Asia/Dhaka`. Used to read a schedule time sent without an offset and for the quiet-hours warning (9:00-21:00). |

- The gateway refuses unknown IPs (status `5400`): each server's outbound
  IP must be whitelisted by the provider before SMS can be sent from it.
- The documented gateway URL is plain HTTP, so keys and message text are
  not encrypted in transit; switch the base URL to HTTPS if the provider
  offers it.
- A Celery worker must be running for SMS to be sent.
