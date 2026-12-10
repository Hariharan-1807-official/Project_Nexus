"""
Agent base class — the one contract everything above the Agent Layer depends on (ADR-005).

Every adapter must implement:
    run(task)       → AgentResult
    status()        → AgentStatus
    capabilities()  → AgentCapabilities

No component above this layer may contain tool-specific logic.
"""

from __future__ import annotations

import os
import signal
import shutil
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from nexus.models.warden import ActionCategory, PermissionResult, PermissionRequest

from nexus.models.agent import AgentCapabilities, AgentFailureKind, AgentResult, AgentStatus
from nexus.models.task import Task


# ---------------------------------------------------------------------------
# PATH resolution helper
# The Anaconda conda environment overrides PATH and hides tools installed
# under the user account (agy, cursor, etc.).  We resolve using both the
# process PATH and the persistent user-level PATH from the registry.
# ---------------------------------------------------------------------------

def _user_path_dirs() -> list[str]:
    """Return directories from the Windows user-level PATH (registry), deduplicated."""
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Environment",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "PATH")
            return [d for d in value.split(";") if d.strip()]
    except Exception:
        return []


def resolve_executable(name: str, hints: Optional[list[str]] = None) -> Optional[str]:
    """
    Find the full path of an executable, checking:
      1. hints list (explicit full paths / directories to try first)
      2. current process PATH (shutil.which)
      3. Windows user-level PATH from registry (conda overrides process PATH)

    Returns the resolved path string, or None if not found.
    Never raises.
    """
    # 1. Explicit hints (full paths or directories)
    for hint in (hints or []):
        p = Path(hint)
        if p.is_file():
            return str(p)
        # hint is a directory — try appending the name with common extensions
        for ext in ("", ".exe", ".cmd", ".ps1"):
            candidate = p / (name + ext)
            if candidate.is_file():
                return str(candidate)

    # 2. Process PATH
    found = shutil.which(name)
    if found:
        return found

    # 3. User-level PATH (catches conda environment shadowing)
    for directory in _user_path_dirs():
        for ext in ("", ".exe", ".cmd", ".ps1"):
            candidate = Path(directory) / (name + ext)
            try:
                if candidate.is_file():
                    return str(candidate)
            except OSError:
                continue

    return None


# ---------------------------------------------------------------------------
# Agent base class
# ---------------------------------------------------------------------------

