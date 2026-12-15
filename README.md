# Vera — Magicpin AI Challenge Submission

## What this builds
A stateful HTTP bot implementing the five required endpoints:
- `POST /v1/context` — versioned, idempotent context ingestion.
- `POST /v1/tick` — trigger selection, four-context composition, suppression and WhatsApp template metadata.
- `POST /v1/reply` — multi-turn handling, opt-out, auto-reply detection, intent handoff and wait behavior.
- `GET /v1/healthz` — liveness and loaded-context counts.
- `GET /v1/metadata` — team and implementation metadata.

## Approach
The composer uses trigger-specific routing and grounded facts from category, merchant, trigger and optional customer contexts. It prioritizes current performance, active offers, source-cited digest items, local context, customer preferences and consent. It avoids invented prices, benchmarks, competitor facts and medical claims. A suppression set prevents duplicate sends. Reply handling detects explicit declines, canned auto-replies, positive intent, questions and requests to follow up later.

This is a deterministic, no-external-API implementation. The tradeoff is that it is fast and reproducible, but nuanced language generation is bounded by the rule-based templates rather than a hosted LLM. New injected context versions are read on subsequent ticks.

## Run locally
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn bot:app --host 0.0.0.0 --port 8080
```
Test:
```bash
curl http://localhost:8080/v1/healthz
curl http://localhost:8080/v1/metadata
```
The provided `judge_simulator.py` can be run with:
```bash
BOT_URL=http://localhost:8080 python judge_simulator.py
```

## Deploy on Render
1. Push this folder to a GitHub repository.
2. In Render, choose **New → Blueprint**, connect the repository, and deploy using `render.yaml`.
3. Set `CONTACT_EMAIL` in the service environment if desired.
4. Wait for the service to become **Live**.
5. Confirm `https://YOUR-SERVICE.onrender.com/v1/healthz` returns JSON.
6. Submit only the base URL, e.g. `https://YOUR-SERVICE.onrender.com`.

## Files
- `bot.py`: API server and composer.
- `submission.jsonl`: 30 canonical test-pair outputs generated from the supplied deterministic expanded dataset.
- `expanded/`: 5 categories, 50 merchants, 200 customers, 100 triggers and canonical test pairs.
- `dataset/`: original challenge seeds and deterministic dataset generator.

## Important
The public URL does not exist until you deploy the service. Do not submit the GitHub URL or a local `localhost` URL. In-memory context is appropriate for the challenge harness as long as the service is not restarted during the test window.
