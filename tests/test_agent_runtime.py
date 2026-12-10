import sys
import threading
from unittest.mock import patch

from nexus.agents.codex import CodexAgent
from nexus.models.agent import AgentFailureKind
from nexus.models.task import Task


def test_subprocess_timeout_terminates_process_and_is_typed():
    agent = CodexAgent()
    with patch.object(agent, "_exe", return_value=sys.executable):
        code, stdout, stderr = agent._run_subprocess(
            ["-c", "import time; time.sleep(2)"], timeout=0.05
        )

    result = agent._result_from_subprocess(Task(description="sleep"), agent.NAME, code, stdout, stderr)
    assert code == -2
    assert result.success is False
    assert result.failure_kind == AgentFailureKind.timeout
    assert "Timed out" in (result.error or "")


def test_cancellation_signal_terminates_process_and_is_typed():
    agent = CodexAgent()
    cancel = threading.Event()
    timer = threading.Timer(0.1, cancel.set)
    timer.start()
    try:
        with patch.object(agent, "_exe", return_value=sys.executable):
            code, stdout, stderr = agent._run_subprocess(
                ["-c", "import time; time.sleep(5)"],
                timeout=3,
                cancellation_event=cancel,
            )
    finally:
        timer.cancel()

    result = agent._result_from_subprocess(Task(description="sleep"), agent.NAME, code, stdout, stderr)
    assert code == -3
    assert result.success is False
    assert result.failure_kind == AgentFailureKind.cancelled
    assert "Cancelled" in (result.error or "")


def test_task_timeout_is_validated_and_can_be_configured():
    task = Task(description="long operation", timeout_seconds=900)
    assert task.timeout_seconds == 900

    try:
        Task(description="invalid timeout", timeout_seconds=0)
    except ValueError:
        pass
    else:
        raise AssertionError("zero timeout must be rejected")
