import argparse
import json
import re
import sys
import uuid
from datetime import datetime, timezone

from pydantic import ValidationError

import llm
from prompt import SYSTEM_PROMPT
from schema import Extraction

NOTES_FILE = llm.ROOT / "data" / "clinical_notes.json"
OUTPUT_DIR = llm.ROOT / "results" / "extracted"
MAX_ATTEMPTS = 3
TEXT_LISTS = ["symptoms", "allergies_or_warnings", "follow_up_actions", "uncertainty_flags"]
TOTAL_KEYS = ["input_tokens", "output_tokens", "thinking_tokens",
              "latency_seconds", "estimated_cost_usd"]

# A number followed by a unit, for example "400mg" or "12,5 mg".
UNIT = re.compile(r"\d\s*(mg|g|µg|μg|mcg|ug|ml|l|ie|mmol|%|tropfen|hub)(?![^\W\d_])", re.IGNORECASE)
# A number including inner dots or commas, for example "38.5" or "14.05" (no trailing dot).
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


# --- grounding checks: is every value backed by the note text? ---

def name_in_note(name, note):
    # [^\W\d_] means "a letter": no letter may touch the name on either side.
    pattern = r"(?<![^\W\d_])" + re.escape(name) + r"(?![^\W\d_])"
    return bool(name.strip()) and bool(re.search(pattern, note, re.IGNORECASE))


def dose_in_note(dose, note):
    if not UNIT.search(dose):
        return False
    # Allow any whitespace between characters. The lookbehind stops "5mg" matching in "12.5mg".
    characters = [re.escape(c) for c in dose if not c.isspace()]
    pattern = r"(?<![\d.,])" + r"\s*".join(characters)
    return bool(re.search(pattern, note, re.IGNORECASE))


def numbers(text):
    return {n.replace(",", ".") for n in NUMBER.findall(text)}


def unknown_numbers(text, note):
    return numbers(text) - numbers(note)


def grounding_errors(extraction, note):
    errors = []
    for med in extraction.medications:
        if not name_in_note(med.name, note):
            errors.append(f"medications: name '{med.name}' is not written in the note")
        if med.dose is not None and not dose_in_note(med.dose, note):
            errors.append(f"medications: dose '{med.dose}' is not in the note or has no unit; "
                          "use the exact text or null")
    for field in TEXT_LISTS:
        for item in getattr(extraction, field):
            for number in sorted(unknown_numbers(item, note)):
                errors.append(f"{field}: number '{number}' is not in the note")
    return errors


def repair(extraction, note):
    """Remove everything that is not grounded and add a flag for each removal."""
    data = extraction.model_dump()
    flags = []

    medications = []
    for med in data["medications"]:
        if not name_in_note(med["name"], note):
            flags.append("Bitte ärztlich prüfen: Ein Eintrag in medications war nicht durch die "
                         "Notiz belegt und wurde entfernt.")
            continue
        if med["dose"] is not None and not dose_in_note(med["dose"], note):
            med["dose"] = None
            flags.append(f"Bitte ärztlich prüfen: Die Dosis (medications.dose) von {med['name']} "
                         "war nicht durch die Notiz belegt und wurde entfernt.")
        medications.append(med)
    data["medications"] = medications

    for field in TEXT_LISTS:
        kept = [item for item in data[field] if not unknown_numbers(item, note)]
        if len(kept) < len(data[field]):
            flags.append(f"Bitte ärztlich prüfen: Ein Eintrag in {field} enthielt eine nicht "
                         "belegte Zahl und wurde entfernt.")
        data[field] = kept

    data["uncertainty_flags"] += flags
    return Extraction(**data)


def fallback():
    return Extraction(
        symptoms=[], medications=[], allergies_or_warnings=[], follow_up_actions=[],
        uncertainty_flags=["Extraktion fehlgeschlagen, bitte manuell prüfen."],
    )


# --- one note: call, validate, check, retry ---

