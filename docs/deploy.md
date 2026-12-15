# Deploying TenderScout

One Linux server running the whole stack with Docker Compose, behind Caddy for
HTTPS. `docker-compose.prod.yml` is separate from the dev `docker-compose.yml`
on purpose: nothing from the laptop setup (source mount, `--reload`, Mailpit,
published database ports) can reach the live site by accident.

## What you need

- **A server**: 4 vCPU / 8 GB RAM / 60 GB disk is comfortable. The embedder
  (bge-m3 on CPU) wants about 3 GB of RAM on its own. Ubuntu 24.04 with Docker
  Engine and the Compose plugin.
- **A domain** whose DNS `A` record points at the server (and `www` too, if
  you want it redirected). Ports 80 and 443 open; nothing else.
- **An SMTP provider (optional)** for password resets and the daily digest
  (for example Brevo, Amazon SES, Postmark or Zoho Mail), with SPF and DKIM
  set up for your domain so the emails aren't marked as spam. Without one the
  site still runs: leave `SMTP_HOST` unset, and the forgot-password page says
  resets aren't available while the digest goes out on Telegram only.
- **An LLM key.** The Gemini and Groq free tiers may use prompts to train
  their models, and a live site processes real company data (turnover,
  certificates). Use a paid tier for production: Anthropic, or Gemini/Groq
  on a paid plan whose terms exclude training.

## How much server you need

Measure it on any running stack with `make footprint` (RAM per container,
image and volume sizes).

| Mode | RAM | Disk | Server |
| --- | --- | --- | --- |
| Default: embedder on the server | about 4.5 GB (embedder 3.5-3.7 GB) | about 10 GB | 8 GB |
| `EMBEDDINGS=cloudflare`, `EMBEDDER_REPLICAS=0` | about 0.8 GB idle, 1-1.5 GB busy | about 5 GB | 2-4 GB |

The embedder (bge-m3) is most of it. With `EMBEDDINGS=cloudflare` the same
model runs on Cloudflare Workers AI instead (free daily allowance, needs
`CLOUDFLARE_ACCOUNT_ID` and a `CLOUDFLARE_API_TOKEN` with Workers AI read
access), so search and matching behave the same; the trade-off is that tender
and profile text goes to Cloudflare to be embedded. On a 2 GB server also set
`API_WORKERS=1` and `WORKER_CONCURRENCY=1`.

Every service has a memory cap (`mem_limit`), so one runaway process is
restarted on its own instead of starving the database. The worker runs the
scheduler too (`celery worker -B`), which is right for one worker container.

## On Oracle Cloud's free tier (Arm)

The Always Free Ampere A1 server (Arm, up to 12 GB RAM for new accounts)
runs the whole stack. Every image has an Arm build; only the embedder needs
its Arm tag, so add to `.env`:

```
EMBEDDER_IMAGE=ghcr.io/huggingface/text-embeddings-inference:cpu-arm64-1.9
```

Two Oracle-specific steps, or the site won't load:
- **Open ports 80 and 443 twice:** in the VCN's security list (ingress
  rules), and in the server's own firewall. Oracle's Ubuntu image blocks
  everything except SSH with iptables.
- **Keep it busy or upgrade the account:** Oracle reclaims free servers
  that stay under 20% CPU, network and memory for 7 days. Upgrading to
  Pay As You Go stops that; usage inside the free limits stays free.

## On your own computer with Cloudflare Tunnel

No server at all: the production stack runs on your own computer (a laptop on
home Wi-Fi is fine) and the site is served at `https://tenderscout.in`
through [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/)
(free). `cloudflared` opens an outbound connection to Cloudflare and visitors'
requests come back down it, so no port is opened and the router isn't touched,
and it works where inbound connections are impossible (CGNAT, mobile data).
Cloudflare's edge holds the HTTPS certificate; Caddy serves plain HTTP inside
Docker (`deploy/Caddyfile.tunnel`), and only Caddy is reachable through the
tunnel.

