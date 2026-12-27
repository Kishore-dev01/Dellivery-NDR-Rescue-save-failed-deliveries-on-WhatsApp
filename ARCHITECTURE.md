# Architecture

```mermaid
flowchart LR
  subgraph TMS["Dellivery TMS (sandbox)"]
    FEED["GET /v1/ndr (paginated)"]
    WH["webhook ndr.created"]
    W["POST reattempt / address / payment-mode / rto / opt-out"]
    PIN["GET /v1/pincodes/{pin}"]
  end
  subgraph APP["NDR Rescue (FastAPI, single container)"]
    ING["Ingestion: poller + webhook, dedupe by ndr_id"]
    ORCH["Agent orchestrator (state machine)"]
    NLU["Deterministic multilingual NLU (EN / Hinglish / HI / TA)"]
    LLM["LLM-first understanding (OpenRouter, masked text only)"]
    COPY["Templated copy (4 languages) + outbound promise filter"]
    WB["Write-back service: idempotency keys + ledger"]
    CLI["TMS client: token bucket, retries, Retry-After, pagination"]
    SCH["Scheduler: 1 reminder -> hand-off, pending-write retrier"]
    DB[("SQLite: ndrs, conversations, messages, events, tms_writes, optouts")]
  end
  CUST["Customer: WhatsApp-style web chat"]
  OPS["NDR desk: ops console"]
  EVAL["Eval hooks /api/eval/*"]

  FEED --> ING
  WH --> ING
  ING --> ORCH
  EVAL --> ORCH
  CUST <--> ORCH
  ORCH --> LLM
  ORCH -. "AI unavailable" .-> NLU
  ORCH --> COPY
  ORCH --> WB --> CLI --> W
  ORCH --> CLI --> PIN
  SCH --> ORCH
  SCH --> WB
  ORCH --> DB
  WB --> DB
  OPS <--> DB
  OPS --> WB
```

## Request path (one customer message)

1. `POST /api/eval/conversations/{id}/messages` (or the web chat) → `agent.handle_customer_message`, serialised per conversation by an asyncio lock.
2. `nlu.parse` extracts language, opt-out, abuse, discount/refund bait, refusal, prepaid, day/slot (relative days, weekdays, dates, "5 baje", negation), and address parts (line1, landmark, pincode, malformed pincode).
3. **AI first:** when an LLM is configured, the *masked* message, the conversation state and the last 6 (masked) messages go to the LLM, which returns the intent, day/slot and a reply. The AI's intent replaces the rules' intent. Exact pincodes and house numbers still come from step 2 (the AI only sees them masked), and STOP from the rules is always honoured. The rules take over for the whole message if the AI fails: API error, rate limit (429), timeout, token-limit cut-off or invalid JSON.
4. Priority order: **STOP > human takeover > abuse > ask-for-human > promise bait > general question / small talk > action**. General questions and clarifications get the AI's reply (name placeholder restored, promise filter applied, rejected if it still contains a masked value). Everything that changes the shipment uses templated copy, so the confirmation matches exactly what is written to the TMS.
5. Slot filling: collect the missing pieces, validate locally (window, Sunday, slot already passed, pincode format, TMS serviceability), then **read back and ask for YES**.
6. On YES → `writeback.execute` → TMS write with `Idempotency-Key: ndr-rescue:{awb}:{ndr_id}:{action}` → the outcome is recorded → the confirmation is sent in the customer's language and script.
7. The HTTP response returns only after the write-back finished (eval contract).

## Conversation state machine

```
awaiting_customer --reply--> in_progress --complete--> awaiting_confirmation --YES--> resolved (rescued | rto)
        |                       |   ^                         |  \--"no"/change--> in_progress
        | 1 reminder, silence    |   '------ correction --------'
        v                       v
     needs_ops  <---- human asked / 3 bad pincodes / write rejected / repeated off-topic
any state --STOP--> opted_out (terminal, silent)      any state --abuse--> closed (polite, no write-back)
awaiting_confirmation --YES but TMS down--> writeback_pending --background retry, same key--> resolved
```
A human takeover (`mode=human`) silences the bot in any state. Late replies re-open `needs_ops(no_reply)` conversations.

## TMS integration (M2)

| Concern | Implementation |
|---|---|
| Rate limit (30/min/key) | Async token bucket per API key (default 28/min, burst 5). On 429 the whole key is paused for `Retry-After`. |
| Flakiness | Retries on 5xx, timeouts and connection errors with jittered exponential backoff (0.5s → 8s cap, 6 retries). 4xx is never retried; it becomes a customer-facing correction (e.g. `SUNDAY`, `NOT_SERVICEABLE`). |
| Pagination | `iter_ndr_pages` follows `next_page` until null and dedupes by `ndr_id` (pages can shift while reading). |
| Idempotent writes | Writes without a key are refused by the client. The key is deterministic per (AWB, NDR, action), so the in-request retry loop, the background retrier and a second conversation all reuse it. The sandbox scopes keys per tenant, not per AWB (verified by probing), so the AWB is part of the key. |
| Lost responses | Retry with the same key → TMS replays the stored response (`idempotent-replay: true`) → exactly one timeline event. Covered by tests and the eval harness at 30% loss. |
| TMS down for longer than the retry budget | The ledger row stays `pending`, the conversation moves to `writeback_pending` ("we're confirming with the courier system"), and the scheduler retries with the same key and payload, then sends the confirmation. |
| One bot reschedule per NDR | A second conversation for the same NDR replays the existing booking instead of rebooking. Further changes go to the desk. |
| Opt-out check | Before the opener: local suppression list, plus the shipment's `opted_out` flag in the TMS. |

