# Run log

All runs used the five notes in `data/clinical_notes.json` on 31 December 2026 (times in UTC)
with the same prompt, schema and checks. Only the model, thinking level and API key plan changed.
The thinking level is not stored in the metadata files, so it is recorded here.

| Run | Time | Model | Thinking | API plan | Command | Notes done | Latency | Thinking tokens | Est. cost |
|---|---|---|---|---|---|---|---|---|---|
| `run_001` | 07:48 | `gemini-3.8-flash` | low | free | `extract.py` | 2 of 5 (stopped) | 6.6 s | 0 | $0.0040 |
| `run_002` | 07:52 | `gemini-3.8-flash` | low | paid | `extract.py` | 5 of 5 | 14.2 s | 0 | $0.0078 |
| `run_003` | 07:56 | `gemini-helium` | medium | paid | `extract.py --record` | 5 of 5 | 18.9 s | 3,360 | $0.0383 |

Latency covers finished calls only. Every finished note passed on its first attempt.

The cost uses the prices set in `llm.py` ($1.50 input, $7.50 output per 1M tokens). For
`gemini-3.8-flash` those apply from 1 January 2027; on the day of the runs its list price was half,
so the real list cost of `run_001` and `run_002` is about half the figure shown.

## Before run_001

A first attempt with `gemini-4-hydrogen` (default thinking: high) on the free plan took 44 to 216
seconds per successful call and was interrupted after note_04. At that time the results were only
written at the end, so it left no run folder. Two changes followed: results are now saved after
every note, and the model was switched to a faster one.

## run_001: stopped

Notes 01 and 02 finished in under 4 seconds each. The call for note_03 then gave no answer for more
than two minutes, so the run was stopped by hand. That is why `complete` is `false` and only two
notes are in the files. The cause was not confirmed; the same note took 2.7 seconds on the paid
plan in `run_002`.

## run_002: same settings, paid key

Repeat of `run_001` with a paid API key. All five notes finished. Points seen on review:

- note_03: the fall ("Sturz") was listed as a symptom, and the open medication question was not flagged.
- note_05: the missing year of the date was not flagged.

## run_003: current model

Switched to `gemini-helium` with medium thinking. Both points above were handled better: no "Sturz"
symptom, and flags for the possibly incomplete medication and the missing year. It cost about five
times as much as `run_002`. This is one run per model, so it is an indication, not proof.

This run also recorded `data/mock_responses.json`, which `extract.py --mock` replays.

## Open points in run_003

- note_02: blood pressure is listed as a symptom, and the only discussed switch to Ramipril + HCT
  is listed as a follow-up action.
- note_04: "Nitrit positiv" is a test result but is listed as a symptom.
