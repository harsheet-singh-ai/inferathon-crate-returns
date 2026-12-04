"""Transactional deposit ledger for simulated crate returns."""

import json
import sqlite3
from contextlib import closing

DEPOSIT_INR = 100


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _count(value, label, *, minimum):
    if type(value) is not int or not minimum <= value <= 2**63 - 1:
        raise ValueError(f"{label} must be an integer between {minimum} and {2**63 - 1}")
    return value


def init_ledger(ledger_path, balances):
    """Create the ledger and seed missing retailers without resetting their balances."""
    rows = [
        (_text(retailer_id, "retailer_id"), _count(balance, "balance", minimum=0))
        for retailer_id, balance in balances.items()
    ]
    with closing(sqlite3.connect(ledger_path)) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS balances (
                retailer_id TEXT PRIMARY KEY,
                crates INTEGER NOT NULL CHECK (crates >= 0)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                request_json TEXT NOT NULL,
                result_json TEXT NOT NULL
            )
        """)
        db.executemany(
            "INSERT INTO balances VALUES (?, ?) ON CONFLICT(retailer_id) DO NOTHING",
            rows,
        )


def _existing(db, event_id, fingerprint):
    event = db.execute(
        "SELECT request_json, result_json FROM events WHERE event_id = ?",
        (event_id,),
    ).fetchone()
    if event is None:
        return None
    if event[0] != fingerprint:
        return {
            "event_id": event_id,
            "status": "hold",
            "reason": "id_conflict",
            "question": "This event ID already belongs to a different return. Check the original record.",
            "credit_inr": 0,
            "replayed": False,
        }
    return {**json.loads(event[1]), "replayed": True}


def _decision(db, request, candidates):
    result = {
        "event_id": request["event_id"],
        "retailer_ref": request["retailer_ref"],
        "crate_count": request["crate_count"],
        "receipt_count": request["receipt_count"],
        "candidates": candidates,
        "credit_inr": 0,
        "replayed": False,
    }
    if len(candidates) != 1:
        return {
            **result,
            "status": "clarify",
            "reason": "ambiguous_retailer" if candidates else "unknown_retailer",
            "question": "What is the retailer's exact store code?",
        }

    retailer_id = candidates[0]["retailer_id"]
    result["retailer_id"] = retailer_id
    count = request["crate_count"]
    receipt = request["receipt_count"]
    if receipt is not None and receipt != count:
        return {
            **result,
            "status": "clarify",
            "reason": "count_discrepancy",
            "question": f"The message says {count} crates and the receipt says {receipt}. Which count should be used?",
        }

    account = db.execute(
        "SELECT crates FROM balances WHERE retailer_id = ?", (retailer_id,)
    ).fetchone()
    if account is None:
        return {**result, "status": "hold", "reason": "ledger_account_missing"}
    before = account[0]
    if count > before:
        return {
            **result,
            "status": "hold",
            "reason": "insufficient_balance",
            "balance_before": before,
            "balance_after": before,
        }

    return {
        **result,
        "status": "pending_approval",
        "reason": "verified_return",
        "balance_before": before,
        "balance_after": before,
        "proposed_credit_inr": count * DEPOSIT_INR,
    }


def process(ledger_path, request, lookup):
    """Record an incoming return. Operator corrections use the stored event."""
    if not isinstance(request, dict):
        raise ValueError("request must be a dictionary")
    event = {
        "event_id": _text(request.get("event_id"), "event_id"),
        "retailer_ref": _text(request.get("retailer_ref"), "retailer_ref"),
        "crate_count": _count(request.get("crate_count"), "crate_count", minimum=1),
        "receipt_count": request.get("receipt_count"),
    }
    if event["receipt_count"] is not None:
        _count(event["receipt_count"], "receipt_count", minimum=0)
    fingerprint = json.dumps(event, sort_keys=True)
    event_id = event["event_id"]

    with closing(sqlite3.connect(ledger_path)) as db, db:
        previous = _existing(db, event_id, fingerprint)
        if previous is not None:
            return previous

        # A remote lookup should not hold the SQLite write lock.
        candidates = [
            {
                "retailer_id": _text(match.get("retailer_id"), "candidate retailer_id"),
                "name": _text(match.get("name"), "candidate name"),
            }
            for match in lookup(event["retailer_ref"])
        ]
        # The event might have been recorded while lookup was in progress.
        db.execute("BEGIN IMMEDIATE")
        previous = _existing(db, event_id, fingerprint)
        if previous is not None:
            return previous
        result = _decision(db, event, candidates)
        db.execute("INSERT INTO events VALUES (?, ?, ?)", (event_id, fingerprint, json.dumps(result)))
        return result


def _read_decision(db, event_id):
    event = db.execute("SELECT result_json FROM events WHERE event_id = ?", (event_id,)).fetchone()
    if event is None:
        raise ValueError(f"Unknown event: {event_id}")
    return json.loads(event[0])


def resolve_count(ledger_path, event_id, confirmed_count):
    """Resolve conflicting counts on the original event without posting a credit."""
    event_id = _text(event_id, "event_id")
    confirmed_count = _count(confirmed_count, "confirmed_count", minimum=1)
    with closing(sqlite3.connect(ledger_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        previous = _read_decision(db, event_id)
        if "confirmed_crate_count" in previous:
            if confirmed_count != previous["confirmed_crate_count"]:
                raise ValueError("This return already has a different confirmed count")
            return {**previous, "replayed": True}
        if previous["reason"] != "count_discrepancy":
            raise ValueError("This return is not waiting for count clarification")
        if confirmed_count not in (previous["crate_count"], previous["receipt_count"]):
            raise ValueError("Confirm either the reported count or the receipt count")

        result = _decision(
            db,
            {**previous, "crate_count": confirmed_count, "receipt_count": confirmed_count},
            previous["candidates"],
        )
        result.update(
            receipt_count=previous["receipt_count"],
            reported_crate_count=previous["crate_count"],
            confirmed_crate_count=confirmed_count,
        )
        db.execute("UPDATE events SET result_json = ? WHERE event_id = ?", (json.dumps(result), event_id))
        return result


def approve(ledger_path, event_id):
    """Post an approved credit once, using the current balance."""
    event_id = _text(event_id, "event_id")
    with closing(sqlite3.connect(ledger_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        result = _read_decision(db, event_id)
        if result["status"] != "pending_approval":
            return {**result, "replayed": True}

        retailer_id = result["retailer_id"]
        count = result["crate_count"]
        account = db.execute(
            "SELECT crates FROM balances WHERE retailer_id = ?", (retailer_id,)
        ).fetchone()
        if account is None:
            result.update(
                status="hold", reason="ledger_account_missing",
                balance_before=None, balance_after=None,
            )
        elif count > account[0]:
            result.update(
                status="hold", reason="insufficient_balance",
                balance_before=account[0], balance_after=account[0],
            )
        else:
            after = account[0] - count
            db.execute("UPDATE balances SET crates = ? WHERE retailer_id = ?", (after, retailer_id))
            result.update(
                status="credited", reason="approved_return", balance_before=account[0],
                balance_after=after, credit_inr=result["proposed_credit_inr"],
            )

        db.execute("UPDATE events SET result_json = ? WHERE event_id = ?", (json.dumps(result), event_id))
        return result