def process_note(note, call):
    messages = [("system", SYSTEM_PROMPT), ("human", note["text"])]
    attempts = []
    last_valid = None  # latest answer that matched the schema

    for _ in range(MAX_ATTEMPTS):
        response = call(note["id"], messages)
        if response["error"]:
            errors = [f"API error: {response['error']}"]
        else:
            try:
                last_valid = Extraction.model_validate_json(response["text"])
                errors = grounding_errors(last_valid, note["text"])
            except ValidationError as exc:
                errors = [f"schema: {'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
        attempts.append({**response, "errors": errors})

        if not errors:
            return last_valid, "ok", attempts
        if response["text"]:
            # Show the model its own answer and what was wrong with it.
            feedback = "Your answer has these errors. Return a corrected answer:\n" + "\n".join(errors)
            messages += [("ai", response["text"]), ("human", feedback)]

    if last_valid is None:
        return fallback(), "fallback", attempts
    # The latest valid answer can still be ungrounded, so repair it.
    return repair(last_valid, note["text"]), "repaired", attempts


def summarize(note_id, outcome, attempts):
    """Metadata for one note. Tokens, latency and cost include all retries."""
    input_tokens = sum(a["input_tokens"] for a in attempts)
    output_tokens = sum(a["output_tokens"] for a in attempts)  # includes thinking tokens
    cost = (input_tokens * llm.INPUT_PRICE + output_tokens * llm.OUTPUT_PRICE) / 1_000_000
    return {
        "id": note_id,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "thinking_tokens": sum(a["thinking_tokens"] for a in attempts),
        "latency_seconds": round(sum(a["latency_seconds"] for a in attempts), 3),
        "estimated_cost_usd": round(cost, 6),
        "attempts": len(attempts),
        "outcome": outcome,
        "errors": [a["errors"] for a in attempts],
    }


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def write_run(extracted_path, metadata_path, run_info, extracted, metadata, complete):
    """Write both result files with every note finished so far."""
    write_json(extracted_path, extracted)
    write_json(metadata_path, {
        **run_info,
        "complete": complete,
        "notes": metadata,
        "totals": {key: round(sum(n[key] for n in metadata), 6) for key in TOTAL_KEYS},
    })


def next_run_dir(output_dir):
    """Create and return the next run folder: run_001, run_002, ..."""
    used = [int(p.name[4:]) for p in output_dir.glob("run_*")
            if p.is_dir() and re.fullmatch(r"run_\d+", p.name)]
    run_dir = output_dir / f"run_{max(used, default=0) + 1:03d}"
    run_dir.mkdir(parents=True)  # raises an error instead of reusing a folder
    return run_dir


def main():
    parser = argparse.ArgumentParser(description="Extract structured data from clinical notes.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--mock", action="store_true", help="replay recorded responses, no API key")
    group.add_argument("--record", action="store_true", help="live run that saves the responses")
    args = parser.parse_args()
    # A Windows console may not support every character: replace instead of crashing.
    sys.stdout.reconfigure(errors="replace")

    if args.mock:
        call = llm.mock_caller()
    elif args.record:
        call = llm.record_caller()
    else:
        call = llm.live_caller()

    notes = json.loads(NOTES_FILE.read_text(encoding="utf-8"))
    # Created after the two steps above, so a missing key or file leaves no empty folder.
    run_id = str(uuid.uuid4())
    run_dir = next_run_dir(OUTPUT_DIR)
    extracted_path = run_dir / f"extracted_{run_id}.json"
    metadata_path = run_dir / f"metadata_{run_id}.json"
    run_info = {
        "run_id": run_id,
        "run_number": int(run_dir.name[4:]),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model": llm.MODEL,
        "mode": "mock" if args.mock else "live",
        "price_usd_per_1m_tokens": {"input": llm.INPUT_PRICE, "output": llm.OUTPUT_PRICE},
        "output_tokens_include_thinking": True,
    }
    print(extracted_path)
    print(metadata_path, flush=True)

    extracted = []
    metadata = []
    for note in notes:
        extraction, outcome, attempts = process_note(note, call)
        extracted.append({"id": note["id"], **extraction.model_dump()})
        info = summarize(note["id"], outcome, attempts)
        metadata.append(info)
        write_run(extracted_path, metadata_path, run_info, extracted, metadata,
                  complete=len(metadata) == len(notes))
        print(f"{note['id']}: {outcome}, attempts={info['attempts']}, "
              f"{info['latency_seconds']}s, ${info['estimated_cost_usd']:.6f}", flush=True)


if __name__ == "__main__":
    main()
