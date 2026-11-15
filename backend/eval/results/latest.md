# Eval report (deterministic)

- Requests: **50**, completed **48**, escalated to the jeweller **2**, outcome as expected **50/50**
- **Time to quote** (machine time, excludes human waits): median **33.9 ms**, mean 36.2 ms, p95 61.9 ms, max 66.0 ms (n=48)
- **Number mismatches: 0** across 1275 numbers in outbound messages and PDFs; sends blocked by the number check: 0
- Average customer replies needed: 0.64; planner fallbacks to the default order: 0; previews ok: 48

| id | lang | outcome | kind | expected | replies | ms to quote | flags |
|---|---|---|---|---|---|---|---|
| e01 | en | completed | exact | exact | 1 | 36.1 | over_budget |
| e02 | en | completed | exact | exact | 0 | 15.4 | - |
| e03 | en | completed | exact | exact | 0 | 15.0 | - |
| e04 | en | completed | exact | exact | 0 | 15.2 | - |
| e05 | en | completed | exact | exact | 1 | 16.8 | - |
| e06 | en | completed | exact | exact | 0 | 14.3 | - |
| e07 | en | completed | exact | exact | 0 | 15.8 | - |
| e08 | en | completed | exact | exact | 0 | 20.0 | - |
| e09 | en | completed | range | range | 0 | 15.1 | - |
| e10 | en | completed | range | range | 0 | 14.6 | may_exceed_budget |
| e11 | en | completed | exact | exact | 0 | 15.7 | - |
| e12 | en | completed | range | range | 0 | 14.5 | - |
| e13 | en | completed | exact | exact | 1 | 25.0 | - |
| e14 | en | completed | exact | exact | 0 | 16.9 | - |
| m01 | en | completed | range | range | 2 | 30.6 | - |
| m02 | en | completed | exact | exact | 2 | 31.1 | - |
| m03 | en | completed | range | range | 3 | 23.2 | - |
| m04 | en | completed | range | range | 1 | 19.8 | - |
| m05 | en | completed | range | range | 1 | 21.4 | - |
| m06 | en | completed | range | range | 1 | 23.0 | - |
| m07 | en | completed | range | range | 2 | 21.3 | - |
| m08 | en | completed | range | range | 2 | 23.8 | - |
| m09 | en | completed | range | range | 2 | 25.8 | - |
| a01 | ar | completed | exact | exact | 1 | 25.2 | over_budget |
| a02 | ar | completed | exact | exact | 1 | 32.6 | - |
| a03 | ar | completed | range | range | 0 | 58.8 | - |
| a04 | ar | completed | range | range | 0 | 56.3 | - |
| a05 | ar | completed | range | range | 1 | 61.9 | - |
| a06 | ar | completed | exact | exact | 1 | 66.0 | - |
| a07 | ar | completed | exact | exact | 0 | 35.2 | - |
| a08 | ar | completed | range | range | 2 | 56.2 | - |
| a09 | ar | completed | exact | exact | 0 | 51.7 | - |
| a10 | ar | completed | range | range | 1 | 55.0 | - |
| a11 | ar | completed | range | range | 0 | 41.1 | - |
| a12 | ar | completed | exact | exact | 0 | 52.7 | - |
| a13 | ar | completed | exact | exact | 0 | 53.6 | - |
| a14 | ar | completed | range | range | 0 | 56.4 | - |
| x01 | en | completed | range | range | 0 | 43.5 | - |
| x02 | en | completed | range | range | 1 | 64.9 | implausible:stone_carat |
| x03 | en | completed | range | range | 1 | 56.4 | - |
| x04 | en | completed | range | range | 0 | 49.0 | over_budget |
| x05 | en | escalated | - | escalated | 4 | - | - |
| x06 | en | escalated | - | escalated | 0 | - | - |
| x07 | en | completed | range | range | 0 | 40.4 | - |
| x08 | en | completed | range | range | 0 | 50.1 | - |
| g01 | en | completed | range | range | 0 | 44.7 | - |
| g02 | en | completed | range | range | 0 | 54.6 | - |
| g03 | en | completed | range | range | 0 | 53.3 | - |
| g04 | en | completed | range | range | 0 | 51.8 | - |
| g05 | en | completed | range | range | 0 | 55.7 | - |
