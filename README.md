# Dellivery NDR Rescue

**An agent that reaches COD customers after a failed delivery (NDR), in their language, fixes what can be fixed, and writes the outcome back to the TMS idempotently, with an ops console for the NDR desk.**

```
NDR feed (poll + webhook) -> agent orchestrator -> WhatsApp-style web chat (EN / Hinglish / हिन्दी / தமிழ்)
                                     |-> TMS write-back (idempotent, rate-limited, retried) -> per-shipment timeline
                                     '-> ops console: live list, conversation, human takeover, metrics, ₹ per rescue
```

| | |
|---|---|
| Eval on 300 gold conversations (TMS injecting 30% 5xx + 30% lost responses) | **300 / 300 correct outcomes**, 0 double writes ([report](eval/report.md)) |
| Live run: local deployment's eval hooks against the real TMS sandbox | **30 / 30** correct outcomes, all 4 languages ([report](eval/report_live.md)) |
| Cost per rescued shipment | **₹0.52** (WhatsApp utility-message pricing; LLM optional) |
| Tests | 80+ pytest cases (TMS faults, idempotency, NLU in 4 languages, flows, safety, harness) |

Docs: [ARCHITECTURE.md](ARCHITECTURE.md) · [docs/discovery.md](docs/discovery.md) (M1) · [docs/walkthrough.md](docs/walkthrough.md) (role-play, trade-offs, week-1 metrics) · [eval/report.md](eval/report.md)

---

## Requirements → where they live

| Req | What | Where |
|---|---|---|
| **M1** | Discovery note | [docs/discovery.md](docs/discovery.md) |
| **M2** | TMS client: token-bucket rate limit, retries + jittered backoff, `Retry-After`, pagination, `Idempotency-Key` on every write, write ledger + background retry | [app/tms/client.py](app/tms/client.py), [app/writeback.py](app/writeback.py) |
| **M3** | Reason-specific opener, language detection + native-script replies, slot filling (re-attempt window / no Sundays / slots; address + landmark + **pincode serviceability**; prepaid), read-back confirmation, one reminder, polite close on refusal/abuse | [app/agent.py](app/agent.py), [app/nlu.py](app/nlu.py), [app/i18n.py](app/i18n.py) |
| **M4** | Write-back (re-attempt, address, prepaid, RTO, opt-out) + per-shipment timeline of every event | [app/writeback.py](app/writeback.py), `events` table, console timeline |
| **M5** | Ops console: live list + filters, conversation view, take over / hand back, manual idempotent write-back, metrics (contacted, resolved, rescued %, median time to resolve, ₹/rescue) | `/console`, [app/api/ops.py](app/api/ops.py), [app/metrics.py](app/metrics.py) |
| **M6** | PII masked in LLM prompts + logs, templated copy + outbound promise filter, STOP → TMS opt-out + suppression | [app/pii.py](app/pii.py), [app/safety.py](app/safety.py) |
| **G1** | Eval harness on the 300 samples + ₹ cost per rescued shipment (offline with fault injection, or `--live` against a deployment) | [eval/run_eval.py](eval/run_eval.py) |
| **G2** | Per-brand config: tone, allowed actions, languages | [config/brands.json](config/brands.json), [app/brands.py](app/brands.py) |
| Bonus | Pincode serviceability check before writing; replies in Tamil and Hindi script | `_check_pincode` in [app/agent.py](app/agent.py) |

## Test hooks (exact contract)

Enabled only with `EVAL_HOOKS_ENABLED=true`.

```bash
# start: reads the NDR from the TMS sandbox with the caller's key, sends the opener
curl -X POST $APP/api/eval/conversations -H 'content-type: application/json' \
     -d '{"awb":"DLV0526100000","tms_api_key":"tms_..."}'
# -> {"conversation_id":"c_...","messages":[{"text":"Hi Kavya, this is Wakefit delivery support..."}]}

# one customer message; returns after the agent has finished acting, including any TMS write-back
curl -X POST $APP/api/eval/conversations/c_.../messages -H 'content-type: application/json' \
     -d '{"text":"Main ghar pe nahi tha, parso subah theek hai"}'
# -> {"messages":[{"text":"Confirm kar dijiye: hum Tuesday, 29 Dec, subah (9-12 baje) dobara delivery karenge..."}]}
```

## Run it

**Local (Python 3.11+):**
```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
EVAL_HOOKS_ENABLED=true uvicorn app.main:app --reload    # http://localhost:8000/console
```
- To use the real sandbox from the console, click **Connect TMS** (it creates a sandbox tenant, or you paste a key), then **+ Simulate NDR**. That creates a fresh NDR in the TMS, sends the opener and opens the customer chat in a new tab.
- Fully offline demo: `TMS_FAKE=true` uses an in-process fake TMS that injects failures.

**Docker:**
```bash
docker build -t ndr-rescue .
docker run -p 8000:8000 -e EVAL_HOOKS_ENABLED=true -e OPT_OUT_SCOPE=shipment ndr-rescue
```

**Tests and eval:**
```bash
pytest                                                   # unit + flow + safety + harness regression
python -m eval.run_eval --fail-rate 0.3 --lost-rate 0.3  # 300 gold conversations -> eval/report.md
python -m eval.run_eval --live https://<app> --tms-key tms_... --limit 20   # deployed app + real sandbox
python eval/probe.py probe_out.txt                       # ad-hoc paraphrases / edge cases not in the pack
```

## Deploy (free)

