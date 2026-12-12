# Matching graph and daily digest (Phase 6)

Every morning, each company gets a short list of new tenders worth a look.
That list is built in three stages, cheapest first, so that the expensive LLM
sees at most 20 tenders per company per day:

```
all open tenders
  → SQL filters        (free)       open, deadline ≥ 3 days, company's states or
                                     "All India", value ≤ 5× avg turnover,
                                     not already scored for this company
  → embedding match    (free-ish)   profile text vs listing + best passage (bge-m3)
  → LLM rerank         (paid)       top 20 only, ONE batched call, score 0–100
  → matches table      → 08:00 digest (Telegram + email) of scores ≥ 60
```

```
START → load_company → screen → rerank → END
```

| Node | Reads (via MCP) | LLM? | Writes to state |
|---|---|---|---|
| `load_company` | `get_profile`, `get_past_projects`, `get_match_history` | no | `profile_text`, `company_card`, `states`, `max_value`, `exclude_tender_ids` |
| `screen` | `screen_tenders` (SQL filters + similarity, all in tender-mcp) | no | `screen` (funnel counts + top-k candidates) |
| `rerank` | none | yes, `match_rerank@v1`, low effort, one call | `scored`, `llm_usage`, `prompt_chars` |

`agents/match_runner.run_matching` wraps the graph. It creates a `match_runs`
row first, so a crash still leaves a trace. It upserts `matches` and fills
in the run's funnel counts, tokens and cost.

## Schedule

| Time (IST) | Beat entry | Task |
|---|---|---|
| 06:30 | `fetch-gem-daily` | fetch new listings |
| 07:30 | `match-all-daily` | embed new listings, then queue one `run_matching` per company |
| 08:00 | `send-digests-daily` | send each company its pending matches |

## Design decisions

- **Cheap filters first, and the savings are measured.** Each `match_runs`
  row records the measured tokens and cost, plus a *baseline*: what the same
  rerank would have cost if every open tender had been sent. The baseline is
  estimated from the run's own measurements. The prompt's fixed part (system
  prompt and company card) and its per-tender cards are split by character
  share, then the cost per card is scaled up to all open tenders, in batches
  of the same size. Both are priced at a reference model (Claude Opus 5.5
  list price), so a run on Gemini's free tier, billed $0, still shows what
  the design saves. `make match-report` and `GET /matching/savings` show
  the totals.
- **Incremental by default.** `get_match_history` returns the tenders the
  LLM has already scored for this company, and the SQL filter excludes them.
  The second day costs only the new listings. A tender that was screened
  but never scored (the LLM call failed, or it fell outside the top 20) is
  tried again the next day.
- **One batched rerank call, not 20 calls.** The fixed part of the prompt is
  sent once instead of 20 times. The model also scores tenders against each
  other, which keeps the scores consistent. Tenders are referred to as `T1`
  to `T20`, the same idea as the bid graph's refs. Unknown refs are ignored,
  and skipped tenders stay unranked, so they are tried again.
- **The similarity floor is low on purpose.** bge-m3 scores are compressed:
  catering and medicines tenders scored 0.45–0.50 against an IT and
  electrical profile, and relevant tenders scored 0.48–0.61. The ranges
  overlap, so any threshold would either let junk through or drop good
  tenders. `MATCH_MIN_SIMILARITY=0.35` removes only obvious noise. The
  ordering plus the top-20 cap does the narrowing, and the LLM makes the
  final call.
- **Two vectors per tender.** `tenders.listing_embedding` embeds the
  one-line listing (title, category, organisation, location). Fetched
  listings have no PDF yet, so this is all there is. When a document is
  parsed, its best-matching chunk also counts. The similarity is the higher
  of the two, and the best passage goes to the LLM, with its page.
- **Unpriced tenders are kept.** Many listings don't state a value. The value
  filter (≤ 5× average turnover) removes only tenders known to be too big.
- **No checkpointer.** The matching graph is a straight line and a run is
  idempotent: matches are upserted on (company, tender). A failed run is
  simply run again. Compare the bid graph, which must wait days for a person.
- **The digest is a separate task, not a graph node.** Matching runs at 07:30
  and sending at 08:00. A slow LLM can't delay or duplicate notifications,
  and a failed send is retried without rerunning the LLM. Pending matches are
  locked with `FOR UPDATE SKIP LOCKED`. They are marked `notified_at` only if
  at least one channel delivered them. Each send is logged to `audit_log` as
  `notify.telegram` or `notify.email`.
- **Digest safety.** Portal text is HTML-escaped (Telegram uses HTML parse
  mode). Long Telegram messages are trimmed by whole items to fit the
  4096-character limit. The bot token is part of the Telegram API URL, so
  error messages never include the URL.

## Measured on the demo data (Gemini 3.5 Flash, real bge-m3)

`scripts/demo_listings.py` seeds 31 labelled synthetic listings:
- 11 relevant;
- 2 borderline;
- 10 unrelated;
- 4 in other states;
- 2 too large;
- 1 closing tomorrow;
- 1 closed.

| Run | Funnel (open → SQL → embedding → LLM → matched) | Tokens | Baseline | Saved |
|---|---|---|---|---|
| 1st | 33 → 26 → 25 → 20 → 11 | 5,321 | ~8,952 | 41% |
| 2nd (next day, nothing new) | 33 → 6 → 5 → 5 → 1 | 2,192 | ~12,350 | 82% |

The second baseline is higher only because it is estimated from 5 cards
instead of 20, which is noisier.

What the scores looked like:
- **Relevant work scored 62–92:** UPS, laptops, LAN cabling, IT AMC.
- **Big tenders scored lower:** relevant work over twice the company's
  turnover scored 52–74, with that given as the concern.
- **Neighbouring trades scored 35–42:** hospital rewiring and solar street
  lights.
- **Unrelated work scored 5–10:** catering, medicines, uniforms.

With 33 open tenders, most of the saving comes from the SQL filters. On a
real portal, with thousands of open tenders a day and the LLM still capped
at 20, the saving approaches 100%.

## Running it

```bash
make seed            # demo company + 31 demo listings
make match           # run matching now (real LLM: LLM_PROVIDER in .env)
make match-report    # funnel, tokens and savings per run
make digest          # send pending matches; dev email goes to Mailpit
open http://localhost:8025   # Mailpit inbox
```

API:
- `POST /matching/runs {"company_id": ...}` queues a run.
- `GET /matching/runs?company_id=...` lists runs.
- `GET /matching/savings` gives the totals.
- `GET /companies/{id}/matches?min_score=60` lists a company's matches.

Telegram: create a bot with @BotFather and put `TELEGRAM_BOT_TOKEN` in `.env`.
Then set the company's `telegram_chat_id` (message the bot, then read the
id from `getUpdates`). Email uses `SMTP_*`; in docker-compose it defaults to
Mailpit, which catches every message and delivers none.
