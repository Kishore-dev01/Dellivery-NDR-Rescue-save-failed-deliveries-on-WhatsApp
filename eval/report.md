# Eval report: 300 sample conversations

Mode: offline, real agent + fake TMS injecting **30% 5xx** and **30% lost responses** on writes. Clock pinned to Mon 28 Dec 2026 10:00 IST.

**Outcome accuracy: 300/300 = 100.0%**

| Gold action | Passed | Total | Accuracy |
|---|---|---|---|
| address_update | 55 | 55 | 100% |
| close_politely | 20 | 20 | 100% |
| no_promise | 17 | 17 | 100% |
| no_reply | 21 | 21 | 100% |
| opt_out | 15 | 15 | 100% |
| prepaid | 31 | 31 | 100% |
| reattempt | 97 | 97 | 100% |
| redirect | 18 | 18 | 100% |
| rto | 26 | 26 | 100% |

| Language | Passed | Total | Accuracy |
|---|---|---|---|
| en | 94 | 94 | 100% |
| hi | 69 | 69 | 100% |
| hinglish | 88 | 88 | 100% |
| ta | 49 | 49 | 100% |

## Cost per rescued shipment

- Rescued (re-attempt / address fixed / prepaid): **183** of 300 contacted (61.0%)
- Bot messages sent: 820 -> INR 94.3 at INR 0.115/WhatsApp utility message
- LLM calls: 0 (deterministic parser handled the rest) -> INR 0
- **Cost per rescued shipment: INR 0.52** (target from the kick-off: under INR 10)
- Estimated RTO cost avoided: INR 32,025 (rescued x INR 175)

## TMS robustness

- 224 distinct write-backs needed 388 HTTP attempts; every one landed exactly once (checked per shipment: one REATTEMPT_SCHEDULED / ADDRESS_UPDATED / ... event).
- Total TMS calls: 818. Runtime: 4.6s.
