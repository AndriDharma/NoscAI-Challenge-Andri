"""Compare one extraction run with the answer key in data/expected.json. No LLM."""

import json
import re
import sys
from pathlib import Path

from schema import Extraction

ROOT = Path(__file__).parent
TEXT_FIELDS = ["symptoms", "allergies_or_warnings", "follow_up_actions", "uncertainty_flags"]
CHECKS = ["schema", "no_fabricated_values", "medication_names", "medication_status_dose",
          "required_facts", "uncertainty_flags", "no_forbidden_items"]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def squash(value):
    """Ignore case and whitespace, treat comma as dot. None stays None."""
    if value is None:
        return None
    return "".join(value.lower().replace(",", ".").split())


def numbers(text):
    """Whole numbers as written: "12.5", "14.05", "14.05.2026" are one token each."""
    return set(re.findall(r"\d+(?:\.\d+)*", text.replace(",", ".")))


def dose_in_note(dose, note):
    # Allow whitespace between any two characters ("5 mg" = "5mg"), but the dose must not
    # start or end inside a longer word or number ("5mg" is not in "12.5mg").
    pattern = r"\s*".join(re.escape(char) for char in squash(dose))
    return re.search(rf"(?<![\w.]){pattern}(?!\w|\.\d)", note.lower().replace(",", ".")) is not None


def fabricated(result, note):
    strings = [text for field in TEXT_FIELDS for text in result[field]]
    problems = []
    for medication in result["medications"]:
        strings.append(medication["name"])
        dose = medication["dose"]
        if dose is not None:
            strings.append(dose)
            if not dose_in_note(dose, note):
                problems.append(f"dose '{dose}' is not in the note")
    for text in strings:
        for number in sorted(numbers(text) - numbers(note)):
            problems.append(f"number {number} in '{text}' is not in the note")
    return problems


def name_problems(medications, key):
    found = {squash(m["name"]) for m in medications}
    allowed = {squash(e["name"]) for e in key["expected"]}
    forbidden = {squash(f["name"]) for f in key["forbidden"]}
    problems = [f"missing {e['name']}" for e in key["expected"]
                if e["required"] and squash(e["name"]) not in found]
    for medication in medications:
        if squash(medication["name"]) in forbidden:
            problems.append(f"forbidden name {medication['name']}")
        elif squash(medication["name"]) not in allowed:
            problems.append(f"unexpected name {medication['name']}")
    return problems


def status_dose_problems(medications, key):
    # One-to-one: an expected entry is used up once matched. Required entries are tried first.
    unused = sorted(key["expected"], key=lambda e: not e["required"])
    problems = []
    for medication in medications:
        for expected in unused:
            if (squash(medication["name"]) == squash(expected["name"])
                    and medication["status"] in expected["accepted_statuses"]
                    and squash(medication["dose"]) in [squash(d) for d in expected["accepted_doses"]]):
                unused.remove(expected)
                break
        else:
            problems.append(f"no match for {medication['name']} "
                            f"(dose {medication['dose']}, {medication['status']})")
    problems += [f"required {e['name']} ({'/'.join(e['accepted_statuses'])}) not matched"
                 for e in unused if e["required"]]
    return problems


# Matching is deliberately different for the two directions. Required: all words of a phrase,
# in any order, because correct sentences vary in word order. Forbidden: only the exact
# contiguous phrase, because loose words would also hit correct sentences such as
# "nicht gesichert" against a phrase about "gesichert".
def has_words(entry, item):
    return any(all(word in entry.lower() for word in phrase.lower().split())
               for phrase in item["any_of"])


def has_phrase(entry, item):
    return any(phrase.lower() in entry.lower() for phrase in item["any_of"])


def missing(result, key, field):
    return [f"{field}: nothing matches {item['any_of']}" for item in key[field]["required"]
            if not any(has_words(entry, item) for entry in result[field])]


def forbidden_found(result, key):
    # Each field has its own forbidden list in the key.
    return [f"{field}: '{entry}' is forbidden" for field in TEXT_FIELDS for entry in result[field]
            if any(has_phrase(entry, item) for item in key[field]["forbidden"])]


def review_lines(result, key):
    """Entries the key says nothing about, so a human should read them."""
    return [f"{field}: {entry}" for field in TEXT_FIELDS for entry in result[field]
            if not any(has_words(entry, item)
                       for item in key[field]["required"] + key[field]["optional"])
            and not any(has_phrase(entry, item) for item in key[field]["forbidden"])]


def schema_problems(entries):
    if len(entries) != 1:
        return [f"note appears {len(entries)} times, expected once"]
    fields = {name: value for name, value in entries[0].items() if name != "id"}
    try:
        Extraction.model_validate(fields)
    except ValueError as error:
        return [" ".join(str(error).split())]
    return []


def check_note(entries, key, note):
    """Return {check name: list of problems}. None means the check could not run."""
    problems = schema_problems(entries)
    if problems:
        return {"schema": problems, **{name: None for name in CHECKS[1:]}}
    result = entries[0]
    return {
        "schema": [],
        "no_fabricated_values": fabricated(result, note),
        "medication_names": name_problems(result["medications"], key["medications"]),
        "medication_status_dose": status_dose_problems(result["medications"], key["medications"]),
        "required_facts": [p for field in TEXT_FIELDS[:3] for p in missing(result, key, field)],
        "uncertainty_flags": missing(result, key, "uncertainty_flags"),
        "no_forbidden_items": forbidden_found(result, key),
    }


def latest_run():
    runs = (ROOT / "results" / "extracted").glob("run_*")
    return max(runs, key=lambda path: int(path.name.split("_")[1]))


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # umlauts, also when piped
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else latest_run()
    results = load(next(folder.glob("extracted_*.json")))
    metadata = load(next(folder.glob("metadata_*.json")))
    keys = {key["id"]: key for key in load(ROOT / "data" / "expected.json")}
    notes = load(ROOT / "data" / "clinical_notes.json")
    usage = {note["id"]: note for note in metadata["notes"]}
    print(f"Evaluating {folder}")

    passed = total = 0
    for note in notes:
        note_id = note["id"]
        entries = [r for r in results if r["id"] == note_id]
        print(f"\n{note_id}")
        for name, problems in check_note(entries, keys[note_id], note["text"]).items():
            total += 1
            if problems is None:
                print(f"  SKIP {name}: schema failed")
            elif problems:
                print(f"  FAIL {name}: {'; '.join(problems)}")
            else:
                passed += 1
                print(f"  PASS {name}")
        if not schema_problems(entries):
            for line in review_lines(entries[0], keys[note_id]):
                print(f"  REVIEW {line}")
        if note_id in usage:
            u = usage[note_id]
            print(f"  latency {u['latency_seconds']}s, tokens {u['input_tokens']} in / "
                  f"{u['output_tokens']} out, estimated cost ${u['estimated_cost_usd']:.6f}")
        else:
            print("  no metadata for this note")

    for r in results:
        if r["id"] not in keys:
            print(f"\nREVIEW unknown note id in the results: {r['id']}")

    t = metadata["totals"]
    print(f"\nPassed {passed}/{total} checks")
    print(f"Total latency {t['latency_seconds']}s, tokens {t['input_tokens']} in / "
          f"{t['output_tokens']} out, estimated cost ${t['estimated_cost_usd']:.6f}")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
