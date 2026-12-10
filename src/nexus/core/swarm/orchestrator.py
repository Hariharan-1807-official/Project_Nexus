"""
Swarm Orchestrator — Production-grade multi-agent execution pipeline.

Enforces Warden security policy, dispatches tasks to registered Agent Adapters,
logs structured inter-agent handoff records to `.nexus/memory/agent-handoffs.jsonl`,
and provides Rich live progress output so users see every step executing.
"""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Optional

from rich.console import Console
from rich.table import Table
from rich import box

from nexus.models.planner import MissionPlan, SwarmResult, StepStatus, ReviewArtifact, ReviewVerdict
from nexus.core.warden import WardenEngine, PermissionRequest, PermissionState
from nexus.core.warden.prompt import prompt_approval
from nexus.core.review.reviewer import perform_review
from nexus.core.review.evidence import collect_mission_diff
from nexus.core.memory import Memory
from nexus.core.missions import MissionStore
from nexus.core.swarm.contracts import resolve_step_agent, validate_mission_plan
from nexus.core.swarm.verification import (
    establish_execution_baseline,
    run_project_checks,
    verify_mission_changes,
)
from nexus.models.agent import AgentFailureKind
from nexus.models.warden import ActionCategory
from nexus.agents import REGISTRY

console = Console()


def _authorize_project_check(
    warden: WardenEngine,
    memory: Optional[Memory],
    mission_id: str,
    name: str,
    command: list[str],
) -> tuple[bool, str]:
    request = PermissionRequest(
        agent="nexus",
        action_category=ActionCategory.execute_commands,
        description=f"Run configured project check '{name}': {command!r}",
        task_id=mission_id,
    )
    result = warden.evaluate(request)
    if memory:
        from nexus.core.warden.audit import log_warden_evaluation
        log_warden_evaluation(memory, request, result)
    if result.state == PermissionState.deny:
        return False, result.reason
    if result.state == PermissionState.allow:
        return True, result.reason
    approved, session_grant = prompt_approval(request)
    if approved and session_grant:
        warden.grant_session_approval(mission_id, ActionCategory.execute_commands)
    return approved, "Approved by user." if approved else "Approval declined."


