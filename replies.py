"""Render ledger decisions and check replies with a local privacy model."""

import json
import os
import re
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

GUARD_MODEL = "knowledgator/gliner-pii-edge-v1.0"
SENSITIVE_LABELS = ["email", "phone number", "bank account number", "credit card number"]
CONTACT_OR_ACCOUNT = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+|(?<!\d)\d(?:[ .()-]?\d){9,}(?!\d)")

REPLIES = {
    "en": {
        "verified_return": "A ₹{proposed_credit_inr} credit is awaiting approval.",
        "approved_return": "Your ₹{credit_inr} credit has been recorded.",
        "already_credited": "Your ₹{credit_inr} credit was already recorded.",
        "count_discrepancy": "The message says {crate_count} crates and the receipt says {receipt_count}. Which count is correct?",
        "ambiguous_retailer": "Which branch is this return for? Please share the store code.",
        "unknown_retailer": "I couldn't match this store. Please share the store code.",
        "insufficient_balance": "The return is on hold. You reported {crate_count} crates, but the recorded balance is {balance_before}.",
        "ledger_account_missing": "The return is on hold because there's no ledger account for this store.",
        "id_conflict": "The return is on hold because this reference is already used for a different return.",
    },
    "hi": {
        "verified_return": "₹{proposed_credit_inr} का क्रेडिट मंज़ूरी के लिए भेजा गया है।",
        "approved_return": "आपका ₹{credit_inr} का क्रेडिट खाते में दर्ज हो गया है।",
        "already_credited": "आपका ₹{credit_inr} का क्रेडिट पहले ही खाते में दर्ज हो चुका है।",
        "count_discrepancy": "संदेश में {crate_count} क्रेट हैं और रसीद में {receipt_count}। सही संख्या क्या है?",
        "ambiguous_retailer": "यह वापसी किस शाखा की है? कृपया दुकान का कोड भेजें।",
        "unknown_retailer": "यह दुकान रिकॉर्ड में नहीं मिली। कृपया दुकान का कोड भेजें।",
        "insufficient_balance": "वापसी रोक दी गई है। आपने {crate_count} क्रेट बताए हैं, लेकिन खाते में {balance_before} क्रेट बाकी हैं।",
        "ledger_account_missing": "इस दुकान का खाता नहीं मिला, इसलिए वापसी रोक दी गई है।",
        "id_conflict": "यह संदर्भ किसी दूसरी वापसी में इस्तेमाल हो चुका है, इसलिए वापसी रोक दी गई है।",
    },
}


def guard_reply(message):
    """Withhold the entire reply if the local model flags data or fails."""
    base_url = os.getenv("SIE_GUARD_URL", "http://127.0.0.1:18764").rstrip("/")
    if urlsplit(base_url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("SIE_GUARD_URL must point to a local SIE server")
    request = Request(
        f"{base_url}/v1/extract/{GUARD_MODEL}",
        json.dumps({
            "items": [{"id": "outbound", "text": message}],
            "params": {"labels": SENSITIVE_LABELS},
        }).encode(),
        {"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            result = json.load(response)
        item, = result["items"]
        entities = item["entities"]
        if result["model"] != GUARD_MODEL or item["id"] != "outbound" or item.get("error"):
            return "unavailable"
        if not isinstance(entities, list):
            return "unavailable"
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        return "unavailable"
    return "blocked" if entities or CONTACT_OR_ACCOUNT.search(message) else "passed"


def outbound_reply(decision, language):
    status = decision["status"]
    reason = decision["reason"]
    if status == "credited":
        reason = "already_credited" if decision["replayed"] else "approved_return"
    elif status == "pending_approval":
        reason = "verified_return"
    elif (status, reason) not in {
        ("clarify", "count_discrepancy"), ("clarify", "ambiguous_retailer"),
        ("clarify", "unknown_retailer"), ("hold", "insufficient_balance"),
        ("hold", "ledger_account_missing"), ("hold", "id_conflict"),
    }:
        raise ValueError("Inconsistent ledger status and reason")
    # Templates use ledger amounts and counts only. Raw retailer messages are evidence, not reply text.
    message = REPLIES[language][reason].format_map(decision)
    verdict = guard_reply(message)
    return {
        "language": language,
        "guard_model": GUARD_MODEL,
        "guard_status": verdict,
        "message": message if verdict == "passed" else None,
    }
