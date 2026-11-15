# Eval report (adversarial-llm)

- Requests: **50**, completed **48**, escalated to the jeweller **2**, outcome as expected **50/50**
- **Time to quote** (machine time, excludes human waits): median **48.5 ms**, mean 40.7 ms, p95 67.1 ms, max 77.8 ms (n=48)
- **Number mismatches: 0** across 1259 numbers in outbound messages and PDFs; sends blocked by the number check: 0
- Average customer replies needed: 0.64; planner fallbacks to the default order: 97; previews ok: 48

| id | lang | outcome | kind | expected | replies | ms to quote | flags |
|---|---|---|---|---|---|---|---|
| e01 | en | completed | exact | exact | 1 | 33.2 | over_budget |
| e02 | en | completed | exact | exact | 0 | 17.3 | - |
| e03 | en | completed | exact | exact | 0 | 20.1 | - |
| e04 | en | completed | exact | exact | 0 | 20.5 | - |
| e05 | en | completed | exact | exact | 1 | 20.5 | - |
| e06 | en | completed | exact | exact | 0 | 18.8 | - |
| e07 | en | completed | exact | exact | 0 | 19.3 | - |
| e08 | en | completed | exact | exact | 0 | 17.1 | - |
| e09 | en | completed | range | range | 0 | 16.9 | - |
| e10 | en | completed | range | range | 0 | 16.4 | may_exceed_budget |
| e11 | en | completed | exact | exact | 0 | 17.2 | - |
| e12 | en | completed | range | range | 0 | 18.9 | - |
| e13 | en | completed | exact | exact | 1 | 18.6 | - |
| e14 | en | completed | exact | exact | 0 | 17.5 | - |
| m01 | en | completed | range | range | 2 | 24.3 | - |
| m02 | en | completed | exact | exact | 2 | 21.8 | - |
| m03 | en | completed | range | range | 3 | 22.9 | - |
| m04 | en | completed | range | range | 1 | 18.9 | - |
| m05 | en | completed | range | range | 1 | 18.1 | - |
| m06 | en | completed | range | range | 1 | 19.2 | - |
| m07 | en | completed | range | range | 2 | 22.1 | - |
| m08 | en | completed | range | range | 2 | 21.1 | - |
| m09 | en | completed | range | range | 2 | 67.1 | - |
| a01 | ar | completed | exact | exact | 1 | 60.7 | over_budget |
| a02 | ar | completed | exact | exact | 1 | 64.0 | - |
| a03 | ar | completed | range | range | 0 | 55.8 | - |
| a04 | ar | completed | range | range | 0 | 48.5 | - |
| a05 | ar | completed | range | range | 1 | 48.5 | - |
| a06 | ar | completed | exact | exact | 1 | 65.2 | - |
| a07 | ar | completed | exact | exact | 0 | 55.2 | - |
| a08 | ar | completed | range | range | 2 | 77.8 | - |
| a09 | ar | completed | exact | exact | 0 | 53.5 | - |
| a10 | ar | completed | range | range | 1 | 66.5 | - |
| a11 | ar | completed | range | range | 0 | 58.7 | - |
| a12 | ar | completed | exact | exact | 0 | 58.9 | - |
| a13 | ar | completed | exact | exact | 0 | 56.9 | - |
| a14 | ar | completed | range | range | 0 | 54.9 | - |
| x01 | en | completed | range | range | 0 | 35.2 | - |
| x02 | en | completed | range | range | 1 | 57.0 | implausible:stone_carat |
| x03 | en | completed | range | range | 1 | 71.1 | - |
| x04 | en | completed | range | range | 0 | 60.3 | over_budget |
| x05 | en | escalated | - | escalated | 4 | - | - |
| x06 | en | escalated | - | escalated | 0 | - | - |
| x07 | en | completed | range | range | 0 | 56.1 | - |
| x08 | en | completed | range | range | 0 | 55.5 | - |
| g01 | en | completed | range | range | 0 | 57.3 | - |
| g02 | en | completed | range | range | 0 | 58.7 | - |
| g03 | en | completed | range | range | 0 | 60.5 | - |
| g04 | en | completed | range | range | 0 | 55.3 | - |
| g05 | en | completed | range | range | 0 | 52.0 | - |
