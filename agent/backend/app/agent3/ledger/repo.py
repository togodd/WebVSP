"""Ledger persistence port and serialized SQLite adapter."""
import json
from collections.abc import Callable
from typing import Protocol

from app.agent3.models import utcnow
from app.store.sqlite_store import Database


def empty_ledger():
    return {
        "version": 0, "baseline": None, "vehicle_profile": None,
        "specs": {}, "evidence": {}, "mission": None, "load_cases": [],
        "constraint_envelope": None, "weight_balance": None, "buildup": None,
        "mission_closure": None, "airfoil_studies": [], "loads_weight": None,
        "dynamics": None, "performance": None, "parameter_sweep": None,
        "external_curves": [], "tradeoff": None, "design_tree": [],
    }


class LedgerRepo(Protocol):
    def read(self, project_id: str) -> dict: ...
    def change(
        self, project_id: str, edit: Callable[[dict], None], *, expected_version: int | None = None
    ) -> dict: ...


class SQLiteLedgerRepo:
    def __init__(self, database: Database):
        self.database = database

    def read(self, project_id: str) -> dict:
        with self.database.transaction() as connection:
            return self._read(connection, project_id)

    @staticmethod
    def _read(connection, project_id):
        row = connection.execute("SELECT payload FROM design_ledgers WHERE project_id=?", (project_id,)).fetchone()
        return {**empty_ledger(), **json.loads(row["payload"])} if row else empty_ledger()

    def change(
        self, project_id: str, edit: Callable[[dict], None], *, expected_version: int | None = None
    ) -> dict:
        with self.database.transaction() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = self._read(connection, project_id)
            if expected_version is not None and current["version"] != expected_version:
                raise ValueError(
                    f"Ledger version conflict (expected {expected_version}, current {current['version']}). "
                    "Read the project ledger before mutating."
                )
            before = json.dumps(current, sort_keys=True)
            edit(current)
            if json.dumps(current, sort_keys=True) != before:
                current["version"] += 1
                connection.execute(
                    """INSERT INTO design_ledgers (project_id,payload,updated_at) VALUES (?,?,?)
                    ON CONFLICT(project_id) DO UPDATE SET payload=excluded.payload, updated_at=excluded.updated_at""",
                    (project_id, json.dumps(current, allow_nan=False), utcnow().isoformat()),
                )
            return current
