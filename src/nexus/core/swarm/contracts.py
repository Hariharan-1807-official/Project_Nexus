"""Preflight validation for plans before they cross into agent execution."""

from __future__ import annotations

from nexus.agents import REGISTRY
from nexus.models.planner import MissionPlan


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
