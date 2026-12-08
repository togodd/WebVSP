"""Pytest wrapper for D1 Native 3D OpenVSP 3.55.0 + VSPAERO Wind-Tunnel V&V Benchmarks.

Skipped automatically during fast host `pytest` runs when `WEBVSP_NATIVE_WORKER_URL` is
unset (unless `WEBVSP_NATIVE_VV_REQUIRED=1`), and executed unconditionally in Docker CI
via `_native_vspaero_suite.py` against the live `vsp-worker` sidecar.
"""
from __future__ import annotations

import os

import pytest

from tests.vv import _native_vspaero_suite as suite


def _worker_url() -> str:
    url = os.environ.get("WEBVSP_NATIVE_WORKER_URL", "").strip()
    if not url:
        if os.environ.get("WEBVSP_NATIVE_VV_REQUIRED") == "1":
            pytest.fail("WEBVSP_NATIVE_VV_REQUIRED=1 but WEBVSP_NATIVE_WORKER_URL is unset")
        pytest.skip("Set WEBVSP_NATIVE_WORKER_URL to run native 3D OpenVSP/VSPAERO V&V benchmarks")
    return url


@pytest.mark.native_vsp
def test_vv_native_naca0012_ar6_wind_tunnel_polar() -> None:
    res = suite.run_benchmark_naca0012_ar6(_worker_url())
    assert 4.15 <= res["cl_alpha_per_rad"] <= 4.85


@pytest.mark.native_vsp
def test_vv_native_onera_m6_swept_compressibility() -> None:
    res = suite.run_benchmark_onera_m6(_worker_url())
    assert res["pg_ratio"] > 1.03


@pytest.mark.native_vsp
def test_vv_native_tailless_flying_wing_elevon_6dof() -> None:
    res = suite.run_benchmark_tailless_flying_wing_6dof(_worker_url())
    assert res["cm0_zero_lift"] > 0.01
    assert res["cm_alpha"] < -0.05
    assert res["dynamics"] is not None
    assert res["dynamics"]["trim_control"] == "Elevon"
