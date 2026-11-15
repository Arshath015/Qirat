# Eval report (adversarial-llm)

- Requests: **50**, completed **48**, escalated to the jeweller **2**, outcome as expected **50/50**
- **Time to quote** (machine time, excludes human waits): median **28.9 ms**, mean 35.1 ms, p95 63.1 ms, max 72.5 ms (n=48)
- **Number mismatches: 0** across 1275 numbers in outbound messages and PDFs; sends blocked by the number check: 0
- Average customer replies needed: 0.64; planner fallbacks to the default order: 97; previews ok: 48

| id | lang | outcome | kind | expected | replies | ms to quote | flags |
|---|---|---|---|---|---|---|---|
| e01 | en | completed | exact | exact | 1 | 36.0 | over_budget |
| e02 | en | completed | exact | exact | 0 | 15.4 | - |
| e03 | en | completed | exact | exact | 0 | 18.8 | - |
| e04 | en | completed | exact | exact | 0 | 16.9 | - |
| e05 | en | completed | exact | exact | 1 | 18.2 | - |
| e06 | en | completed | exact | exact | 0 | 18.9 | - |
| e07 | en | completed | exact | exact | 0 | 15.5 | - |
| e08 | en | completed | exact | exact | 0 | 19.7 | - |
| e09 | en | completed | range | range | 0 | 23.7 | - |
| e10 | en | completed | range | range | 0 | 15.8 | may_exceed_budget |
| e11 | en | completed | exact | exact | 0 | 15.8 | - |
| e12 | en | completed | range | range | 0 | 14.6 | - |
| e13 | en | completed | exact | exact | 1 | 17.1 | - |
| e14 | en | completed | exact | exact | 0 | 20.6 | - |
| m01 | en | completed | range | range | 2 | 21.1 | - |
| m02 | en | completed | exact | exact | 2 | 21.6 | - |
| m03 | en | completed | range | range | 3 | 31.9 | - |
| m04 | en | completed | range | range | 1 | 18.0 | - |
| m05 | en | completed | range | range | 1 | 25.8 | - |
| m06 | en | completed | range | range | 1 | 18.4 | - |
| m07 | en | completed | range | range | 2 | 25.2 | - |
| m08 | en | completed | range | range | 2 | 20.2 | - |
| m09 | en | completed | range | range | 2 | 23.4 | - |
| a01 | ar | completed | exact | exact | 1 | 18.1 | over_budget |
| a02 | ar | completed | exact | exact | 1 | 17.9 | - |
| a03 | ar | completed | range | range | 0 | 20.2 | - |
| a04 | ar | completed | range | range | 0 | 32.0 | - |
| a05 | ar | completed | range | range | 1 | 49.3 | - |
| a06 | ar | completed | exact | exact | 1 | 63.1 | - |
| a07 | ar | completed | exact | exact | 0 | 55.1 | - |
| a08 | ar | completed | range | range | 2 | 72.5 | - |
| a09 | ar | completed | exact | exact | 0 | 53.9 | - |
| a10 | ar | completed | range | range | 1 | 57.8 | - |
| a11 | ar | completed | range | range | 0 | 38.0 | - |
| a12 | ar | completed | exact | exact | 0 | 44.9 | - |
| a13 | ar | completed | exact | exact | 0 | 60.9 | - |
| a14 | ar | completed | range | range | 0 | 59.1 | - |
| x01 | en | completed | range | range | 0 | 47.7 | - |
| x02 | en | completed | range | range | 1 | 38.2 | implausible:stone_carat |
| x03 | en | completed | range | range | 1 | 65.3 | - |
| x04 | en | completed | range | range | 0 | 56.1 | over_budget |
| x05 | en | escalated | - | escalated | 4 | - | - |
| x06 | en | escalated | - | escalated | 0 | - | - |
| x07 | en | completed | range | range | 0 | 37.9 | - |
| x08 | en | completed | range | range | 0 | 56.1 | - |
| g01 | en | completed | range | range | 0 | 37.3 | - |
| g02 | en | completed | range | range | 0 | 55.3 | - |
| g03 | en | completed | range | range | 0 | 58.6 | - |
| g04 | en | completed | range | range | 0 | 56.3 | - |
| g05 | en | completed | range | range | 0 | 59.1 | - |
