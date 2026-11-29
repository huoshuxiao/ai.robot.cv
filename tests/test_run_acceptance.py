"""验证看门狗验收结论在运行中与结束后的判定行为。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "run_acceptance", ROOT / "data" / "verify-20261104" / "run_acceptance.py"
)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_watchdog_verdict_does_not_redden_after_run_finishes():
    """验证 watchdog verdict does not redden after run finishes 的预期行为。"""
    assert MODULE.判5([], False, 981.0) == "判不了"
    assert MODULE.判5([], False, None) == "判不了"


def test_watchdog_verdict_checks_liveness_and_frame_age_during_run():
    """验证 watchdog verdict checks liveness and frame age during run 的预期行为。"""
    assert MODULE.判5(["python store_watch.py"], True, 300.0) == "过"
    assert MODULE.判5([], True, 10.0) == "红"
    assert MODULE.判5(["python store_watch.py"], True, 301.0) == "红"
    assert MODULE.判5(["python store_watch.py"], True, None) == "判不了"
