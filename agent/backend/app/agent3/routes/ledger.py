"""Project-level 5-object engineering ledger HTTP endpoints."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from app.agent3.ledger.repo import SQLiteLedgerRepo
from app.agent3.ledger.service import LedgerService
from app.agent3.routes.context import ctx


def _service(request: Request) -> LedgerService:
    state, _ = ctx(request)
    return LedgerService(SQLiteLedgerRepo(state.database), state)


def _run(fn) -> dict[str, Any]:
    try:
        return fn()
    except (ValueError, ValidationError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def build_router() -> APIRouter:
    router = APIRouter()

    @router.get("/ledger")
    def get_ledger(project_id: str, request: Request) -> dict[str, Any]:
        return _run(lambda: _service(request).report(project_id))

    @router.post("/ledger/update")
    def update_ledger(project_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        return _run(lambda: _service(request).update(project_id, body))

    @router.post("/ledger/buildup")
    def buildup_ledger(project_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        return _run(lambda: _service(request).buildup(project_id, body))

    @router.post("/ledger/screen")
    def screen_ledger(project_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        return _run(lambda: _service(request).screen(project_id, body))

    @router.post("/ledger/tradeoff")
    def tradeoff_ledger(project_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        return _run(lambda: _service(request).tradeoff(project_id, body))

    @router.post("/ledger/airfoil")
    def airfoil_ledger(project_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        return _run(lambda: _service(request).airfoil(project_id, body))

    @router.post("/ledger/loads-weight")
    def loads_weight_ledger(project_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        return _run(lambda: _service(request).loads_weight(project_id, body))

    @router.post("/ledger/dynamics")
    def dynamics_ledger(project_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        return _run(lambda: _service(request).dynamics(project_id, body))

    @router.post("/ledger/performance")
    def performance_ledger(project_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        return _run(lambda: _service(request).performance(project_id, body))

    @router.post("/ledger/sweep")
    def sweep_ledger(project_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        return _run(lambda: _service(request).sweep(project_id, body))

    @router.post("/ledger/bind")
    def bind_ledger(project_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        return _run(lambda: _service(request).bind(project_id, body))

    @router.post("/ledger/external-csv")
    def import_csv_ledger(project_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        return _run(lambda: _service(request).import_csv(project_id, body))

    @router.post("/ledger/rollback")
    def rollback_ledger(project_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        return _run(lambda: _service(request).rollback(project_id, body))

    @router.get("/ledger/compare")
    def compare_ledger_nodes(
        project_id: str, candidate_a: str, candidate_b: str, request: Request
    ) -> dict[str, Any]:
        return _run(lambda: _service(request).compare_nodes(project_id, candidate_a, candidate_b))

    return router
