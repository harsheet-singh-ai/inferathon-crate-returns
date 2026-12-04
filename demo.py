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

from ledger import init_ledger, process

RETAILERS = [
    {"retailer_id": "R17", "name": "Ravi Stores", "aliases": ["RVSTR17", "रवि स्टोर्स"]},
    {"retailer_id": "R33", "name": "Lakshmi Mart Indiranagar", "aliases": ["Lakshmi Mart", "LM33"]},
    {"retailer_id": "R48", "name": "Lakshmi Mart Domlur", "aliases": ["Lakshmi Mart", "LM48"]},
]

CASES = [
    ("chat", "Ref: R17 | Crates: 3"),
    ("email", "From: returns@example.test\nSubject: Crate return\n\nRetailer: RVSTR18\nQuantity: 2"),
    ("receipt_csv", "दुकान,बताई गई संख्या,रसीद की संख्या\nरवि स्टोर्स,4,3"),
    ("chat", "Ref: Lakshmi Mart | Crates: 1"),
    ("receipt_csv", "दुकान,बताई गई संख्या,रसीद की संख्या\nLM33,5,5"),
]


def normalize(value):
    return "".join(c for c in value.casefold() if c.isalnum())


def offline_lookup(reference):
    key = normalize(reference)
    scored = []
    for retailer in RETAILERS:
        labels = [retailer["retailer_id"], retailer["name"], *retailer["aliases"]]
        score = max(SequenceMatcher(None, key, normalize(label)).ratio() for label in labels)
        scored.append((score, retailer))
    best = max(score for score, _ in scored)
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
    args = parser.parse_args()
    lookup = offline_lookup
    if args.lookup == "sie":
        from sie_lookup import build_lookup
        lookup = build_lookup(RETAILERS)
    print(f"Lookup provider: {args.lookup}. All balances and credits are simulated.")
    with tempfile.TemporaryDirectory() as workdir:
        path = Path(workdir) / "returns.sqlite"
        init_ledger(path, {"R17": 12, "R33": 2, "R48": 8})
        for index, (source, body) in enumerate(CASES, start=1):
            request = parse_message(source, body, f"return-{index}")
            output = process(path, request, lookup)
            print(json.dumps({"source": source, "input": body, "decision": output}, ensure_ascii=False))
            if index == 1:
                print(json.dumps({"retry": process(path, request, lookup)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
