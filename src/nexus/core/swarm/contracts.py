"""Preflight validation for plans before they cross into agent execution."""

from __future__ import annotations

from nexus.agents import REGISTRY, Agent
from nexus.models.agent import AgentStatus, InvocationMode
from nexus.models.planner import MissionPlan, TaskStep
from nexus.models.warden import ActionCategory


def validate_mission_plan(plan: MissionPlan) -> list[str]:
    """Return actionable contract violations; an empty list means executable shape."""
    issues: list[str] = []
    if not plan.mission_id.strip():
        issues.append("Mission ID must not be empty.")
    if not plan.goal.strip():
        issues.append("Mission goal must not be empty.")
    if not plan.steps:
        issues.append("Mission must contain at least one step.")

    seen_ids: set[str] = set()
    for index, step in enumerate(plan.steps, start=1):
        label = f"Step {index}"
        if not step.step_id.strip():
            issues.append(f"{label} has an empty step ID.")
        elif step.step_id in seen_ids:
            issues.append(f"{label} duplicates step ID '{step.step_id}'.")
        seen_ids.add(step.step_id)

        if not step.description.strip():
            issues.append(f"{label} has an empty description.")

        agent_name = step.preferred_agent.strip().lower()
        if agent_name not in REGISTRY:
            issues.append(
                f"{label} names unknown agent '{step.preferred_agent}'. "
                f"Available agents: {', '.join(sorted(REGISTRY))}."
            )
        elif REGISTRY[agent_name].NAME.lower() != agent_name:
            issues.append(
                f"Agent registry entry '{agent_name}' does not match its adapter name."
            )

    return issues


def resolve_step_agent(
    step: TaskStep,
    registry: dict[str, type[Agent]] | None = None,
) -> tuple[str | None, str]:
    """Select a ready headless agent that declares the capability this step needs."""
    candidates = registry if registry is not None else REGISTRY
    preferred = step.preferred_agent.strip().lower()
    required_capability = {
        ActionCategory.read_source: "repo_reasoning",
        ActionCategory.write_source: "multi_file_edit",
        ActionCategory.execute_commands: "terminal_access",
        ActionCategory.git_push: "terminal_access",
        ActionCategory.delete_files: "terminal_access",
        ActionCategory.network: "terminal_access",
    }[step.action_category]

    ordered_names = [preferred] + sorted(name for name in candidates if name != preferred)
    unavailable: list[str] = []
    for name in ordered_names:
        agent_cls = candidates.get(name)
        if agent_cls is None:
            continue
        try:
            agent = agent_cls()
            capabilities = agent.capabilities()
            if capabilities.invocation_mode == InvocationMode.ide_only:
                unavailable.append(f"{name} is IDE-only")
                continue
            if not getattr(capabilities, required_capability):
                unavailable.append(f"{name} lacks {required_capability}")
                continue
            if agent.status() != AgentStatus.ready:
                unavailable.append(f"{name} is not ready")
                continue
            if name == preferred:
                return name, f"Selected preferred agent '{name}'."
            return name, (
                f"Preferred agent '{preferred}' is unavailable or lacks "
                f"{required_capability}; routed to ready agent '{name}'."
            )
        except Exception as exc:
            unavailable.append(f"{name} could not be checked ({exc})")

    detail = "; ".join(unavailable) or "No registered agents are available."
    return None, f"No ready agent supports {required_capability} for this step. {detail}"
