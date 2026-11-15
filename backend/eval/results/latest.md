# Eval report (deterministic)

- Requests: **50**, completed **48**, escalated to the jeweller **2**, outcome as expected **50/50**
- **Time to quote** (machine time, excludes human waits): median **39.3 ms**, mean 37.2 ms, p95 60.8 ms, max 65.3 ms (n=48)
- **Number mismatches: 0** across 1275 numbers in outbound messages and PDFs; sends blocked by the number check: 0
- Average customer replies needed: 0.64; planner fallbacks to the default order: 0; previews ok: 48

| id | lang | outcome | kind | expected | replies | ms to quote | flags |
|---|---|---|---|---|---|---|---|
| e01 | en | completed | exact | exact | 1 | 35.6 | over_budget |
| e02 | en | completed | exact | exact | 0 | 15.6 | - |
| e03 | en | completed | exact | exact | 0 | 20.1 | - |
| e04 | en | completed | exact | exact | 0 | 19.9 | - |
| e05 | en | completed | exact | exact | 1 | 18.3 | - |
| e06 | en | completed | exact | exact | 0 | 17.2 | - |
| e07 | en | completed | exact | exact | 0 | 15.5 | - |
| e08 | en | completed | exact | exact | 0 | 16.1 | - |
| e09 | en | completed | range | range | 0 | 14.9 | - |
| e10 | en | completed | range | range | 0 | 15.6 | may_exceed_budget |
| e11 | en | completed | exact | exact | 0 | 14.8 | - |
| e12 | en | completed | range | range | 0 | 19.8 | - |
| e13 | en | completed | exact | exact | 1 | 21.9 | - |
| e14 | en | completed | exact | exact | 0 | 15.7 | - |
| m01 | en | completed | range | range | 2 | 28.3 | - |
| m02 | en | completed | exact | exact | 2 | 26.1 | - |
| m03 | en | completed | range | range | 3 | 28.9 | - |
| m04 | en | completed | range | range | 1 | 19.7 | - |
| m05 | en | completed | range | range | 1 | 26.9 | - |
| m06 | en | completed | range | range | 1 | 17.6 | - |
| m07 | en | completed | range | range | 2 | 19.8 | - |
| m08 | en | completed | range | range | 2 | 20.9 | - |
| m09 | en | completed | range | range | 2 | 24.4 | - |
| a01 | ar | completed | exact | exact | 1 | 43.4 | over_budget |
| a02 | ar | completed | exact | exact | 1 | 41.7 | - |
| a03 | ar | completed | range | range | 0 | 57.1 | - |
| a04 | ar | completed | range | range | 0 | 54.2 | - |
| a05 | ar | completed | range | range | 1 | 65.3 | - |
| a06 | ar | completed | exact | exact | 1 | 41.6 | - |
| a07 | ar | completed | exact | exact | 0 | 37.5 | - |
| a08 | ar | completed | range | range | 2 | 52.2 | - |
| a09 | ar | completed | exact | exact | 0 | 41.1 | - |
| a10 | ar | completed | range | range | 1 | 62.5 | - |
| a11 | ar | completed | range | range | 0 | 53.7 | - |
| a12 | ar | completed | exact | exact | 0 | 49.3 | - |
| a13 | ar | completed | exact | exact | 0 | 50.2 | - |
| a14 | ar | completed | range | range | 0 | 51.5 | - |
| x01 | en | completed | range | range | 0 | 51.2 | - |
| x02 | en | completed | range | range | 1 | 50.4 | implausible:stone_carat |
| x03 | en | completed | range | range | 1 | 60.8 | - |
| x04 | en | completed | range | range | 0 | 55.6 | over_budget |
| x05 | en | escalated | - | escalated | 4 | - | - |
| x06 | en | escalated | - | escalated | 0 | - | - |
| x07 | en | completed | range | range | 0 | 56.5 | - |
| x08 | en | completed | range | range | 0 | 56.9 | - |
| g01 | en | completed | range | range | 0 | 54.9 | - |
| g02 | en | completed | range | range | 0 | 58.3 | - |
| g03 | en | completed | range | range | 0 | 53.7 | - |
| g04 | en | completed | range | range | 0 | 55.1 | - |
| g05 | en | completed | range | range | 0 | 56.3 | - |