It runs as its own Compose project (`tenderscout-live`) with its own settings
file (`.env.live`), next to the dev stack and sharing nothing with it. By
default it uses Cloudflare for embeddings, so it needs about 1 GB of Docker
memory on top of the dev stack.

The trade-off: the site is up only while the computer is on, awake, online
and running Docker. Fine for a demo; not for real customers.

**Steps**

1. The domain's nameservers must be Cloudflare's (Cloudflare dashboard >
   the domain > DNS shows it as Active). A tunnel can only serve a domain
   whose DNS Cloudflare runs.
2. Create the tunnel: Cloudflare dashboard > Zero Trust > Networks > Tunnels
   > Create a tunnel > Cloudflared. Name it `tenderscout-live`. On the
   install page, choose Docker and copy only the long token after
   `--token` (you don't need to run that command).
3. Still in the tunnel: Public hostnames (Routes) > Add: hostname
   `tenderscout.in`, service type `HTTP`, URL `caddy:80`. Add a second one
   for `www.tenderscout.in`, same service. Cloudflare creates the DNS records.
4. A Workers AI token for embeddings: My Profile > API Tokens > Create Token >
   Custom: permission Account > Workers AI > Read. The account ID is on the
   dashboard's home page (Account ID, right column).
5. On your computer, in the repo:

   ```bash
   make live-env domain=tenderscout.in   # .env.live with fresh random passwords
   ```

   It copies the LLM settings and keys from your dev `.env` and prints which
   ones (never their values). Open `.env.live` in your editor and fill in
   `TUNNEL_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN`.
6. Start it, then create the demo data and a login:

   ```bash
   make live-up                          # first build takes a few minutes
   make live-ps                          # everything running / healthy?
   make live-seed                        # demo company + 3 tenders
   make live-user email=demo@tenderscout.in name="Demo"
   ```

   `make live-logs` should show cloudflared's `Registered tunnel connection`
   lines; then open `https://tenderscout.in`.
7. Keep the computer awake while the site should be up (macOS: System
   Settings > Battery/Energy > prevent sleeping when the display is off, on
   power; or run `caffeinate -s` in a terminal), and set Docker to start at
   login. Containers restart on their own (`restart: unless-stopped`).

`make live-down` stops the site (data kept). Free LLM tiers may train on
prompts: on a demo site keep to demo data, or use a paid key.

*Quick tunnels* (`cloudflared tunnel --url ...`, a random `trycloudflare.com`
address, no account) don't carry Server-Sent Events, so analysis progress
wouldn't stream; and the address changes on every restart. Use the named
tunnel above.

## Demo mode (a "Try the demo" button)

For a portfolio site: visitors click **Try the demo** on the login page and
are logged in as one shared account, with no sign-up and no password. Because
everyone shares it, the API keeps one visitor from spoiling it for the next:

- **Read-only profile.** The company profile, its documents and past projects
  can't be changed, and manual matching runs are off (matching still runs
  daily). The password can't be reset.
- **Small daily limits**, shared by all visitors: 3 analyses, 2 uploads and
  10 questions per 24 hours (`DEMO_MAX_*`).
- **Cleared after a day.** An hourly job removes visitors' uploads and
  analyses older than `DEMO_KEEP_HOURS` (24).
- **Pinned examples.** Finished analyses you pin stay for every visitor and
  can't be changed by them, so the demo always has results to open.

Set it up once the demo company exists (`make live-seed` on the live site):

1. A login for it: `make live-user email=demo@tenderscout.in name="Demo"
   company=<the demo company id>`. Pick any long password; nobody needs it.
2. `DEMO_EMAIL=demo@tenderscout.in` in the server's env file, then
   `make live-up` (or restart the stack).
3. Log in as the demo, run one or two analyses, take them as far as you want
   shown (a bid decision adds the checklist and drafts), then
   `make live-demo-pin`. `make live-demo` lists what is pinned.

## First deploy

```bash
git clone <repo> tenderscout && cd tenderscout
cp .env.example .env
```

Edit `.env` on the server (never commit it):

