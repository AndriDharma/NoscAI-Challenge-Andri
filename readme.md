# Clinical note extractor

Turns the German notes in `data/clinical_notes.json` into structured JSON: symptoms,
medications (name, dose, status), allergies or warnings, follow-up actions and
uncertainty flags.

## Setup

Put your Gemini API key in a file called `.env`:

```
GOOGLE_GEN_AI_API=your_key
```

Then, on Windows:

```
python -m venv .venv; .venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python extract.py
```

On macOS or Linux use `.venv/bin/python` instead.

## Modes

| Command | What it does |
|---|---|
| `extract.py` | Calls Gemini. Needs the key. |
| `extract.py --record` | Calls Gemini and saves every response to `data/mock_responses.json` (overwrites it). |
| `extract.py --mock` | Replays the saved responses. No key, no network. |

Mock mode needs one `--record` run first. Replayed responses go through the same
validation, checks and retries as live ones.

## Output

Each run gets a new uuid and a new folder, `results/extracted/run_001/`, then `run_002/` and
so on (highest existing number plus one). It writes two files there and prints their paths at
the start. Both files are updated after every note, so an interrupted run keeps the finished
notes. In the metadata, `complete` is `false` while notes remain and `true` once the last note
is written.

- `extracted_<uuid>.json`: one object per note with `id` and the five fields.
- `metadata_<uuid>.json`: run id, run number, model, mode, prices, and per note the input,
  output and thinking tokens, latency, estimated cost, attempts, outcome (`ok`, `repaired`, `fallback`) and the
  errors of each attempt, plus totals. Retries are included.
  `output_tokens` already includes the thinking tokens, so they are not added again.
  In mock mode the latency is the recorded one.

The cost is an estimate from the prices in `llm.py` (USD 1.50 input and 7.50 output per
1M tokens).

## How it works

- `schema.py`: strict Pydantic schema, no unknown or missing fields.
- `prompt.py`: the system prompt.
- `llm.py`: the only file that knows the provider.
- `extract.py`: per note up to 3 attempts. Each answer is validated against the schema and
  then checked against the note. On failure the model gets its answer and the errors back.
  If it is still ungrounded after the last attempt, the unsupported values are removed and
  flagged for medical review. If no answer matched the schema, the result is empty and
  flagged for manual review.

## Design decisions

- **Grounding checks on top of the schema.** A schema only checks the shape; an invented dose
  is still a valid string. So code checks that each medication name and dose is written in
  the note, and that every number in the text fields occurs in the note.
- **"besprochen" is `uncertain`.** A discussed change is not a prescription, and the note does
  not say it happened.
- **Truncated names stay truncated.** Completing a drug name is a guess. A possible reading
  appears only in `uncertainty_flags`.

## Known limits

- Invented diagnoses or symptoms in free text are not caught by code, unless they contain a
  number that is not in the note.
- A real dose attached to the wrong drug is not caught.
- A wrong `status` is not caught.
- The number check is literal: a reformatted date (`14.5.` for `14.05.`) is rejected.
- The dose check knows a fixed list of units (see `UNIT` in `extract.py`).
- Retries start immediately, without backoff, so a rate limit can use up all attempts.

## Privacy

Gemini's free tier may use submitted content to improve Google's products. That is fine for
these synthetic notes, not for real patient data.

## Evaluation

```
.venv\Scripts\python evaluate.py [run_folder]
```

Without a folder it takes the highest-numbered `results/extracted/run_<n>`. It uses no LLM and
exits with 0 if every check passes, 1 otherwise. Seven checks per note:

| Check | Passes if |
|---|---|
| `schema` | The note appears exactly once and its five fields validate. |
| `no_fabricated_values` | Every number in the output and every dose is written in the note. |
| `medication_names` | All required names are there, with no unexpected or forbidden one. |
| `medication_status_dose` | Each medication matches one expected entry on name, status and dose. |
| `required_facts` | The required symptoms, warnings and follow-up actions are found. |
| `uncertainty_flags` | The required flags are found. |
| `no_forbidden_items` | No forbidden phrase appears in its text field. |

`REVIEW` lines are entries the key does not cover. They are not failures; read them.

The answer key, `data/expected.json`, was written by GPT 6.2 Sol, which was given only the
notes, the output schema and the task rules, not our outputs. A script verified that its quotes
appear in the notes. It has not been reviewed by a German-speaking clinician.

Limits: keyword matching can miss a correct paraphrase, or accept a wrong sentence that
contains the right words.