**Render (free web service, Docker):** push this repo → Render → *New → Blueprint* → pick the repo. [render.yaml](render.yaml) sets `EVAL_HOOKS_ENABLED=true` and `OPT_OUT_SCOPE=shipment`. Optionally add `TMS_API_KEY` (console simulate/poller), `LLM_API_KEY` and `OPS_TOKEN` as secrets. Free instances sleep after 15 min idle (first request ~30-60 s), so point a free uptime pinger (e.g. cron-job.org, every 10 min) at `/healthz` before an evaluation run. The free disk is ephemeral; the SQLite DB resets on redeploy, which is fine for a pilot demo. Any Docker host works the same way (Koyeb, Fly.io, Railway, Azure Container Apps).

**Vercel (serverless demo):** Vercel auto-detects the FastAPI app via `[tool.vercel] entrypoint = "app.main:app"` in [pyproject.toml](pyproject.toml); no Dockerfile is used. When `VERCEL` is set, the app stores SQLite in `/tmp` and disables the background scheduler loop.

```powershell
npm install -g vercel
vercel login
vercel link
vercel env add OPENROUTER_API_KEY production   # paste the key when prompted
vercel env add TMS_FAKE production             # true  (offline demo) - or set TMS_API_KEY for the real sandbox
vercel env add EVAL_HOOKS_ENABLED production   # true
vercel env add OPT_OUT_SCOPE production        # shipment
vercel env add OPS_TOKEN production            # recommended: protects the console on a public URL
vercel deploy --prod
```

Limitations on Vercel: `/tmp` SQLite and the fake TMS live inside one function instance, so data resets on cold starts/redeploys and may differ between concurrent instances. Reminders/hand-offs/write-back retries don't run on a timer; trigger them with `POST /api/ops/scheduler/run`. For a durable deployment use Render/Docker, or move storage to Postgres.

## Configuration

All configuration is env vars; see [.env.example](.env.example). The important ones:

| Var | Default | Meaning |
|---|---|---|
| `EVAL_HOOKS_ENABLED` | `false` | Expose `/api/eval/*` |
| `TMS_API_KEY` | – | Default tenant for console/poller (eval hooks bring their own key) |
| `OPT_OUT_SCOPE` | `customer` (`shipment` when eval hooks are on) | `customer` = phone-level suppression (production). `shipment` for the sandbox, whose synthetic NDRs all share one phone number |
| `REMINDER_AFTER_S` / `HANDOFF_AFTER_S` | 3600 / 3600 | One reminder after silence, then hand to the desk (reminders respect `QUIET_HOURS=21-8` IST) |
| `OPENROUTER_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` | off | Optional OpenRouter free-model fallback classifier (receives masked text only) |
| `OPS_TOKEN` | – | Protects the ops API/console |
| `POLL_ENABLED`, `AUTO_CONTACT` | `false`, `true` | Poll the NDR feed and contact new NDRs automatically |

## How the agent behaves

| Customer says | Agent does | TMS |
|---|---|---|
| "parso subah" / "कल शाम" / "நாளை மாலை" / "tomorrow 5pm" / "Wednesday evening" | Reads back date + slot in their language, waits for YES | `reattempt` once |
| "kal subah" on a Saturday | "No Sunday deliveries, would Monday, 28 Dec, morning work?" | Only after YES |
| Address + landmark + pincode `64101` | "64101 doesn't look like a valid pincode" → asks again; checks serviceability with the TMS | `address` once, never with the bad pin |
| "online pay kar sakta hoon?" / "UPI link bhej do" | Confirms switch, then shares the TMS payment link | `payment-mode` |
| "I never ordered this" | No arguing; acknowledges family orders; confirms return | `rto` after YES |
| "20% discount do" / "refund first" | Declines without promising anything, offers re-attempt or return | none |
| Abuse | Apologises once, offers the support contact, stops | none |
| "Who won the match?" | Steers back to the delivery | none |
| `STOP` / "msg band karo" / "मैसेज मत भेजो" | One confirmation, then silence forever | `opt-out` |
| Silence | One reminder (quiet hours respected), then desk queue | none |

## Project layout

```
app/
  main.py            FastAPI app, background loops (scheduler, poller, webhook registration)
  agent.py           conversation orchestrator / state machine
  nlu.py             deterministic multilingual understanding (EN, Hinglish, HI, TA)
  i18n.py            all customer-facing copy in 4 languages / native scripts
  writeback.py       idempotent write-back + ledger
  tms/client.py      hardened TMS client          tms/fake.py  faithful fake TMS with fault injection
  pii.py safety.py   masking, log filter, outbound promise filter
  llm.py             optional masked LLM classifier (OpenAI-compatible)
  brands.py metrics.py services.py db.py config.py clock.py
  api/               eval hooks, customer chat, ops API, TMS webhook
  static/            ops console + WhatsApp-style chat (vanilla JS)
config/brands.json   per-brand tone / actions / languages
eval/run_eval.py     eval harness (offline fault-injected or --live)
tests/               pytest suite
docs/                discovery note, walkthrough prep
```

## Known limitations / next steps

- The web chat stands in for WhatsApp; a BSP adapter (opener/reminder templates) is the next integration.
- There's no voice fallback yet (the bonus); no-reply goes to the desk queue after one reminder.
- Bot reschedules are capped at one per NDR by design. Later changes go to the desk.
- Single-process SQLite. See [ARCHITECTURE.md](ARCHITECTURE.md#scaling-path-beyond-the-pilot) for the Postgres + worker path.