def execute_swarm_plan(
    plan: MissionPlan,
    root: Path,
    cancellation_event: Optional[threading.Event] = None,
) -> SwarmResult:
    """
    Execute a multi-step MissionPlan through real Swarm Orchestration.

    Pipeline (visible to user):
    1. Display mission overview table.
    2. For each step:
       a. Show step header with agent name and description.
       b. Pre-check Warden permission — print decision.
       c. Resolve registered agent instance from REGISTRY.
       d. Run real agent CLI execution via agent.run_task().
       e. Print step result (success/failure/blocked).
       f. Log inter-agent handoff when agent switches.
    3. Trigger live git diff peer review (agent-to-agent interaction).
    4. Print final summary table.
    """
    warden = WardenEngine(root)
    mem = Memory(root) if (root / ".nexus").exists() else None
    mission_store = MissionStore(root)
    establish_execution_baseline(plan, root)
    mission_store.save_plan(plan, status="running")

    contract_issues = validate_mission_plan(plan)
    if contract_issues:
        summary = "Plan rejected before agent execution: " + " ".join(contract_issues)
        console.print(f"[bold red]✗ Plan validation failed:[/bold red] {summary}")
        result = SwarmResult(
            mission_id=plan.mission_id,
            status=StepStatus.failed,
            steps_completed=0,
            total_steps=len(plan.steps),
            handoffs_logged=0,
            summary=summary,
        )
        mission_store.save_result(result)
        return result

    completed_count = 0
    mission_cancelled = False
    handoffs_count = 0
    last_agent: Optional[str] = None
    last_output: str = ""
    step_results: list[tuple[str, str, str]] = []  # (step_desc, agent, status)

    total = len(plan.steps)

    console.print()
    console.print(f"[bold cyan]━━━ Swarm Pipeline: {plan.goal} ━━━[/bold cyan]")
    console.print(f"[dim]Mission ID: {plan.mission_id} | Steps: {total}[/dim]")
    console.print()

    for i, step in enumerate(plan.steps, 1):
        if step.status == StepStatus.completed:
            completed_count += 1
            last_agent = step.preferred_agent.lower()
            last_output = step.output_summary or ""
            continue
        step.status = StepStatus.in_progress
        mission_store.save_plan(plan, status="running")
        agent_name, route_message = resolve_step_agent(step, REGISTRY)
        if agent_name is None:
            step.status = StepStatus.failed
            step.output_summary = route_message
            console.print(f"  [red]✗ Routing failed:[/red] {route_message}")
            step_results.append((step.description[:40], step.preferred_agent, "✗ no suitable agent"))
            mission_store.save_plan(plan, status="failed")
            break
        if agent_name != step.preferred_agent.lower():
            console.print(f"  [cyan]↪ Routing:[/cyan] {route_message}")
            step.preferred_agent = agent_name
        agent_name = agent_name.lower()

        # ── Step header ────────────────────────────────────────────────
        console.print(
            f"[bold yellow]▶ Step {i}/{total}:[/bold yellow] "
            f"[bold]{step.description}[/bold]"
        )
        console.print(
            f"  [dim]Agent:[/dim] [cyan]{agent_name}[/cyan] | "
            f"[dim]Action:[/dim] {step.action_category.value}"
        )

        # ── Resolve real Agent from REGISTRY ───────────────────────────
        agent_cls = REGISTRY.get(agent_name)

        # ── Warden Pre-check ───────────────────────────────────────────
        req = PermissionRequest(
            agent=agent_name,
            action_category=step.action_category,
            description=step.description,
            task_id=plan.mission_id,
        )
        res = warden.evaluate(req)

        is_allowed = res.allowed
        if res.state == PermissionState.approval:
            approved, session_grant = prompt_approval(req)
            if approved:
                is_allowed = True
                if session_grant:
                    warden.grant_session_approval(plan.mission_id, step.action_category)

        if is_allowed:
            if res.allowed:
                console.print("  [green]🛡️ Warden: ALLOWED[/green] [dim](policy: allow)[/dim]")
            else:
                console.print("  [green]🛡️ Warden: APPROVED[/green] [dim](user decision)[/dim]")

            # ── Execute step via Agent Adapter ─────────────────────────
            if agent_cls:
                agent_instance = agent_cls()
                with console.status(
                    f"  [dim]Running {agent_name}…[/dim]",
                    spinner="dots",
                ):
                    agent_result = agent_instance.run_task(
                        step.description,
                        task_id=plan.mission_id,
                        cwd=root,
                        approved_actions={step.action_category},
                        cancellation_event=cancellation_event,
                    )
                blocked = bool(agent_result.error and "BLOCKED by Warden" in agent_result.error)
                execution_failed = not agent_result.success
                step.output_summary = (
                    agent_result.output or agent_result.error or "Agent returned no details."
                )
                result_text = (
                    agent_result.error if execution_failed else agent_result.output
                ) or "Agent completed with no output."
                console.print(f"  [{'yellow' if blocked else 'red' if execution_failed else 'green'}]{'⏸' if blocked else '✗' if execution_failed else '✓'}[/{'yellow' if blocked else 'red' if execution_failed else 'green'}] [{agent_result.agent}] {result_text[:240]}")
                if execution_failed:
                    mission_cancelled = agent_result.failure_kind == AgentFailureKind.cancelled
                    step.status = StepStatus.failed
                    mission_store.save_plan(plan, status="failed")
                    step_results.append((
                        step.description[:40],
                        agent_name,
                        "⏸ cancelled" if agent_result.failure_kind == AgentFailureKind.cancelled
                        else "⏸ blocked" if blocked else "✗ failed",
                    ))
                    break
            else:
                step.status = StepStatus.failed
                step.output_summary = f"No adapter registered for '{agent_name}'; step was not executed."
                console.print(f"  [red]✗[/red] {step.output_summary}")
                step_results.append((step.description[:40], agent_name, "✗ failed"))
                mission_store.save_plan(plan, status="failed")
                break

            step.status = StepStatus.completed
            completed_count += 1
            last_output = step.output_summary or ""
            step_results.append((step.description[:40], agent_name, "✓ completed"))
            mission_store.save_plan(plan, status="running")

            # ── Log handoff if switching agents ────────────────────────
            if mem and last_agent and last_agent != agent_name:
                mem.log_handoff(
                    from_agent=last_agent,
                    to_agent=agent_name,
                    task_id=plan.mission_id,
                    summary=f"Handoff: '{step.description[:60]}'",
                )
                handoffs_count += 1
                console.print(
                    f"  [magenta]↗ Handoff:[/magenta] "
                    f"[cyan]{last_agent}[/cyan] → [cyan]{agent_name}[/cyan]"
                )

            last_agent = agent_name

        elif res.state == PermissionState.deny:
            step.status = StepStatus.failed
            step.output_summary = f"Blocked by Warden policy: {res.reason}"
            console.print(f"  [red]✗ Warden: DENIED[/red] — {res.reason}")
            step_results.append((step.description[:40], agent_name, "✗ denied"))
            mission_store.save_plan(plan, status="failed")
            break

        else:
            # Approval was declined; stop before running the agent.
            step.status = StepStatus.failed
            step.output_summary = f"Approval declined for {step.action_category.value}; no execution performed."
            console.print(
                f"  [yellow]⏸ Warden: APPROVAL DECLINED[/yellow] — "
                f"{step.action_category.value}; execution stopped."
            )
            step_results.append((step.description[:40], agent_name, "⏸ needs approval"))
            mission_store.save_plan(plan, status="failed")
            break

        console.print()  # spacing between steps

    project_checks = []
    expects_source_changes = any(
        step.action_category == ActionCategory.write_source for step in plan.steps
    )
    if expects_source_changes and completed_count == len(plan.steps) and not mission_cancelled:
        project_checks = run_project_checks(
            root,
            plan.baseline_check_config_fingerprint,
            lambda name, command: _authorize_project_check(
                warden, mem, plan.mission_id, name, command
            ),
        )
    verification = verify_mission_changes(plan, root, project_checks=project_checks)
    console.print(f"[bold]Verification:[/bold] {verification.summary}")
    if verification.changed_files:
        console.print(f"[dim]Changed files: {', '.join(verification.changed_files)}[/dim]")
    for check in verification.checks:
        color = "green" if check.status == "passed" else "red" if check.status == "failed" else "yellow"
        console.print(f"  [{color}]{check.status.upper()}[/{color}] {check.summary}")
    if verification.overlapping_preexisting_files:
        console.print(
            "[yellow]Pre-existing files overlap with mission work:[/yellow] "
            + ", ".join(verification.overlapping_preexisting_files)
        )
    overall_status = (
        StepStatus.completed
        if completed_count == len(plan.steps) and verification.can_complete
        else StepStatus.failed
    )

    # ── Trigger live peer review if at least 1 step completed ──────────
    review_art: Optional[ReviewArtifact] = None
    if (
        completed_count > 0
        and last_agent
        and not mission_cancelled
        and verification.can_complete
        and verification.changed_files
        and not verification.overlapping_preexisting_files
    ):
        console.print("[bold yellow]▶ Peer Review Phase[/bold yellow]")

        # Determine reviewer (different agent from last executor)
        from nexus.core.review.reviewer import _REVIEWER_PAIRING
        reviewer_name = _REVIEWER_PAIRING.get(last_agent, "antigravity")
        console.print(
            f"  [dim]Author:[/dim] [cyan]{last_agent}[/cyan] | "
            f"[dim]Reviewer:[/dim] [cyan]{reviewer_name}[/cyan]"
        )

        with console.status(
            f"  [dim]{reviewer_name} reviewing changes…[/dim]",
            spinner="dots",
        ):
            review_diff, review_error = collect_mission_diff(root, verification.changed_files)
            if review_diff:
                review_art = perform_review(
                    author_agent=last_agent,
                    summary_of_changes=last_output,
                    task_id=plan.mission_id,
                    root=root,
                    diff_text=review_diff,
                    changed_files=verification.changed_files,
                )
            else:
                review_art = ReviewArtifact(
                    review_id=f"review-unavailable-{plan.mission_id}",
                    task_id=plan.mission_id,
                    author_agent=last_agent,
                    reviewer_agent=reviewer_name,
                    verdict=ReviewVerdict.comment,
                    feedback=f"Peer review unavailable: {review_error or 'mission diff could not be collected'}",
                    review_status="unavailable",
                    evidence_status="unavailable",
                    changed_files=verification.changed_files,
                )

        verdict_style = "green" if review_art.verdict.value == "approve" else "yellow"
        console.print(
            f"  [{verdict_style}]Review Verdict: "
            f"{review_art.verdict.value.upper()}[/{verdict_style}]"
        )
        console.print(f"  [dim]Feedback:[/dim] {review_art.feedback[:120]}")
        for finding in review_art.findings:
            console.print(
                f"  [yellow]{finding.file}:{finding.line} [{finding.severity}][/yellow] "
                f"{finding.issue} — {finding.recommendation}"
            )

        if mem:
            mem.log_handoff(
                from_agent=last_agent,
                to_agent=review_art.reviewer_agent,
                task_id=plan.mission_id,
                summary=f"Peer review: {review_art.verdict.value}",
            )
            handoffs_count += 1
    elif mission_cancelled:
        console.print("[yellow]Peer review skipped because the mission was cancelled.[/yellow]")
    elif not verification.changed_files or verification.overlapping_preexisting_files:
        console.print("[yellow]Peer review skipped because mission-specific diff evidence is unavailable.[/yellow]")

    # ── Final summary table ────────────────────────────────────────────
    console.print()
    table = Table(
        title="Swarm Execution Summary",
        box=box.ROUNDED,
        show_header=True,
        header_style="bold cyan",
    )
    table.add_column("Step", style="dim", width=42)
    table.add_column("Agent", style="cyan")
    table.add_column("Result")

    for desc, agent, result in step_results:
        color = "green" if "✓" in result else ("red" if "✗" in result else "yellow")
        table.add_row(desc, agent, f"[{color}]{result}[/{color}]")

    console.print(table)

    result = SwarmResult(
        mission_id=plan.mission_id,
        status=overall_status,
        steps_completed=completed_count,
        total_steps=len(plan.steps),
        handoffs_logged=handoffs_count,
        review_artifact=review_art,
        verification=verification,
        summary=(
            f"Swarm pipeline completed {completed_count}/{total} steps "
            f"for mission {plan.mission_id}; verification: {verification.summary}"
        ),
    )
    mission_store.save_result(result)
    return result
