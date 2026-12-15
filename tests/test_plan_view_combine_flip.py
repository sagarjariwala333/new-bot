"""Regression tests for loading/summarizing plans saved without combine_flip."""

import unittest
from types import SimpleNamespace

from app import hub_api
from app import strategy_hub as hub


class TestPlanViewCombineFlip(unittest.TestCase):
    def _minimal_plan_without_combine_flip(self) -> dict:
        return {
            "chart_type": "Candles",
            "combine_entry": "ALL",
            "entry_wait": 0,
            "flip_rules": {"same_entry": True, "same_hold": True, "same_wait": True},
            "ind": {b: {"entry": b == "ma", "flip": False} for b in hub.BLOCKS},
        }

    def test_plan_summary_handles_missing_combine_flip_directly(self):
        raw = self._minimal_plan_without_combine_flip()
        summary = hub.plan_summary(raw)
        self.assertIn("FLIP(ALL)", summary)

    def test_plan_view_succeeds_without_combine_flip(self):
        pc = SimpleNamespace(plan=self._minimal_plan_without_combine_flip())
        view = hub_api.plan_view(pc)
        self.assertIn("FLIP(ALL)", view["summary"])


if __name__ == "__main__":
    unittest.main()
