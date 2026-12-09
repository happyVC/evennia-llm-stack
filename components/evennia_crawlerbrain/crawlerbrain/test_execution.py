from django.test import override_settings
from evennia.utils.test_resources import EvenniaTest

from crawlerbrain.brain import ActionStep, ExecutionResult, Executor
from crawlerbrain.execution import ExecutionHandler


class TestExecutionHandler(ExecutionHandler):
    __test__ = False

    def execute(self, *, npc, step):
        return ExecutionResult(True, f"handled {step.command}", command=f"test:{step.command}")


@override_settings(
    CRAWLERBRAIN_EXECUTION_HANDLERS={
        "test_kind": "crawlerbrain.test_execution.TestExecutionHandler",
    }
)
class ExecutionHandlerTests(EvenniaTest):
    def test_registered_custom_execution_kind(self):
        result = Executor().execute(
            self.char1,
            ActionStep(kind="test_kind", command="demo", reason="test"),
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.command, "test:demo")

    def test_unregistered_execution_kind_is_rejected(self):
        result = Executor().execute(
            self.char1,
            ActionStep(kind="missing_kind", command="demo", reason="test"),
        )
        self.assertFalse(result.ok)
        self.assertIn("Unsupported action step", result.message)