class Agent(ABC):
    """
    Abstract base for all agent adapters.

    Subclasses must set:
        NAME        — short identifier used in config/routing (e.g. "codex")
        LABEL       — human-readable name (e.g. "Codex CLI")
        _EXECUTABLE — primary command name for resolve_executable()
        _HINTS      — optional list of known full paths to try first
    """

    NAME:        str = ""
    LABEL:       str = ""
    _EXECUTABLE: str = ""
    _HINTS:      list[str] = []

    def __init__(self) -> None:
        self._resolved_path: Optional[str] = None  # cached after first resolution

    # ------------------------------------------------------------------
    # Executable resolution (shared by all adapters)
    # ------------------------------------------------------------------

    def _exe(self) -> Optional[str]:
        """Return the resolved executable path, caching the result."""
        if self._resolved_path is None:
            self._resolved_path = resolve_executable(self._EXECUTABLE, self._HINTS)
        return self._resolved_path

    def _run_subprocess(
        self,
        args: list[str],
        cwd: Optional[Path] = None,
        timeout: float = 120,
        input_text: Optional[str] = None,
        cancellation_event: Optional[threading.Event] = None,
    ) -> tuple[int, str, str]:
        """
        Run a subprocess with the given args list.
        Returns (returncode, stdout, stderr).
        Always uses argument list — never a shell string (ADR-010 injection rule).
        """
        exe = self._exe()
        if exe is None:
            return -1, "", f"{self._EXECUTABLE!r} not found on PATH"

        cmd = [exe] + args
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        try:
            process = subprocess.Popen(
                cmd,
                cwd=str(cwd) if cwd else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                env={**os.environ, "PATH": self._extended_path()},
                creationflags=creationflags,
                start_new_session=(os.name != "nt"),
            )
            deadline = time.monotonic() + timeout
            pending_input = input_text
            while True:
                if cancellation_event and cancellation_event.is_set():
                    self._terminate_process_tree(process)
                    process.communicate()
                    return -3, "", "Cancelled by request."
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._terminate_process_tree(process)
                    process.communicate()
                    return -2, "", f"Timed out after {timeout}s."
                try:
                    stdout, stderr = process.communicate(
                        input=pending_input,
                        timeout=min(0.2, remaining),
                    )
                    return process.returncode, stdout or "", stderr or ""
                except subprocess.TimeoutExpired:
                    pending_input = None
                    continue
        except KeyboardInterrupt:
            if "process" in locals() and process.poll() is None:
                self._terminate_process_tree(process)
                process.communicate()
            return -3, "", "Cancelled by user (Ctrl+C)."
        except subprocess.TimeoutExpired:
            return -2, "", f"Timeout after {timeout}s"
        except FileNotFoundError:
            return -1, "", f"Executable not found: {exe}"
        except Exception as exc:
            if "process" in locals() and process.poll() is None:
                self._terminate_process_tree(process)
                process.communicate()
            return -1, "", str(exc)

    @staticmethod
    def _terminate_process_tree(process: subprocess.Popen) -> None:
        """Stop the launched process and its descendants where the OS supports it."""
        if process.poll() is not None:
            return
        if os.name == "nt":
            try:
                result = subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if result.returncode != 0 and process.poll() is None:
                    process.kill()
                return
            except (OSError, subprocess.TimeoutExpired):
                process.kill()
                return
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                process.kill()

    @staticmethod
    def _result_from_subprocess(
        task: Task,
        agent: str,
        returncode: int,
        stdout: str,
        stderr: str,
    ) -> AgentResult:
        if returncode == 0:
            return AgentResult(
                task_id=task.task_id,
                agent=agent,
                success=True,
                output=stdout.strip() or None,
            )
        if returncode == -2:
            failure_kind = AgentFailureKind.timeout
        elif returncode == -3:
            failure_kind = AgentFailureKind.cancelled
        elif returncode == -1:
            failure_kind = AgentFailureKind.unavailable
        else:
            failure_kind = AgentFailureKind.execution_error
        return AgentResult(
            task_id=task.task_id,
            agent=agent,
            success=False,
            output=stdout.strip() or None,
            error=stderr.strip() or f"Agent process exited with code {returncode}.",
            failure_kind=failure_kind,
        )

    def _extended_path(self) -> str:
        """
        Return a PATH string that merges the current process PATH with the
        user-level PATH entries, so subprocesses can find all user-installed tools.
        """
        current = os.environ.get("PATH", "")
        user_dirs = _user_path_dirs()
        extra = ";".join(d for d in user_dirs if d not in current)
        return f"{current};{extra}" if extra else current

    # ------------------------------------------------------------------
    # Abstract interface (ADR-005)
    # ------------------------------------------------------------------

    @abstractmethod
    def run(
        self,
        task: Task,
        cwd: Optional[Path] = None,
        approved_actions: Optional[set] = None,
        cancellation_event: Optional[threading.Event] = None,
    ) -> AgentResult:
        """
        Execute a task non-interactively.
        Must check Warden before any write/execute/push/delete (enforced in Phase 5).
        """
        ...

    def _authorize_agent_actions(
        self,
        task: Task,
        cwd: Optional[Path] = None,
        approved_actions: Optional[set] = None,
    ) -> Optional[str]:
        """Gate the broad command/write capabilities exposed by current CLIs."""
        from nexus.models.warden import ActionCategory, PermissionRequest, PermissionState
        from nexus.core.warden.engine import WardenEngine
        from nexus.core.warden.audit import log_warden_evaluation
        from nexus.core.memory import Memory
        from nexus.core.warden.prompt import prompt_approval

        root = cwd or Path(".")
        warden = WardenEngine(root)
        for action in (ActionCategory.execute_commands, ActionCategory.write_source):
            if approved_actions and action in approved_actions:
                continue
            request = PermissionRequest(
                agent=self.NAME,
                action_category=action,
                description=task.description,
                task_id=task.task_id,
            )
            result = warden.evaluate(request)
            try:
                if (root / ".nexus").exists():
                    log_warden_evaluation(Memory(root), request, result)
            except Exception:
                pass
            if result.state == PermissionState.deny:
                return f"BLOCKED by Warden ({action.value}): {result.reason}"
            if result.state == PermissionState.approval:
                approved, session_grant = prompt_approval(request)
                if not approved:
                    return f"BLOCKED by Warden ({action.value}): approval declined."
                if session_grant and task.task_id:
                    warden.grant_session_approval(task.task_id, action)
        return None

    @abstractmethod
    def status(self) -> AgentStatus:
        """Return Ready / Installed / Unreachable with version info where available."""
        ...

    @abstractmethod
    def capabilities(self) -> AgentCapabilities:
        """Return the verified capability profile for this agent."""
        ...

    def check_warden_permission(
        self,
        action_category: ActionCategory,
        description: str,
        task_id: Optional[str] = None,
        cwd: Optional[Path] = None,
    ) -> PermissionResult:
        """
        Check Warden security policy for an action before execution (ADR-002, ADR-012).
        Logs evaluation to memory audit trail.
        """
        from nexus.core.warden.engine import WardenEngine
        from nexus.core.warden.audit import log_warden_evaluation
        from nexus.models.warden import PermissionRequest
        from nexus.core.memory import Memory

        root = cwd or Path(".")
        engine = WardenEngine(root)
        request = PermissionRequest(
            agent=self.NAME,
            action_category=action_category,
            description=description,
            task_id=task_id,
        )
        result = engine.evaluate(request)

        # Log audit trail if .nexus directory exists
        try:
            mem = Memory(root)
            log_warden_evaluation(mem, request, result)
        except Exception:
            pass

        return result

    def run_task(
        self,
        description: str,
        task_id: Optional[str] = None,
        cwd: Optional[Path] = None,
        approved_actions: Optional[set] = None,
        timeout_seconds: int = 300,
        cancellation_event: Optional[threading.Event] = None,
    ) -> AgentResult:
        """
        Execute a task step using this agent adapter.

        Pipeline:
        1. Pre-check Warden permission for this action.
        2. Build a Task model from the description.
        3. Attempt headless CLI execution if agent binary is installed.
        4. Return the adapter result, or a clear unavailable/failure message.
        """
        from nexus.models.warden import ActionCategory
        from nexus.models.task import Task

        root = cwd or Path(".")

        # Agent CLIs can both execute commands and modify files. Until the adapter
        # can report individual actions, require approval for both capabilities.
        task = Task(
            task_id=task_id or f"task-{self.NAME}-auto",
            description=description,
            assigned_agent=self.NAME,
            timeout_seconds=timeout_seconds,
        )
        blocked = self._authorize_agent_actions(task, root, approved_actions)
        if blocked:
            return AgentResult(
                task_id=task.task_id,
                agent=self.NAME,
                success=False,
                error=blocked,
                failure_kind=AgentFailureKind.permission_denied,
            )

        # Each adapter reports unavailable tools and execution errors using the
        # same AgentResult contract; callers should never infer status from prose.
        return self.run(
            task,
            cwd=root,
            approved_actions={ActionCategory.execute_commands, ActionCategory.write_source},
            cancellation_event=cancellation_event,
        )

    def _execute_agentic_code_synthesis(
        self,
        description: str,
        root: Path,
        task_id: Optional[str],
    ) -> str:
        """Legacy entry point retained for callers; never writes directly.

        Model-generated content must be returned as a proposal and applied via
        an approved patch workflow. That workflow is not implemented yet.
        """
        return f"[{self.LABEL}] Direct LLM file writes are disabled; no changes were made."

    # ------------------------------------------------------------------
    # Convenience
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} name={self.NAME!r}>"
