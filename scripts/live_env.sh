#!/bin/sh
# Create .env.live: the settings for the live site on this computer (tunnel
# mode), kept apart from the dev .env. Generates fresh random passwords and
# copies the LLM settings and keys over from .env, file to file: nothing is
# printed. Refuses to overwrite an existing .env.live.
#   sh scripts/live_env.sh tenderscout.in
set -eu
domain="${1:?usage: scripts/live_env.sh <domain>}"
out=.env.live
[ -e "$out" ] && { echo "$out already exists; edit it, or move it away first."; exit 1; }

rand() { openssl rand -hex 24; }
pg_pass=$(rand)
umask 077  # owner-only, from the moment it exists

# The production template with the dev defaults swapped out.
sed \
  -e "s|^APP_ENV=.*|APP_ENV=production|" \
  -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$pg_pass|" \
  -e "s|^DATABASE_URL=.*|DATABASE_URL=postgresql+asyncpg://tenderscout:$pg_pass@postgres:5432/tenderscout|" \
  -e "s|^S3_ACCESS_KEY=.*|S3_ACCESS_KEY=ts-$(openssl rand -hex 8)|" \
  -e "s|^S3_SECRET_KEY=.*|S3_SECRET_KEY=$(rand)|" \
  -e "s|^# DOMAIN=.*|DOMAIN=$domain|" \
  -e "/^EMBEDDINGS=/d" \
  .env.example > "$out"

# Light mode by default, so the live site fits next to the dev stack in
# Docker's memory: embeddings from Cloudflare Workers AI, no local embedder.
cat >> "$out" <<'EOF'

# --- live site (tunnel mode) -------------------------------------------------
# From the Cloudflare dashboard: Zero Trust > Networks > Tunnels > your tunnel.
TUNNEL_TOKEN=
# Embeddings from Cloudflare (no 3.5 GB local embedder). Token permission:
# "Workers AI: Read". For local embeddings instead: EMBEDDINGS=local and
# EMBEDDER_REPLICAS=1 (needs ~4 GB more Docker memory).
EMBEDDINGS=cloudflare
EMBEDDER_REPLICAS=0
CLOUDFLARE_ACCOUNT_ID=
CLOUDFLARE_API_TOKEN=
API_WORKERS=1
WORKER_CONCURRENCY=1
EOF

# LLM settings from the dev .env (values never printed).
if [ -f .env ]; then
  copied=""
  for key in LLM_PROVIDER LLM_MODEL LLM_FALLBACKS ANTHROPIC_API_KEY GEMINI_API_KEY \
             GOOGLE_API_KEY GROQ_API_KEY FETCH_USER_AGENT; do
    line=$(grep -E "^$key=" .env | tail -n 1 || true)
    [ -n "$line" ] || continue
    grep -v -E "^$key=" "$out" > "$out.tmp" && mv "$out.tmp" "$out"
    printf '%s\n' "$line" >> "$out"
    copied="$copied $key"
  done
  [ -n "$copied" ] && echo "copied from .env:$copied"
fi

echo "created $out (owner-only). Still to fill in: TUNNEL_TOKEN, CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_API_TOKEN."
