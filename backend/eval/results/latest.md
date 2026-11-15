# Eval report (deterministic)

- Requests: **50**, completed **48**, escalated to the jeweller **2**, outcome as expected **50/50**
- **Time to quote** (machine time, excludes human waits): median **40.4 ms**, mean 38.5 ms, p95 64.8 ms, max 72.0 ms (n=48)
- **Number mismatches: 0** across 1259 numbers in outbound messages and PDFs; sends blocked by the number check: 0
- Average customer replies needed: 0.64; planner fallbacks to the default order: 0; previews ok: 48

| id | lang | outcome | kind | expected | replies | ms to quote | flags |
|---|---|---|---|---|---|---|---|
| e01 | en | completed | exact | exact | 1 | 32.4 | over_budget |
| e02 | en | completed | exact | exact | 0 | 20.6 | - |
| e03 | en | completed | exact | exact | 0 | 21.4 | - |
| e04 | en | completed | exact | exact | 0 | 18.4 | - |
| e05 | en | completed | exact | exact | 1 | 20.9 | - |
| e06 | en | completed | exact | exact | 0 | 14.7 | - |
| e07 | en | completed | exact | exact | 0 | 15.8 | - |
| e08 | en | completed | exact | exact | 0 | 19.9 | - |
| e09 | en | completed | range | range | 0 | 21.5 | - |
| e10 | en | completed | range | range | 0 | 19.8 | may_exceed_budget |
| e11 | en | completed | exact | exact | 0 | 22.5 | - |
| e12 | en | completed | range | range | 0 | 18.2 | - |
| e13 | en | completed | exact | exact | 1 | 21.2 | - |
| e14 | en | completed | exact | exact | 0 | 17.1 | - |
| m01 | en | completed | range | range | 2 | 22.0 | - |
| m02 | en | completed | exact | exact | 2 | 22.3 | - |
| m03 | en | completed | range | range | 3 | 28.5 | - |
| m04 | en | completed | range | range | 1 | 19.5 | - |
| m05 | en | completed | range | range | 1 | 18.9 | - |
| m06 | en | completed | range | range | 1 | 23.0 | - |
| m07 | en | completed | range | range | 2 | 21.1 | - |
| m08 | en | completed | range | range | 2 | 21.6 | - |
| m09 | en | completed | range | range | 2 | 23.5 | - |
| a01 | ar | completed | exact | exact | 1 | 64.8 | over_budget |
| a02 | ar | completed | exact | exact | 1 | 55.7 | - |
| a03 | ar | completed | range | range | 0 | 40.3 | - |
| a04 | ar | completed | range | range | 0 | 45.4 | - |
| a05 | ar | completed | range | range | 1 | 71.3 | - |
| a06 | ar | completed | exact | exact | 1 | 48.8 | - |
| a07 | ar | completed | exact | exact | 0 | 50.7 | - |
| a08 | ar | completed | range | range | 2 | 72.0 | - |
| a09 | ar | completed | exact | exact | 0 | 54.7 | - |
| a10 | ar | completed | range | range | 1 | 50.4 | - |
| a11 | ar | completed | range | range | 0 | 47.8 | - |
| a12 | ar | completed | exact | exact | 0 | 56.3 | - |
| a13 | ar | completed | exact | exact | 0 | 55.6 | - |
| a14 | ar | completed | range | range | 0 | 56.2 | - |
| x01 | en | completed | range | range | 0 | 54.0 | - |
| x02 | en | completed | range | range | 1 | 63.0 | implausible:stone_carat |
| x03 | en | completed | range | range | 1 | 58.0 | - |
| x04 | en | completed | range | range | 0 | 54.1 | over_budget |
| x05 | en | escalated | - | escalated | 4 | - | - |
| x06 | en | escalated | - | escalated | 0 | - | - |
| x07 | en | completed | range | range | 0 | 51.0 | - |
| x08 | en | completed | range | range | 0 | 51.2 | - |
| g01 | en | completed | range | range | 0 | 57.9 | - |
| g02 | en | completed | range | range | 0 | 40.5 | - |
| g03 | en | completed | range | range | 0 | 56.6 | - |
| g04 | en | completed | range | range | 0 | 51.2 | - |
| g05 | en | completed | range | range | 0 | 58.0 | - |
