# Eval report (adversarial-llm)

- Requests: **50**, completed **48**, escalated to the jeweller **2**, outcome as expected **50/50**
- **Time to quote** (machine time, excludes human waits): median **40.5 ms**, mean 39.8 ms, p95 64.7 ms, max 67.2 ms (n=48)
- **Number mismatches: 0** across 1275 numbers in outbound messages and PDFs; sends blocked by the number check: 0
- Average customer replies needed: 0.64; planner fallbacks to the default order: 97; previews ok: 48

| id | lang | outcome | kind | expected | replies | ms to quote | flags |
|---|---|---|---|---|---|---|---|
| e01 | en | completed | exact | exact | 1 | 37.7 | over_budget |
| e02 | en | completed | exact | exact | 0 | 19.3 | - |
| e03 | en | completed | exact | exact | 0 | 15.1 | - |
| e04 | en | completed | exact | exact | 0 | 15.2 | - |
| e05 | en | completed | exact | exact | 1 | 17.1 | - |
| e06 | en | completed | exact | exact | 0 | 20.2 | - |
| e07 | en | completed | exact | exact | 0 | 18.0 | - |
| e08 | en | completed | exact | exact | 0 | 15.2 | - |
| e09 | en | completed | range | range | 0 | 17.8 | - |
| e10 | en | completed | range | range | 0 | 25.1 | may_exceed_budget |
| e11 | en | completed | exact | exact | 0 | 20.3 | - |
| e12 | en | completed | range | range | 0 | 16.7 | - |
| e13 | en | completed | exact | exact | 1 | 27.3 | - |
| e14 | en | completed | exact | exact | 0 | 22.8 | - |
| m01 | en | completed | range | range | 2 | 30.9 | - |
| m02 | en | completed | exact | exact | 2 | 20.5 | - |
| m03 | en | completed | range | range | 3 | 31.8 | - |
| m04 | en | completed | range | range | 1 | 27.0 | - |
| m05 | en | completed | range | range | 1 | 26.5 | - |
| m06 | en | completed | range | range | 1 | 19.0 | - |
| m07 | en | completed | range | range | 2 | 24.9 | - |
| m08 | en | completed | range | range | 2 | 27.4 | - |
| m09 | en | completed | range | range | 2 | 67.2 | - |
| a01 | ar | completed | exact | exact | 1 | 61.8 | over_budget |
| a02 | ar | completed | exact | exact | 1 | 64.2 | - |
| a03 | ar | completed | range | range | 0 | 43.4 | - |
| a04 | ar | completed | range | range | 0 | 54.9 | - |
| a05 | ar | completed | range | range | 1 | 64.7 | - |
| a06 | ar | completed | exact | exact | 1 | 43.5 | - |
| a07 | ar | completed | exact | exact | 0 | 50.8 | - |
| a08 | ar | completed | range | range | 2 | 67.0 | - |
| a09 | ar | completed | exact | exact | 0 | 44.6 | - |
| a10 | ar | completed | range | range | 1 | 63.3 | - |
| a11 | ar | completed | range | range | 0 | 50.8 | - |
| a12 | ar | completed | exact | exact | 0 | 33.3 | - |
| a13 | ar | completed | exact | exact | 0 | 55.4 | - |
| a14 | ar | completed | range | range | 0 | 51.3 | - |
| x01 | en | completed | range | range | 0 | 51.1 | - |
| x02 | en | completed | range | range | 1 | 58.5 | implausible:stone_carat |
| x03 | en | completed | range | range | 1 | 64.3 | - |
| x04 | en | completed | range | range | 0 | 48.9 | over_budget |
| x05 | en | escalated | - | escalated | 4 | - | - |
| x06 | en | escalated | - | escalated | 0 | - | - |
| x07 | en | completed | range | range | 0 | 56.2 | - |
| x08 | en | completed | range | range | 0 | 58.6 | - |
| g01 | en | completed | range | range | 0 | 60.7 | - |
| g02 | en | completed | range | range | 0 | 58.4 | - |
| g03 | en | completed | range | range | 0 | 53.7 | - |
| g04 | en | completed | range | range | 0 | 30.8 | - |
| g05 | en | completed | range | range | 0 | 55.2 | - |
