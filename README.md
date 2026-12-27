# Dellivery NDR Rescue

When a cash-on-delivery parcel fails to deliver (an NDR), most shipments end up going back to the seller (RTO). NDR Rescue contacts the customer right away in their own language and sorts out what went wrong: a new delivery slot, a corrected address, or a switch to online payment. It writes the result back to the courier's TMS exactly once. The NDR desk watches everything from a live ops console and can take over any conversation.

**Live demo:** [dellivery-ndr-rescue-ic3f.onrender.com/console](https://dellivery-ndr-rescue-ic3f.onrender.com/console)
(free Render instance, so the first request after a period of inactivity can take about 50 seconds)

```
NDR feed (poll + webhook) -> AI agent (OpenRouter, rules as safety net) -> WhatsApp-style chat (EN / Hinglish / हिन्दी / தமிழ்)
                                  |-> TMS write-back (idempotent, rate-limited, retried) -> per-shipment timeline
                                  '-> ops console: live list, conversation view, human takeover, metrics, ₹ per rescue
```

| Result | |
|---|---|
| 300 gold conversations, with the TMS injecting 30% 5xx errors and 30% lost responses | **300 / 300 correct outcomes**, 0 double writes ([report](eval/report.md)) |
| Live run against the real TMS sandbox | **30 / 30** correct outcomes, all 4 languages ([report](eval/report_live.md)) |
| Cost per rescued shipment | **₹0.52** (WhatsApp utility-message pricing; the LLM runs on OpenRouter's free models) |
| Tests | 87 pytest cases: TMS faults, idempotency, NLU in 4 languages, end-to-end flows, AI fallback, safety |

More detail: [ARCHITECTURE.md](ARCHITECTURE.md) · [docs/discovery.md](docs/discovery.md) · [docs/walkthrough.md](docs/walkthrough.md) · [eval/report.md](eval/report.md)

---

## Try the demo

1. Open the [ops console](https://dellivery-ndr-rescue-ic3f.onrender.com/console). The deployment runs against an in-process fake TMS, so you don't need any keys.
2. Click **+ Simulate NDR**, pick a failure reason (customer not reachable, address issue, COD not ready, refused), a language and a customer name, then **Start conversation**.
3. Open the conversation, then **Open customer chat ↗** to play the customer. Some things to try:
   - `are you an AI?` or `what can you do?` gets a natural answer from the AI, which then steers back to the delivery.
   - `I was out, come tomorrow evening` → `yes` reads back the slot, then books it in the TMS once.
   - On an address issue: `#12, 1st cross, Jain street, Bangalore - 560066` → `near hdfc atm` → `haan sahi hai`.
   - `kal subah aa jao`, `मैसेज मत भेजो`, `நாளை மாலை`: Hinglish, Hindi and Tamil all work.
   - `give me 20% discount` is declined politely without promising anything. `STOP` sends one confirmation, then the bot stays silent.
4. Back in the console, the right-hand panel shows the shipment, the outcome and the full timeline, including every TMS write.

## How it works

**The AI comes first, and the rules act as the safety net.** Every customer message is sent to an LLM (OpenRouter, `openrouter/free`) with the conversation state and the last few messages. The LLM works out what the customer means and answers general questions naturally. The deterministic multilingual rules take over whenever the AI can't answer: an API error, a rate limit, a timeout, a token-limit cut-off or invalid JSON. So the bot never stalls.

Some things stay under strict control on purpose:

| Concern | How it's handled |
|---|---|
| Privacy | The AI only sees masked text: names, phones, house numbers and pincodes become placeholders. Exact pincodes and house numbers come from the rules. |
| Correct bookings | Every action is read back and needs a YES. Read-backs and confirmations use templated copy, so they match exactly what is written to the TMS. |
| No false promises | Every outgoing message, including AI replies, passes a promise filter: no refunds, discounts or free delivery. |
| Opt-out | `STOP` in any of the 4 languages is always honoured, whatever the AI says. The customer gets one confirmation, then the bot stays silent. |
| Flaky TMS | Rate-limited client, retries with backoff, and an `Idempotency-Key` on every write. A write ledger and a background retrier mean exactly one booking even when responses get lost. |

## What the agent handles

| Customer says | Agent does | TMS |
|---|---|---|
| "parso subah" / "कल शाम" / "நாளை மாலை" / "tomorrow 5pm" | Reads back the date and slot in the customer's language, waits for YES | `reattempt`, once |
| "kal subah" on a Saturday | "No Sunday deliveries, would Monday, 28 Dec, morning work?" | only after YES |
| New address with a pincode like `64101` | Flags the invalid pincode, checks serviceability with the TMS, asks for a landmark | `address`, once |
| "online pay kar sakta hoon?" / "UPI link bhej do" | Confirms the switch, then shares the TMS payment link | `payment-mode` |
| "I never ordered this" | Doesn't argue, confirms the return | `rto` after YES |
| "20% discount do" / "refund first" | Declines without promising anything | none |
| "are you an AI?" / "what can you do?" | Answers naturally (AI), then guides back to the pending step | none |
| Abuse | Apologises once, shares the support contact, stops | none |
| `STOP` / "msg band karo" / "मैसेज मत भेजो" | One confirmation, then silence for good | `opt-out` |
| Silence | One reminder (quiet hours respected), then the desk queue | none |

## Requirements coverage

| Req | What | Where |
|---|---|---|
| **M1** | Discovery note | [docs/discovery.md](docs/discovery.md) |
| **M2** | TMS client: token-bucket rate limit, jittered retries, `Retry-After`, pagination, `Idempotency-Key` on every write, write ledger and background retry | [app/tms/client.py](app/tms/client.py), [app/writeback.py](app/writeback.py) |
| **M3** | Reason-specific opener, language detection with native-script replies, slot filling (window, no Sundays, slots, address, landmark, pincode serviceability, prepaid), read-back confirmation, one reminder, polite close | [app/agent.py](app/agent.py), [app/llm.py](app/llm.py), [app/nlu.py](app/nlu.py), [app/i18n.py](app/i18n.py) |
| **M4** | Write-back (re-attempt, address, prepaid, RTO, opt-out) and a per-shipment timeline | [app/writeback.py](app/writeback.py), `events` table, console timeline |
| **M5** | Ops console: live list and filters, conversation view, take over / hand back, manual idempotent write-back, metrics | `/console`, [app/api/ops.py](app/api/ops.py), [app/metrics.py](app/metrics.py) |
| **M6** | PII masked in LLM prompts and logs, outbound promise filter, STOP → TMS opt-out and suppression | [app/pii.py](app/pii.py), [app/safety.py](app/safety.py) |
| **G1** | Eval harness on the 300 samples, with ₹ cost per rescued shipment | [eval/run_eval.py](eval/run_eval.py) |
| **G2** | Per-brand config: tone, allowed actions, languages | [config/brands.json](config/brands.json), [app/brands.py](app/brands.py) |
| Bonus | Pincode serviceability check before writing; replies in Tamil and Hindi script | `_check_pincode` in [app/agent.py](app/agent.py) |

## Deployment

It runs on **Render** as a free Docker web service, defined in [render.yaml](render.yaml). It's a single container: FastAPI, SQLite and the in-process scheduler for reminders and retries. The free disk is temporary, so demo data resets on each redeploy.

| Env var on Render | Value |
|---|---|
| `OPENROUTER_API_KEY` | secret: enables the AI |
| `TMS_FAKE` | `true`: in-process fake TMS with fault injection (or set `TMS_API_KEY` to use the real sandbox) |
| `EVAL_HOOKS_ENABLED` | `true`: exposes `/api/eval/*` |
| `OPT_OUT_SCOPE` | `shipment`: synthetic NDRs share one phone number |

OpenRouter's free tier allows 50 requests a day without credits. Past that limit, the bot keeps working on the rules alone.

## Run it locally

```bash
python -m venv .venv && . .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                  # add OPENROUTER_API_KEY (optional)
TMS_FAKE=true EVAL_HOOKS_ENABLED=true uvicorn app.main:app --reload   # http://localhost:8000/console
```

Or with Docker:
```bash
docker build -t ndr-rescue .
docker run -p 8000:8000 -e TMS_FAKE=true -e EVAL_HOOKS_ENABLED=true -e OPENROUTER_API_KEY=... ndr-rescue
```

Tests and eval:
```bash
pytest                                                   # unit, flow, safety and harness tests (no network)
python -m eval.run_eval --fail-rate 0.3 --lost-rate 0.3  # 300 gold conversations -> eval/report.md
python -m eval.run_eval --live https://<app> --tms-key tms_... --limit 20   # deployed app + real sandbox
```

## Eval hooks (exact contract)

These are enabled only when `EVAL_HOOKS_ENABLED=true`.

```bash
# start: reads the NDR from the TMS with the caller's key, sends the opener
curl -X POST $APP/api/eval/conversations -H 'content-type: application/json' \
     -d '{"awb":"DLV0526100000","tms_api_key":"tms_..."}'
# -> {"conversation_id":"c_...","messages":[{"text":"Hi Kavya, this is Wakefit delivery support..."}]}

# one customer message; returns after the agent has finished acting, including any TMS write-back
curl -X POST $APP/api/eval/conversations/c_.../messages -H 'content-type: application/json' \
     -d '{"text":"Main ghar pe nahi tha, parso subah theek hai"}'
```

## Configuration

All configuration is through env vars; see [.env.example](.env.example).

| Var | Default | Meaning |
|---|---|---|
| `OPENROUTER_API_KEY`, `LLM_MODEL` | off, `openrouter/free` | The AI-first conversation layer. Without a key, the bot runs on the rules alone |
| `LLM_MAX_TOKENS`, `LLM_TIMEOUT_S` | 1500, 20 | Limits per AI call; hitting them hands the message to the rules |
| `TMS_FAKE` / `TMS_API_KEY` | `false` / – | Fake in-process TMS, or the default tenant for the real sandbox |
| `EVAL_HOOKS_ENABLED` | `false` | Expose `/api/eval/*` |
| `OPT_OUT_SCOPE` | `customer` | `customer` = phone-level suppression (production); `shipment` for the sandbox |
| `REMINDER_AFTER_S` / `HANDOFF_AFTER_S` | 3600 / 3600 | One reminder after silence, then hand-off to the desk (respecting `QUIET_HOURS=21-8` IST) |
| `OPS_TOKEN` | – | Protects the ops API and console |

## Project layout

```
app/
  main.py            FastAPI app and background loops (scheduler, poller, webhook registration)
  agent.py           conversation orchestrator / state machine
  llm.py             AI-first understanding and replies (OpenRouter), masked text only
  nlu.py             deterministic multilingual rules (EN, Hinglish, HI, TA): safety net and exact values
  i18n.py            templated customer copy in 4 languages / native scripts
  writeback.py       idempotent write-back and ledger
  tms/client.py      hardened TMS client         tms/fake.py  fake TMS with fault injection
  pii.py safety.py   masking, log filter, outbound promise filter
  api/               eval hooks, customer chat, ops API, TMS webhook
  static/            ops console and WhatsApp-style chat (vanilla JS)
config/brands.json   per-brand tone, actions, languages
eval/                eval harness (offline fault-injected or --live) and reports
tests/               pytest suite
```

## Known limitations and next steps

- The web chat stands in for WhatsApp. A BSP adapter (opener and reminder templates) is the next integration.
- There's no voice fallback yet. If the customer doesn't reply, the conversation goes to the desk queue after one reminder.
- The bot reschedules at most once per NDR, by design. Later changes go to the desk.
- Everything runs as a single process on SQLite. See [ARCHITECTURE.md](ARCHITECTURE.md#scaling-path-beyond-the-pilot) for the Postgres and worker setup needed to scale.
