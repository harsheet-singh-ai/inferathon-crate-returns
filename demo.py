"""Run a synthetic distributor's returns desk locally."""
import argparse
import csv
from email import policy
from email.parser import Parser
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import tempfile

from ledger import approve, init_ledger, process, resolve_count
from replies import outbound_reply
from sie_lookup import build_lookup, looks_like_store_code, normalize_reference

RETAILERS = [
    {"retailer_id": "R17", "name": "Ravi Stores", "aliases": ["RVSTR17", "रवि स्टोर्स"]},
    {"retailer_id": "R33", "name": "Lakshmi Mart Indiranagar", "aliases": ["Lakshmi Mart", "LM33"]},
    {"retailer_id": "R48", "name": "Lakshmi Mart Domlur", "aliases": ["Lakshmi Mart", "LM48"]},
]

CASES = [
    ("chat", "Ref: R17 | Crates: 3"),
    ("email", "From: returns@example.test\nSubject: Crate return\n\nRetailer: Ravi Store\nQuantity: 2"),
    ("receipt_csv", "दुकान,बताई गई संख्या,रसीद की संख्या\nरवि स्टोर्स,4,3"),
    ("chat", "Ref: Lakshmi Mart | Crates: 1"),
    ("receipt_csv", "दुकान,बताई गई संख्या,रसीद की संख्या\nLM33,5,5"),
]


def offline_lookup(reference):
    key = normalize_reference(reference)
    scored = []
    for retailer in RETAILERS:
        labels = [retailer["retailer_id"], retailer["name"], *retailer["aliases"]]
        score = max(SequenceMatcher(None, key, normalize_reference(label)).ratio() for label in labels)
        scored.append((score, retailer))
    best = max(score for score, _ in scored)
    if looks_like_store_code(key):
        return [retailer for score, retailer in scored if score == 1]
    return [retailer for score, retailer in scored if score >= 0.82 and best - score <= 0.05]


def parse_message(source, body, event_id):
    if source == "receipt_csv":
        rows = list(csv.DictReader(body.splitlines()))
        if len(rows) != 1:
            raise ValueError("Expected one row in the receipt export")
        row = rows[0]
        return {
            "event_id": event_id,
            "retailer_ref": row["दुकान"],
            "crate_count": int(row["बताई गई संख्या"]),
            "receipt_count": int(row["रसीद की संख्या"]),
        }
    if source == "email":
        message = Parser(policy=policy.default).parsestr(body)
        payload = message.get_body(preferencelist=("plain",))
        if payload is None:
            raise ValueError("Expected a plain-text email body")
        body = payload.get_content()
        pattern = r"Retailer: (.+)\nQuantity: (\d+)"
    else:
        pattern = r"Ref: (.+?) \| Crates: (\d+)"
    match = re.fullmatch(pattern, body.strip())
    if match is None:
        raise ValueError(f"Could not parse synthetic {source} input")
    return {"event_id": event_id, "retailer_ref": match[1], "crate_count": int(match[2])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lookup", choices=["offline", "sie"], default="offline")
    parser.add_argument(
        "--resolve-count", action="append", nargs=2, default=[], metavar=("EVENT", "COUNT"),
        help="Confirm a receipt discrepancy before any requested approvals.",
    )
    parser.add_argument(
        "--approve", action="append", default=[],
        choices=[f"return-{index}" for index in range(1, len(CASES) + 1)],
        help="Explicitly approve this demo event. Repeat for each approval or retry.",
    )
    args = parser.parse_args()
    lookup = offline_lookup
    if args.lookup == "sie":
        lookup = build_lookup(RETAILERS)
    print(f"Lookup provider: {args.lookup}. All balances and credits are simulated.")
    with tempfile.TemporaryDirectory() as workdir:
        path = Path(workdir) / "returns.sqlite"
        init_ledger(path, {"R17": 12, "R33": 2, "R48": 8})
        languages = {}
        for index, (source, body) in enumerate(CASES, start=1):
            event_id = f"return-{index}"
            language = "hi" if re.search(r"[\u0900-\u097F]", body) else "en"
            languages[event_id] = language
            request = parse_message(source, body, event_id)
            output = process(path, request, lookup)
            print(json.dumps({
                "source": source, "input": body, "decision": output,
                "reply": outbound_reply(output, language),
            }, ensure_ascii=False))
        for event_id, count in args.resolve_count:
            output = resolve_count(path, event_id, int(count))
            print(json.dumps({
                "clarification": output, "reply": outbound_reply(output, languages[event_id]),
            }, ensure_ascii=False))
        for event_id in args.approve:
            output = approve(path, event_id)
            print(json.dumps({
                "approval": output, "reply": outbound_reply(output, languages[event_id]),
            }, ensure_ascii=False))


if __name__ == "__main__":
    main()
