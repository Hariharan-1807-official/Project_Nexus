"""Durable mission state and append-only mission event history."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from nexus.models.planner import MissionPlan, SwarmResult


class MissionStore:
    """Transactional SQLite store for mission snapshots and state transitions."""

    def __init__(self, project_root: Path) -> None:
        self.root = project_root.resolve()
        self.path = self.root / ".nexus" / "missions.sqlite3"

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS missions (
                mission_id TEXT PRIMARY KEY,
                goal TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                plan_json TEXT NOT NULL,
                result_json TEXT,
                error TEXT
            );
            CREATE TABLE IF NOT EXISTS mission_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                mission_id TEXT NOT NULL REFERENCES missions(mission_id),
                occurred_at TEXT NOT NULL,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_mission_events_mission
                ON mission_events(mission_id, event_id);
            """
        )
        return db

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)

    def _event(self, db: sqlite3.Connection, mission_id: str, event_type: str, payload: Any) -> None:
        db.execute(
            "INSERT INTO mission_events(mission_id, occurred_at, event_type, payload_json) VALUES (?, ?, ?, ?)",
            (mission_id, self._now(), event_type, self._json(payload)),
        )

    def create(self, plan: MissionPlan, status: str = "planned") -> dict[str, Any]:
        now = self._now()
        snapshot = plan.model_dump(mode="json")
        with self._connect() as db:
            db.execute(
                "INSERT INTO missions(mission_id, goal, status, created_at, updated_at, plan_json) VALUES (?, ?, ?, ?, ?, ?)",
                (plan.mission_id, plan.goal, status, now, now, self._json(snapshot)),
            )
            self._event(db, plan.mission_id, "mission_created", {"status": status, "goal": plan.goal})
        record = self.get(plan.mission_id)
        assert record is not None
        return record

    def save_plan(self, plan: MissionPlan, status: Optional[str] = None) -> None:
        now = self._now()
        snapshot = plan.model_dump(mode="json")
        with self._connect() as db:
            row = db.execute("SELECT mission_id FROM missions WHERE mission_id = ?", (plan.mission_id,)).fetchone()
            if row is None:
                db.execute(
                    "INSERT INTO missions(mission_id, goal, status, created_at, updated_at, plan_json) VALUES (?, ?, ?, ?, ?, ?)",
                    (plan.mission_id, plan.goal, status or "planned", now, now, self._json(snapshot)),
                )
                self._event(db, plan.mission_id, "mission_created", {"status": status or "planned", "goal": plan.goal})
                return
            if status is None:
                db.execute(
                    "UPDATE missions SET goal = ?, updated_at = ?, plan_json = ? WHERE mission_id = ?",
                    (plan.goal, now, self._json(snapshot), plan.mission_id),
                )
            else:
                db.execute(
                    "UPDATE missions SET goal = ?, status = ?, updated_at = ?, plan_json = ? WHERE mission_id = ?",
                    (plan.goal, status, now, self._json(snapshot), plan.mission_id),
                )
            self._event(
                db,
                plan.mission_id,
                "plan_updated",
                {
                    "status": status,
                    "steps": [
                        {
                            "step_id": step.step_id,
                            "status": step.status.value,
                            "agent": step.preferred_agent,
                            "output_summary": step.output_summary,
                        }
                        for step in plan.steps
                    ],
                },
            )

    def set_status(self, mission_id: str, status: str, *, error: Optional[str] = None) -> None:
        with self._connect() as db:
            result = db.execute(
                "UPDATE missions SET status = ?, updated_at = ?, error = ? WHERE mission_id = ?",
                (status, self._now(), error, mission_id),
            )
            if result.rowcount == 0:
                raise KeyError(f"Unknown mission: {mission_id}")
            self._event(db, mission_id, "status_changed", {"status": status, "error": error})

    def save_result(self, result: SwarmResult) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE missions SET status = ?, updated_at = ?, result_json = ? WHERE mission_id = ?",
                (result.status.value, self._now(), self._json(result.model_dump(mode="json")), result.mission_id),
            )
            self._event(db, result.mission_id, "mission_finished", result.model_dump(mode="json"))

    def get(self, mission_id: str) -> Optional[dict[str, Any]]:
        if not self.path.exists():
            return None
        with self._connect() as db:
            row = db.execute("SELECT * FROM missions WHERE mission_id = ?", (mission_id,)).fetchone()
            if row is None:
                return None
            record = dict(row)
            record["plan"] = json.loads(record.pop("plan_json"))
            result_json = record.pop("result_json")
            record["result"] = json.loads(result_json) if result_json else None
            record["events"] = self.events(mission_id, db=db)
            return record

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        with self._connect() as db:
            rows = db.execute(
                "SELECT mission_id, goal, status, created_at, updated_at FROM missions ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 500)),),
            ).fetchall()
            return [dict(row) for row in rows]

    def events(self, mission_id: str, *, db: Optional[sqlite3.Connection] = None) -> list[dict[str, Any]]:
        if db is None and not self.path.exists():
            return []
        if db is not None:
            rows = db.execute(
                "SELECT event_id, occurred_at, event_type, payload_json FROM mission_events WHERE mission_id = ? ORDER BY event_id",
                (mission_id,),
            ).fetchall()
            return [self._decode_event(row) for row in rows]
        with self._connect() as connection:
            return self.events(mission_id, db=connection)

    @staticmethod
    def _decode_event(row: sqlite3.Row) -> dict[str, Any]:
        event = dict(row)
        event["payload"] = json.loads(event.pop("payload_json"))
        return event
