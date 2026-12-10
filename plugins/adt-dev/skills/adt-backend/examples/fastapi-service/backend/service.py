"""Example custom backend service running on custom-service-pod (FastAPI APIRouter + AuthContext)."""

from __future__ import annotations

from typing import Any


def compute_grade_stats(values: list[float]) -> dict[str, Any]:
    """Pure computation helper (unit-testable with zero framework dependencies)."""
    cleaned = [float(v) for v in values]
    count = len(cleaned)
    total = sum(cleaned)
    avg = total / count if count else 0.0
    return {
        "count": count,
        "sum": round(total, 4),
        "average": round(avg, 4),
        "min": round(min(cleaned), 4) if count else None,
        "max": round(max(cleaned), 4) if count else None,
    }


try:
    from fastapi import APIRouter, HTTPException, Request
    from pydantic import BaseModel

    router = APIRouter()

    class CalculateRequest(BaseModel):
        values: list[float] = []

    @router.get("/health")
    async def health(request: Request):
        auth = request.state.auth
        return {
            "ok": True,
            "org_id": auth.org_id,
            "plugin_id": auth.plugin_id,
            "build_hash": auth.build_hash,
        }

    @router.post("/calculate")
    async def calculate(request: Request, body: CalculateRequest):
        if len(body.values) > 10_000:
            raise HTTPException(status_code=400, detail="At most 10,000 values are allowed per request.")
        auth = request.state.auth
        stats = compute_grade_stats(body.values)
        return {
            **stats,
            "org_id": auth.org_id,
            "computed_by": auth.user_email or auth.user_id,
        }
except ImportError:  # Allows pure-helper unit tests on minimal host Python without FastAPI
    router = None  # type: ignore[assignment]
