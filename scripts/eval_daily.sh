#!/bin/bash
# Daily resume of the Gemini evals (free tier: each model has a daily request
# cap, so a full 120-analysis run takes several days). Runs are resumable:
# each call picks up the analyses not yet in runs.jsonl and stops cleanly at
# the rate limit. Installed by `make eval-schedule` as a launchd agent.
#
# It talks to the running worker container with `docker exec` instead of
# `make`/`docker compose`: launchd jobs may not read ~/Desktop (macOS privacy
# rules), and this way the job needs no file from the repo. Results are still
# written to evals/results/ through the container's code mount.
set -u
PATH=/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin
WORKER=tenderscout-worker-1
MODELS=(gemini-3.5-flash-lite gemini-3.5-flash)

echo "=== $(date '+%Y-%m-%d %H:%M %Z') ==="
if ! docker inspect -f '{{.State.Running}}' "$WORKER" 2>/dev/null | grep -q true; then
    echo "The worker container is not running (start Docker and 'make up'); skipped."
    exit 0
fi
for model in "${MODELS[@]}"; do
    echo "--- $model"
    # -e: the model for this run only; the provider and key come from the
    # container's own environment (.env), never from this script.
    # A per-minute 429 also stops a run; wait it out and resume. An attempt
    # that finishes no analysis at all means the daily cap: stop for today.
    for attempt in 1 2 3 4 5 6 7 8; do
        out=$(docker exec -e LLM_PROVIDER=gemini -e LLM_MODEL="$model" "$WORKER" \
            python -m evals.run_evals 2>&1)
        echo "$out"
        echo "$out" | grep -q "^Stopped:" || break           # all done
        echo "$out" | grep -qE "^\[[0-9]+/[0-9]+\]" || break  # no progress: daily cap
        echo "--- rate limited after some progress; resuming in 65 s (try $attempt)"
        sleep 65
    done
done
