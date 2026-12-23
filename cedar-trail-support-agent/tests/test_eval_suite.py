"""Offline checks for eval artifacts, static code hygiene, and optional live ADK evals."""

from __future__ import annotations

import ast
import inspect
import json
import os
import unittest
from pathlib import Path

from google.adk.evaluation.eval_config import EvalConfig
from google.adk.evaluation.eval_set import EvalSet

from cedar_trail_support import tools

REPO_ROOT = Path(__file__).resolve().parent.parent
EVAL_DIR = REPO_ROOT / "eval"


class TestEvalSuiteAndHygiene(unittest.TestCase):
    def test_golden_evalset_and_config_validate_against_adk_schemas(self) -> None:
        raw_set = json.loads((EVAL_DIR / "customer_service.evalset.json").read_text(encoding="utf-8"))
        eval_set = EvalSet.model_validate(raw_set)
        self.assertGreaterEqual(len(eval_set.eval_cases), 5)

        raw_cfg = json.loads((EVAL_DIR / "test_config.json").read_text(encoding="utf-8"))
        eval_cfg = EvalConfig.model_validate(raw_cfg)
        self.assertIn("tool_trajectory_avg_score", eval_cfg.criteria)

    def test_no_bare_print_calls_in_runtime_code(self) -> None:
        targets = [*sorted((REPO_ROOT / "cedar_trail_support").glob("*.py")), REPO_ROOT / "server.py"]
        offenders: list[str] = []
        for path in targets:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "print"
                ):
                    offenders.append(f"{path.name}:{node.lineno}")
        self.assertEqual(offenders, [], f"Found bare print() calls: {offenders}")

    def test_all_tool_functions_document_every_parameter(self) -> None:
        tool_funcs = (
            tools.lookup_customer_order_status,
            tools.search_store_return_policy,
            tools.issue_customer_order_refund,
            tools.cancel_pending_customer_order,
            tools.create_support_escalation_ticket,
        )
        for func in tool_funcs:
            doc = inspect.getdoc(func) or ""
            self.assertTrue(doc, f"{func.__name__} is missing a docstring.")
            for param in inspect.signature(func).parameters:
                self.assertIn(
                    f"{param}:",
                    doc,
                    f"{func.__name__} docstring is missing parameter '{param}'.",
                )


class TestLiveAgentEvaluation(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(
        os.getenv("RUN_LIVE_EVALS") == "1",
        "Set RUN_LIVE_EVALS=1 with model credentials to execute live ADK evaluations.",
    )
    async def test_live_golden_evalset(self) -> None:
        from google.adk.evaluation.agent_evaluator import AgentEvaluator

        from cedar_trail_support.agent import app

        await AgentEvaluator.evaluate(
            agent_module=app,
            eval_dataset_file_path_or_dir=str(EVAL_DIR / "customer_service.evalset.json"),
            num_runs=1,
        )


if __name__ == "__main__":
    unittest.main()
