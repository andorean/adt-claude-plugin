"""Local unit tests for backend/service.py (pure helpers + optional FastAPI ASGI test)."""

from __future__ import annotations

import asyncio
import types
import unittest

from backend.service import compute_grade_stats, router


class TestOreCalcService(unittest.TestCase):
    def test_compute_grade_stats(self) -> None:
        stats = compute_grade_stats([1.2, 1.8, 2.4])
        self.assertEqual(stats["count"], 3)
        self.assertAlmostEqual(stats["sum"], 5.4)
        self.assertAlmostEqual(stats["average"], 1.8)
        self.assertAlmostEqual(stats["min"], 1.2)
        self.assertAlmostEqual(stats["max"], 2.4)

    def test_compute_grade_stats_empty(self) -> None:
        stats = compute_grade_stats([])
        self.assertEqual(stats, {"count": 0, "sum": 0.0, "average": 0.0, "min": None, "max": None})

    def test_asgi_routes_if_fastapi_installed(self) -> None:
        try:
            import httpx
            from fastapi import FastAPI, Request
        except ImportError:
            self.skipTest("fastapi/httpx not installed in local host Python")

        assert router is not None
        app = FastAPI()

        @app.middleware("http")
        async def inject_auth(request: Request, call_next):
            request.state.auth = types.SimpleNamespace(
                org_id="andorean",
                user_id="dev@andorean.com",
                user_email="dev@andorean.com",
                roles=[("admin", "*")],
                permissions=[],
                plugin_id="ore_calc",
                build_hash="local-test",
            )
            return await call_next(request)

        app.include_router(router)

        async def _call():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r1 = await client.get("/health")
                r2 = await client.post("/calculate", json={"values": [2.0, 4.0]})
                return r1, r2

        r1, r2 = asyncio.run(_call())
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["org_id"], "andorean")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["average"], 3.0)


if __name__ == "__main__":
    unittest.main()