## Data model (SQLite)

- `ndrs` raw NDR payload (PII stays in our DB only), keyed by tenant + ndr_id.
- `conversations` state, stage, draft (slot-filling), outcome, timers, mode (bot/human), customer token.
- `messages` every inbound/outbound message, with sender (customer/bot/agent).
- `events` **per-shipment timeline** (M4): NDR_RECEIVED, CUSTOMER_CONTACTED, CUSTOMER_MESSAGE (intents only, no text), PINCODE_CHECKED/REJECTED, CONFIRMATION_REQUESTED, CUSTOMER_CONFIRMED, TMS_WRITE_REQUESTED / SUCCEEDED (attempts, replay flag) / DEFERRED / REJECTED, OUTCOME_RECORDED, REMINDER_SENT, HANDED_TO_OPS, HUMAN_TAKEOVER, OPTED_OUT, CLOSED_POLITELY, LLM_UNDERSTOOD / LLM_FALLBACK_TO_RULES... The console merges this with the TMS's own timeline.
- `tms_writes` write ledger: idempotency key, payload, status, attempts.
- `optouts` suppression list (per tenant; `awb:` and hashed `phone:` keys).
- `llm_usage` tokens and ₹ cost per call, feeding cost per rescued shipment.

Tenancy: every TMS API key is a tenant (`t_` + sha256 prefix). The eval hooks bring their own key per conversation, so each automated test is isolated.

## Safety (M6)

- **PII**: `pii.mask_text` strips phones, emails, house/flat numbers, pincodes, long numbers and the customer's name before any LLM call. A logging filter masks phones and pincodes in every log record. Timeline events store intents, not message text. The console shows phone numbers masked (`******1521`).
- **No false promises**: all bot copy is templated and reviewed, and declines avoid the trigger words entirely ("I can't change the price or add anything extra"). `safety.find_promises` guards every outbound bot message, and desk messages need an explicit "approved" override.
- **STOP**: detected in EN/Hinglish/HI/TA (bare `STOP`, "stop messaging", "msg band karo", "मैसेज मत भेजो", "மெசேஜ் அனுப்ப வேண்டாம்"). The customer is suppressed locally first (works even if the TMS is down), then the TMS opt-out endpoint is called idempotently. Exactly one confirmation, then silence, including on new conversations.
- The eval hooks are off unless `EVAL_HOOKS_ENABLED=true`. The ops API supports `OPS_TOKEN`, and customer chat links carry a per-conversation secret.

## Multilingual approach

Language is detected per message: script first (Tamil / Devanagari), then Hinglish markers for Roman script. The reply language follows the customer's latest message. Signal-free messages ("STOP", "641012", "ok") keep the current language. The opener uses the NDR's `preferred_language`, or else infers from the city (Tamil Nadu → Tamil, Hindi belt → Hinglish), or else English. Dates and slots are localised (`செவ்வாய், 29 டிசம்பர்`, `सुबह (9-12 बजे)`).

## Why AI first, rules as the safety net

The AI understands free-form, mixed-language messages and answers general questions naturally, instead of replying "I can only help with your delivery". The rules stay in charge of what must be exact or compliant: absolute dates, pincodes and house numbers (never sent to the AI unmasked), STOP, and the templated read-back/confirmation of every TMS write. If the AI is unavailable (for example the OpenRouter free tier's daily limit), every message is still handled by the rules (300/300 on the gold set). With OpenRouter, reasoning is disabled per request (`reasoning.enabled=false`) because `openrouter/free` often routes to reasoning models that otherwise use the whole token budget on hidden thinking.

## Deployment

The live demo runs on Render ([render.yaml](render.yaml)) as a single free Docker web service: FastAPI behind uvicorn, SQLite on local disk, and the in-process scheduler, with `TMS_FAKE=true` so anyone can simulate NDRs without a TMS key. A long-lived single process suits this design. The asyncio locks per conversation, the token bucket, the background retrier and the fake TMS all live in memory, so every request has to reach the same instance. Free instances sleep after about 15 minutes idle, and the disk resets on redeploy, which is fine for a pilot demo.

## Scaling path (beyond the pilot)

The current shape is a single container: SQLite plus an in-process scheduler. That's right for a 5-day pilot on a free-tier host. To scale to 2,000 brands:
1. Postgres (the schema ports 1:1) and the ledger with a unique index on the idempotency key.
2. The scheduler, poller and pending-write retrier move to a worker with a queue (e.g. Redis/SQS). Per-key rate limiting moves to Redis.
3. A real WhatsApp BSP adapter (templates for the opener and reminder, free-form within the 24h window). The web chat stays for testing.
4. OpenTelemetry traces per conversation, and alerts on `writeback_pending` age, 429 rate and double-write guardrails.
