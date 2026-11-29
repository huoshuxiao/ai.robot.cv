#!/usr/bin/env python3
"""提供 Jobbot 运行状态的只读监控，输出平台、进程、桥和扩展存储的 JSON 状态。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

import start_jobbot as starter  # noqa: E402
from jobbot.config import load_config  # noqa: E402


def main() -> int:
    """执行脚本入口流程并返回退出码。"""
    try:
        cfg = load_config(ROOT / "config" / "config.yaml")
        platforms = {}
        for name in ("boss", "zhaopin", "51job"):
            logs = sorted(
                (ROOT / "data" / "browser" / name / "Default" / "Local Extension Settings").glob("*/*.log"),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )
            if not logs:
                platforms[name] = {"known": False, "reason": "no extension WAL"}
                continue
            starter.ar.WAL = logs[0]
            state = {}
            for key in ("jobbotAutoState", "jobbotAutoSendState"):
                value, note, full = starter.ar.read_state(
                    key,
                    (
                        "run", "active", "phase", "page", "queueIndex", "index",
                        "currentJobId", "updated_at", "error", "requires_action",
                        "results", "records", "handled", "skipped", "filtered",
                    ),
                )
                state[key] = {
                    "full": full,
                    "note": note,
                    "value": None if not isinstance(value, dict) else {
                        field: value.get(field)
                        for field in (
                            "run", "active", "phase", "page", "queueIndex", "index",
                            "currentJobId", "updated_at", "error", "requires_action",
                        )
                    },
                    "counts": None if not isinstance(value, dict) else {
                        field: len(value.get(field) or [])
                        for field in ("results", "records", "handled", "skipped", "filtered")
                    },
                }
            platforms[name] = state
        report = {
            "root": str(ROOT),
            "enabled_platforms": cfg.enabled_platforms(),
            "send_interval_seconds": [cfg.defaults.min_interval_seconds, cfg.defaults.max_interval_seconds],
            "navigation_interval_seconds": [
                cfg.defaults.min_navigation_interval_seconds,
                cfg.defaults.max_navigation_interval_seconds,
            ],
            "runners": starter.other_runner_pids(),
            "watchdogs": starter.watchdog_pids(),
            "bridge_health": starter.bridge_health(8765),
            "platforms": platforms,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