| Setting | Value |
| --- | --- |
| `APP_ENV` | `production` |
| `DOMAIN` | `tenderscout.in` |
| `POSTGRES_PASSWORD` | random, 16+ characters: `openssl rand -base64 24` |
| `S3_ACCESS_KEY` / `S3_SECRET_KEY` | not `minioadmin`; secret random, 16+ characters |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_STARTTLS` | from your mail provider; leave unset to run without email |
| `SMTP_FROM` | `TenderScout <alerts@tenderscout.in>` (needed when `SMTP_HOST` is set) |
| `LLM_PROVIDER`, its API key, `LLM_FALLBACKS` | see `.env.example` |
| `TELEGRAM_BOT_TOKEN` | optional |

`DATABASE_URL`, `APP_BASE_URL`, `WEB_ORIGINS` and the internal service URLs
are set by the compose file from these, so leave them as they are.

```bash
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml ps        # everything healthy?
docker compose -f docker-compose.prod.yml logs -f api caddy
```

The first start downloads the embedding model (about 2.3 GB), and Caddy gets
a certificate from Let's Encrypt. The `migrate` service applies the database
schema before the API, worker and MCP servers start.

### Or: prebuilt images from Docker Hub

Building the web app needs a few GB of RAM; on a small server, build on your
own machine instead and let the server only download. Both of our images live
in one Docker Hub repository as tags (`app-<commit>`, `web-<commit>`), so it
can be private on a free account.

On your machine, with everything committed:

```bash
docker login -u arjun394        # an access token, not your password
make images-push                # builds, checks for secrets, pushes
```

It prints the two image names. On the server, add them to `.env`, then:

```bash
docker login -u arjun394        # a read-only access token, if the repo is private
docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml up -d --no-build
```

The images hold code only. `.dockerignore` keeps every `.env` and key file
out, and `make images-check` looks inside both images before anything is
pushed; the secrets come from the server's `.env` when the containers start.
Images are built for x86 servers; for an Arm one (Oracle A1, AWS Graviton)
use `make images-push IMAGE_PLATFORM=linux/arm64`, which is slower on an
Intel machine. To roll back, point `APP_IMAGE`/`WEB_IMAGE` at an older tag.

### Safety checks built in

- `docker compose` refuses to start if a required secret is unset.
- With `APP_ENV=production` the API refuses to start while it still has a dev
  default: the `change-me` passwords, `minioadmin`, an `http://` or localhost
  `APP_BASE_URL`, Mailpit, or a `.local` sender address
  (`core/config.py: production_problems`). The log says which setting.
  Email itself is optional: with no `SMTP_HOST` it logs a warning and runs.
- The interactive API docs (`/docs`, `/openapi.json`) are off.
- Only Caddy is published. Postgres, Redis, MinIO, the API and the MCP
  servers are reachable only inside the Docker network.
- Abuse limits: analyses and questions per company per day, reset emails per
  account per hour, sign-ups per hour (`MAX_*` in `.env.example`).

## Updating

```bash
git pull
docker compose -f docker-compose.prod.yml up -d --build
```

Migrations run automatically on every start.

## Backups

Two things hold data: Postgres (accounts, companies, tenders, analyses) and
MinIO (the PDFs). Back up both, every night, to somewhere off the server.

```bash
# Database: a compressed dump.
docker compose -f docker-compose.prod.yml exec -T postgres \
  pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB" > "backup-$(date +%F).dump"

# PDFs: copy the MinIO volume (or mirror the bucket with `mc mirror`).
docker run --rm -v tenderscout_miniodata:/data -v "$PWD":/out alpine \
  tar czf "/out/pdfs-$(date +%F).tgz" -C /data .
```

Restore a dump into an empty database with `pg_restore -d "$POSTGRES_DB" --clean`.
Test a restore once before you need it.

## Scheduled jobs (Celery beat, Asia/Kolkata)

| Time | Job |
| --- | --- |
| 00:05 | Close tenders whose bid deadline has passed |
| 11:45 | Fetch new tenders from GeM's public listing |
| 12:45 | Match tenders to every company |
| 13:15 | Send the daily digest |
| every hour, :20 | Demo mode only: clear what demo visitors left over a day ago |
