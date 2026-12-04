"""Regression tests for the outbound reply boundary."""

import io
import json
import unittest
from unittest.mock import patch

from replies import GUARD_MODEL, guard_reply, outbound_reply


class ReplyTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict("os.environ", {"SIE_GUARD_URL": "http://127.0.0.1:18764"})
        env.start()
        self.addCleanup(env.stop)

    def response(self, **fields):
        item = {"id": "outbound", "entities": [], **fields}
        return io.BytesIO(json.dumps({"model": GUARD_MODEL, "items": [item]}).encode())

    def test_hindi_pending_credit_passes_through_guard(self):
        decision = {"reason": "verified_return", "status": "pending_approval",
                    "proposed_credit_inr": 300}
        with patch("replies.urlopen", return_value=self.response()) as endpoint:
            reply = outbound_reply(decision, "hi")
        self.assertEqual(reply["guard_status"], "passed")
        self.assertIn("मंज़ूरी", reply["message"])
        request = json.loads(endpoint.call_args.args[0].data)
        self.assertEqual(request["items"][0]["text"], reply["message"])
        self.assertEqual(endpoint.call_args.args[0].get_header("Accept"), "application/json")

    def test_flagged_or_unverified_reply_is_withheld(self):
        decision = {"reason": "approved_return", "status": "credited",
                    "replayed": False, "credit_inr": 300}
        for answer, verdict in [
            (self.response(entities=[{"label": "bank account number"}]), "blocked"),
            (self.response(error={"code": "model_error"}), "unavailable"),
        ]:
            with self.subTest(verdict=verdict), patch("replies.urlopen", return_value=answer):
                reply = outbound_reply(decision, "en")
                self.assertEqual(reply["guard_status"], verdict)
                self.assertIsNone(reply["message"])
        with patch("replies.urlopen", side_effect=TimeoutError):
            self.assertIsNone(outbound_reply(decision, "en")["message"])

    def test_identifier_pattern_blocks_an_empty_model_result(self):
        with patch("replies.urlopen", return_value=self.response()):
            self.assertEqual(guard_reply("ईमेल help@example.test है।"), "blocked")

    def test_replay_reports_the_original_credit(self):
        decision = {"reason": "approved_return", "status": "credited",
                    "replayed": True, "credit_inr": 300}
        with patch("replies.urlopen", return_value=self.response()):
            self.assertIn("already recorded", outbound_reply(decision, "en")["message"])


if __name__ == "__main__":
    unittest.main()
