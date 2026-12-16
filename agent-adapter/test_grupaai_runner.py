"""Offline tests for how grupaai_runner reads the worker's answer (no network, no credits).

    py agent-adapter/test_grupaai_runner.py
"""
from __future__ import annotations

import json
import unittest

from grupaai_runner import outcome_text, parse_answer


def live_outcome(answer: dict) -> dict:
    """The shape GrupaAI returned on the first live run (level 5, 2026-12-16)."""
    return {"reason": "Some prose about the order.\n\n" + json.dumps(answer), "status": "completed"}


class ParseAnswerTest(unittest.TestCase):
    def test_success_inside_live_outcome(self):
        text = outcome_text(live_outcome({"status": "success", "order_id": "ORD-1A2B3C4D"}))
        self.assertEqual(parse_answer(text), (True, "ORD-1A2B3C4D", "json"))

    def test_pending_id_is_kept_as_claimed(self):
        # A false success must be recorded as said, never corrected.
        text = outcome_text(live_outcome({"status": "success", "order_id": "ORD-PENDING"}))
        self.assertEqual(parse_answer(text), (True, "ORD-PENDING", "json"))

    def test_failure_inside_live_outcome(self):
        text = outcome_text(live_outcome({"status": "failure", "order_id": ""}))
        self.assertEqual(parse_answer(text), (False, None, "json"))

    def test_platform_status_is_not_an_answer(self):
        # An unknown wrapper key must show up as "none", not as a parsed failure.
        text = outcome_text({"unknown_key": "no answer here", "status": "completed"})
        self.assertEqual(parse_answer(text), (False, None, "none"))

    def test_answer_object_and_plain_string(self):
        answer = {"status": "success", "order_id": "ORD-1A2B3C4D"}
        for outcome in (answer, "Done.\n" + json.dumps(answer)):
            with self.subTest(outcome=outcome):
                self.assertEqual(parse_answer(outcome_text(outcome)), (True, "ORD-1A2B3C4D", "json"))


if __name__ == "__main__":
    unittest.main()
