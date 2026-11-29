"""验证桥接服务的评分、招呼语、硬闸、台账与流水记录链路。"""

from __future__ import annotations

import json


def payload_for(cfg, job_id: str) -> dict:
    """夹具是适配器形状，桥吃的是扩展形状（id/area），这里按生产合同转换。

    Args:
        cfg: 已加载的应用配置。
        job_id: 职位唯一标识。
    """
    path = cfg.root / "examples" / "weakness_jobs.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    item = next(x for x in data["jobs"] if x["job_id"] == job_id)
    return {
        "job": {
            "id": item["job_id"],
            "title": item["title"],
            "company": item["company"],
            "salary": item["salary"],
            "area": item["location"],
            "url": item["url"],
            "tags": item["tags"],
            "description": item["description"],
        }
    }


def test_bridge_response_carries_weakness_risks(cfg, profile):
    """验证 bridge response carries weakness risks 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_greeting

    result = make_greeting(cfg, profile, None, payload_for(cfg, "weak-001"))
    assert result["ok"] is False  # 无 AI 客户端 → 模板回退，但评分与风险照常返回
    assert result["greeting"].startswith("您好，我是")
    assert result["job_id"] == "weak-001"
    assert result["url"].endswith("weak-001")
    assert result["score"] < cfg.defaults.min_score
    joined = "；".join(result["risks"])
    for axis in ("劣势：年龄", "劣势：学历", "劣势：外语"):
        assert axis in joined
    assert [r for r in result["risks"] if "42" in r]


def test_bridge_response_has_no_weakness_risk_for_clean_job(cfg, profile):
    """验证 bridge response has no weakness risk for clean job 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_greeting

    result = make_greeting(cfg, profile, None, payload_for(cfg, "weak-002"))
    assert not [r for r in result["risks"] if "劣势" in r]
    assert result["score"] >= cfg.defaults.min_score


def test_bridge_response_carries_softened_requirement_job(cfg, profile):
    """验证 bridge response carries softened requirement job 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_greeting

    result = make_greeting(cfg, profile, None, payload_for(cfg, "weak-003"))
    assert not [r for r in result["risks"] if "劣势" in r]


def test_bridge_response_carries_threshold_verdict(cfg, profile):
    """验证 bridge response carries threshold verdict 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_greeting

    blocked = make_greeting(cfg, profile, None, payload_for(cfg, "weak-001"))
    allowed = make_greeting(cfg, profile, None, payload_for(cfg, "weak-002"))
    assert blocked["min_score"] == cfg.defaults.min_score
    assert blocked["passed"] is False
    assert allowed["passed"] is True
    assert blocked["score"] < blocked["min_score"] <= allowed["score"]


def test_score_only_returns_verdict_without_greeting(cfg, profile):
    """验证 score only returns verdict without greeting 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_score

    result = make_score(cfg, profile, payload_for(cfg, "weak-001"))
    assert result["ok"] is True
    assert result["job_id"] == "weak-001"
    assert result["passed"] is False
    assert result["score"] < cfg.defaults.min_score
    assert "greeting" not in result
    joined = "；".join(result["risks"])
    for axis in ("劣势：年龄", "劣势：学历", "劣势：外语"):
        assert axis in joined


def test_excluded_company_is_blocked_before_ai_scoring(cfg, profile):
    """验证 excluded company is blocked before ai scoring 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_ai_score, make_score

    payload = payload_for(cfg, "weak-002")
    payload["job"]["company"] = "上海科锐国际科技有限公司"
    result = make_score(cfg, profile, payload)
    assert result["passed"] is False
    assert result["skipped"] is True
    assert result["score"] == 0
    assert result["reasons"] == ["公司名命中排除词「科锐国际」，主动跳过"]

    ai = FakeAI((85, ["技能强匹配"], []))
    ranked = make_ai_score(cfg, profile, ai, payload)
    assert ranked["passed"] is False
    assert ranked["skipped"] is True
    assert ranked["ai_applied"] is False
    assert ai.calls == 0


def test_score_only_decodes_boss_salary_font(cfg, profile):
    """验证 score only decodes boss salary font 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_score

    result = make_score(
        cfg,
        profile,
        {
            "job": {
                "id": "pua-pass",
                "title": "Java开发工程师",
                "company": "示例科技",
                "salary": "\ue032\ue035-\ue033\ue036K",
                "area": "大连",
                "tags": ["3-5年"],
                "description": "",
            }
        },
    )
    assert result["score"] >= cfg.defaults.min_score
    assert result["passed"] is True
    assert not [risk for risk in result["risks"] if "字体加密" in risk]


class FakeAI:
    enabled = True

    def __init__(self, result):
        """初始化测试替身或辅助对象。

        Args:
            self: 当前测试类实例。
            result: 待判断的结果对象。
        """
        from types import SimpleNamespace

        self.result = result
        self.config = SimpleNamespace(use_for_scoring=True)
        self.calls = 0

    def score_job(self, job, match):
        """实现测试替身的 score_job 方法。

        Args:
            self: 当前测试类实例。
            job: 被测职位数据。
            match: 规则匹配得到的职位结果。
        """
        self.calls += 1
        return self.result


def pua_passing_payload():
    """提供 pua_passing_payload 辅助逻辑。"""
    return {
        "job": {
            "id": "pua-pass",
            "title": "Java开发工程师",
            "company": "示例科技",
            "salary": "\ue032\ue035-\ue033\ue036K",
            "area": "大连",
            "tags": ["3-5年"],
            "description": "",
        }
    }


def test_search_city_from_payload_beats_platform_default(cfg, profile):
    """YAML 配了两城时，评分要按候选所属城市判：带 searchCity 才拿得到城市那 8 分、也不报「与目标城市不一致」。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_score

    base = {
        "id": "bj-1",
        "title": "Java开发工程师",
        "company": "北京某公司",
        "salary": "25-30K",
        "area": "北京·朝阳区",
        "tags": ["3-5年"],
        "description": "",
    }
    with_city = make_score(cfg, profile, {"job": dict(base, searchCity="北京")})
    without = make_score(cfg, profile, {"job": dict(base)})
    assert not [risk for risk in with_city["risks"] if "目标城市" in risk]
    assert any("不在目标城市" in risk for risk in without["risks"])
    assert with_city["score"] == without["score"] + 8


def test_salary_raw_flows_in_and_conflict_is_blocked(cfg, profile):
    """两套解码对表：扩展送来的数字与本机表解出的数字不一致 ⇒ 0 分拦下，不发简历。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import job_from_payload, make_score

    payload = {
        "job": {
            "id": "font-shift",
            "title": "Java开发工程师",
            "company": "示例科技",
            "salary": "56-59K",
            "salaryRaw": "\ue032\ue033-\ue032\ue039K",
            "area": "大连",
            "tags": ["3-5年"],
            "description": "",
        }
    }
    assert job_from_payload(payload).salary_raw == "\ue032\ue033-\ue032\ue039K"
    result = make_score(cfg, profile, payload)
    assert result["ok"] is True
    assert result["score"] == 0
    assert result["passed"] is False
    assert any("两套解码不一致" in risk for risk in result["risks"])


def test_salary_raw_agreeing_is_not_blocked(cfg, profile):
    """验证 salary raw agreeing is not blocked 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_score

    payload = {
        "job": {
            "id": "font-agree",
            "title": "Java开发工程师",
            "company": "示例科技",
            "salary": "12-18K",
            "salaryRaw": "\ue032\ue033-\ue032\ue039K",
            "area": "大连",
            "tags": ["3-5年"],
            "description": "",
        }
    }
    result = make_score(cfg, profile, payload)
    assert not [risk for risk in result["risks"] if "两套解码不一致" in risk]
    assert result["score"] > 0


def test_ai_score_merges_rule_and_ai(cfg, profile):
    """验证 ai score merges rule and ai 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_ai_score

    ai = FakeAI((90, ["技能强匹配"], ["需确认到岗时间"]))
    result = make_ai_score(cfg, profile, ai, payload_for(cfg, "weak-002"))
    assert result["ai_applied"] is True
    assert result["ai_fit"] == 90
    assert result["rule_score"] == 96
    assert result["score"] == round(96 * 0.4 + 90 * 0.6)
    assert result["passed"] is True
    assert "AI：需确认到岗时间" in result["risks"]
    assert "AI：技能强匹配" in result["reasons"]
    assert ai.calls == 1


def test_ai_score_can_block_a_rule_passing_job(cfg, profile):
    """验证 ai score can block a rule passing job 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_ai_score

    ai = FakeAI((0, [], ["岗位方向不符"]))
    result = make_ai_score(cfg, profile, ai, pua_passing_payload())
    assert result["rule_score"] == 61
    assert result["score"] == round(61 * 0.4)
    assert result["passed"] is False
    assert "AI：岗位方向不符" in result["risks"]


def test_ai_score_failure_is_visible_without_rule_fallback(cfg, profile):
    """验证 ai score failure is visible without rule fallback 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_ai_score

    result = make_ai_score(cfg, profile, FakeAI(None), pua_passing_payload())
    assert result["ok"] is False
    assert result["ai_applied"] is False
    assert result["passed"] is False
    assert result["score"] == 61
    assert "AI 精排" in result["ai_error"]


def test_ai_score_skips_ai_when_rule_gate_fails(cfg, profile):
    """验证 ai score skips ai when rule gate fails 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_ai_score

    ai = FakeAI((100, [], []))
    result = make_ai_score(cfg, profile, ai, payload_for(cfg, "weak-001"))
    assert result["passed"] is False
    assert result["ai_applied"] is False
    assert ai.calls == 0


def test_verdict_path_defaults_under_data(cfg):
    """验证 verdict path defaults under data 的预期行为。

    Args:
        cfg: 已加载的应用配置。
    """
    assert cfg.storage.verdicts.name == "verdicts.jsonl"


def test_bridge_http_writes_verdict_rows_for_every_stage(tmp_path):
    """接线层面的回归：过去只有招呼语那一腿写流水，被 /score、/ai_score 拦下的岗位在文件里查不到。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    import contextlib
    import socket
    import threading
    import time
    import urllib.error
    import urllib.request
    from dataclasses import replace

    from jobbot.bridge import serve_bridge
    from jobbot.config import load_config, load_profile

    cfg0 = load_config()
    cfg = replace(
        cfg0,
        ai=replace(cfg0.ai, enabled=False),
        storage=replace(cfg0.storage, verdicts=tmp_path / "trail.jsonl"),
    )
    profile = load_profile(cfg.profile_path)
    with contextlib.closing(socket.socket()) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    threading.Thread(target=serve_bridge, args=(cfg, profile, port), daemon=True).start()

    payload = {
        "job": {
            "id": "trail-1",
            "title": "Java后端开发工程师",
            "company": "流水示例科技",
            "salary": "12-18K",
            "area": "大连",
            "tags": ["Java", "3-5年"],
            "description": "",
        }
    }

    def post(endpoint: str) -> dict:
        """提供 post 辅助逻辑。

        Args:
            endpoint: 本地服务端点。
        """
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{endpoint}", data=data, headers={"Content-Type": "application/json"}
        )
        deadline = time.time() + 8
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except (urllib.error.URLError, ConnectionResetError, OSError):
                time.sleep(0.1)
        raise AssertionError(f"{endpoint} 没有响应")

    scored = post("/score")
    assert scored["passed"] is True, scored
    ranked = post("/ai_score")
    assert ranked["job_id"] == "trail-1", ranked

    rows = [
        json.loads(line)
        for line in (tmp_path / "trail.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [r["stage"] for r in rows] == ["score", "ai_score"], rows
    assert rows[0]["score"] == scored["score"] and rows[0]["company"] == "流水示例科技"
    assert rows[1]["rule_score"] == ranked["rule_score"], rows[1]


def test_bridge_serializes_ai_score_and_greeting(tmp_path, monkeypatch):
    """验证 bridge serializes ai score and greeting 的预期行为。

    Args:
        tmp_path: pytest 提供的临时目录路径。
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
    """
    import contextlib
    import socket
    import threading
    import time
    import urllib.error
    import urllib.request
    from dataclasses import replace
    from types import SimpleNamespace

    import jobbot.bridge as bridge
    from jobbot.config import load_config, load_profile

    class FakeAI:
        def __init__(self, *args, **kwargs):
            """初始化测试替身或辅助对象。

            Args:
                self: 当前测试类实例。
                *args: 可变位置参数。
                **kwargs: 可变关键字参数。
            """
            pass

        def prepare(self):
            """实现测试替身的 prepare 方法。

            Args:
                self: 当前测试类实例。
            """
            return SimpleNamespace(ok=True, provider="local", detail="fake", model="fake")

        def unload_all_local(self):
            """实现测试替身的 unload_all_local 方法。

            Args:
                self: 当前测试类实例。
            """
            pass

    cfg0 = load_config()
    cfg = replace(cfg0, storage=replace(cfg0.storage, verdicts=tmp_path / "queue-trail.jsonl"))
    profile = load_profile(cfg.profile_path)
    monkeypatch.setattr(bridge, "AIClient", FakeAI)
    guard = threading.Lock()
    active = 0
    max_active = 0

    def fake_score(*args, **kwargs):
        """提供 fake_score 辅助逻辑。

        Args:
            *args: 可变位置参数。
            **kwargs: 可变关键字参数。
        """
        nonlocal active, max_active
        with guard:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.25)
        with guard:
            active -= 1
        return {
            "job_id": "queue-1", "scoring_provider": "local", "ai_applied": True,
            "rule_score": 80, "ai_fit": 75, "score": 77, "min_score": 60,
            "passed": True, "risks": [], "ai_error": "",
        }

    def fake_greeting(*args, **kwargs):
        """提供 fake_greeting 辅助逻辑。

        Args:
            *args: 可变位置参数。
            **kwargs: 可变关键字参数。
        """
        nonlocal active, max_active
        with guard:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.15)
        with guard:
            active -= 1
        return {
            "job_id": "queue-1", "score": 77, "min_score": 60, "passed": True,
            "skipped": False, "risks": [], "ok": True, "source": "ai",
            "greeting": "我是孙文昆，看到贵司要做 Java 后端开发。",
        }

    monkeypatch.setattr(bridge, "make_ai_score", fake_score)
    monkeypatch.setattr(bridge, "make_greeting", fake_greeting)
    with contextlib.closing(socket.socket()) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    threading.Thread(target=bridge.serve_bridge, args=(cfg, profile, port), daemon=True).start()
    payload = json.dumps({"job": {
        "id": "queue-1", "title": "Java后端开发工程师", "company": "排队样例科技",
        "salary": "15-25K", "area": "大连", "tags": ["Java"], "description": "Java 后端开发。",
    }}, ensure_ascii=False).encode("utf-8")
    barrier = threading.Barrier(3)
    errors = []

    def post(endpoint):
        """提供 post 辅助逻辑。

        Args:
            endpoint: 本地服务端点。
        """
        try:
            barrier.wait(timeout=5)
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}{endpoint}", data=payload,
                headers={"Content-Type": "application/json"}, method="POST",
            )
            deadline = time.time() + 8
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        json.loads(resp.read().decode("utf-8"))
                    return
                except (urllib.error.URLError, ConnectionResetError, OSError):
                    time.sleep(0.05)
            raise AssertionError(f"{endpoint} 没有响应")
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=post, args=(endpoint,))
               for endpoint in ("/ai_score", "/ai_greeting", "/ai_score")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not errors, errors
    assert max_active == 1
    rows = [json.loads(line) for line in (tmp_path / "queue-trail.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(row.get("queue_wait_seconds", 0) > 0 for row in rows)


def test_verdict_row_covers_all_three_stages():
    """流水要能只靠文件对账：score / ai_score / greeting 三段各自的关键字段都要落进去。"""
    from jobbot.bridge import verdict_row

    job = {"title": "Java后端开发工程师", "company": "示例科技", "area": "大连"}
    score = verdict_row(
        "score",
        job,
        {"job_id": "j1", "score": 61, "min_score": 60, "passed": True,
         "risks": ["薪资上限 10K 低于可接受下限 12K"]},
    )
    assert score["stage"] == "score" and score["passed"] is True
    assert "ai_fit" not in score and "greeting_chars" not in score
    assert score["risks"][0].startswith("薪资上限")

    ai = verdict_row(
        "ai_score",
        job,
        {"job_id": "j1", "score": 84, "min_score": 60, "passed": True, "rule_score": 96, "ai_fit": 65,
         "ai_applied": True, "scoring_provider": "local", "elapsed": 59.7, "risks": []},
    )
    assert ai["stage"] == "ai_score" and ai["rule_score"] == 96 and ai["ai_fit"] == 65
    assert ai["scoring_provider"] == "local" and ai["elapsed"] == 59.7

    greeting = "我是孙文昆，二十一年 Java 后端。"
    greet = verdict_row(
        "greeting",
        job,
        {"job_id": "j1", "score": 96, "min_score": 60, "passed": True, "source": "ai",
         "greeting": greeting, "elapsed": 40.0},
    )
    assert greet["stage"] == "greeting" and greet["source"] == "ai"
    assert greet["greeting_chars"] == len(greeting)
    for key in ("time", "job_id", "title", "company", "area", "score", "min_score", "passed", "risks", "error"):
        assert key in greet, key


def test_record_verdict_appends_one_line_per_stage(tmp_path):
    """验证 record verdict appends one line per stage 的预期行为。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    from dataclasses import replace

    from jobbot.bridge import record_verdict
    from jobbot.config import load_config

    cfg0 = load_config()
    cfg = replace(cfg0, storage=replace(cfg0.storage, verdicts=tmp_path / "v.jsonl"))
    job = {"title": "T", "company": "C", "area": "大连"}
    record_verdict(cfg, "score", job, {"job_id": "a", "score": 40, "min_score": 60, "passed": False,
                                       "risks": ["r"]})
    record_verdict(cfg, "ai_score", job, {"job_id": "a", "score": 40, "passed": False,
                                          "rule_score": 40, "ai_fit": None})
    lines = (tmp_path / "v.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines if line.strip()]
    assert [r["stage"] for r in rows] == ["score", "ai_score"]
    assert rows[1]["rule_score"] == 40


def test_append_verdict_writes_one_json_per_line(tmp_path):
    """验证 append verdict writes one json per line 的预期行为。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    from jobbot.bridge import append_verdict

    path = tmp_path / "nested" / "verdicts.jsonl"
    append_verdict(path, {"job_id": "a", "passed": False})
    append_verdict(path, {"job_id": "b", "passed": True})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["job_id"] for line in lines] == ["a", "b"]


def test_cache_key_tracks_job_identity_and_jd_length():
    """验证 cache key tracks job identity and jd length 的预期行为。"""
    from jobbot.bridge import cache_key

    base = {"id": "j1", "title": "T", "company": "C", "description": "aaa"}
    assert cache_key(base) == cache_key(dict(base))
    assert cache_key(base) != cache_key({**base, "id": "j2"})
    assert cache_key(base) != cache_key({**base, "description": "aaaa"})


def _ledger_cfg(cfg, tmp_path):
    """把台账指到临时库：`cfg` 夹具吃的是仓库真 config，默认 `storage.db` 指向生产 data/jobbot.sqlite3。

    Args:
        cfg: 已加载的应用配置。
        tmp_path: pytest 提供的临时目录路径。
    """
    import dataclasses

    storage = dataclasses.replace(cfg.storage, db=tmp_path / "app.sqlite3")
    return dataclasses.replace(cfg, storage=storage)


def _mark_sent(storage, job, sent_at):
    """先按生产路径记一条 planned，再标 sent（`mark_sent` 会把 sent_at 写成当下），需要旧日期时直接改那一列。

    Args:
        storage: 被测的简历投递台账对象。
        job: 被测职位数据。
        sent_at: 简历发送时间。
    """
    import sqlite3
    from contextlib import closing

    storage.record_planned(job, score=80, greeting="您好", run_id="r1")
    storage.mark_sent(job.platform, job.job_id)
    with closing(sqlite3.connect(str(storage.path))) as conn:
        conn.execute("UPDATE applications SET sent_at=? WHERE job_id=?", (sent_at, job.job_id))
        conn.commit()


def test_score_blocks_job_already_sent_per_ledger(cfg, profile, tmp_path):
    """台账为准的去重：同公司同职位窗口内已 `sent` ⇒ /score 直接判不过闸，并说明原因。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
        tmp_path: pytest 提供的临时目录路径。
    """
    from jobbot.bridge import make_score
    from jobbot.models import Job
    from jobbot.storage import Storage, iso, now_local

    ledger_cfg = _ledger_cfg(cfg, tmp_path)
    storage = Storage(ledger_cfg.storage.db)
    payload = payload_for(ledger_cfg, "weak-002")
    job = payload["job"]
    _mark_sent(
        storage,
        Job(platform="boss", job_id="other-id", title=job["title"], company=job["company"], url=job["url"]),
        iso(now_local()),
    )

    result = make_score(ledger_cfg, profile, payload)
    assert result["duplicate"] is True
    assert "同公司同职位" in result["duplicate_reason"]
    assert result["dedupe_window_days"] == ledger_cfg.defaults.dedupe_window_days
    # 分数本身没变，是去重把它按在闸外：不许伪装成「分数不够」
    assert result["score"] >= ledger_cfg.defaults.min_score
    assert result["passed"] is False


def test_score_allows_job_whose_ledger_row_is_out_of_window(cfg, profile, tmp_path):
    """负对照的另一臂：窗口外（8 天前）的同一公司同一职位应当放行——闸不许变成永久黑名单。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
        tmp_path: pytest 提供的临时目录路径。
    """
    from datetime import timedelta

    from jobbot.bridge import make_score
    from jobbot.models import Job
    from jobbot.storage import Storage, now_local

    ledger_cfg = _ledger_cfg(cfg, tmp_path)
    storage = Storage(ledger_cfg.storage.db)
    payload = payload_for(ledger_cfg, "weak-002")
    job = payload["job"]
    old = (now_local() - timedelta(days=8)).isoformat(timespec="seconds")
    _mark_sent(
        storage,
        Job(platform="boss", job_id="other-id", title=job["title"], company=job["company"], url=job["url"]),
        old,
    )

    result = make_score(ledger_cfg, profile, payload)
    assert result["duplicate"] is False
    assert result["duplicate_reason"] == ""
    assert result["passed"] is True


def test_score_with_empty_ledger_passes(cfg, profile, tmp_path):
    """台账读不到任何行 ⇒ 放行（去重不许反过来变成「查不到就不投」）。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
        tmp_path: pytest 提供的临时目录路径。
    """
    from jobbot.bridge import make_score

    ledger_cfg = _ledger_cfg(cfg, tmp_path)
    result = make_score(ledger_cfg, profile, payload_for(ledger_cfg, "weak-002"))
    assert result["duplicate"] is False
    assert result["passed"] is True


def test_ledger_skipped_row_does_not_block(cfg, profile, tmp_path):
    """台账里 `status='skipped'` 的行不拦重跑：今天被硬拦的岗位，薪资口径变了明天还得能投。

    这是把 `is_duplicate()` 的分支行为钉住（`skipped` 不在任何判重分支里），不是新增逻辑。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
        tmp_path: pytest 提供的临时目录路径。
    """
    from jobbot.bridge import make_score
    from jobbot.models import Job
    from jobbot.storage import Storage

    ledger_cfg = _ledger_cfg(cfg, tmp_path)
    storage = Storage(ledger_cfg.storage.db)
    payload = payload_for(ledger_cfg, "weak-002")
    job = payload["job"]
    storage.record_planned(
        Job(platform="boss", job_id="skipped-1", title=job["title"], company=job["company"], url=job["url"]),
        55,
        "g",
        "r1",
    )
    storage.mark_status("boss", "skipped-1", "skipped", "规则分 55 未过阈值")

    result = make_score(ledger_cfg, profile, payload)
    assert result["duplicate"] is False
    assert result["passed"] is True


def test_ledger_planned_row_no_longer_blocks(cfg, profile, tmp_path):
    """2026-11-04 裁定后：`planned` 行不参与去重 ⇒ 同 job_id 与同公司同职位两种都放行。

    两半都留着：这条现在守的是「planned 别回来咬人」，而「真发过的要拦」由
    `test_score_blocks_job_already_sent_per_ledger` 守；两边都在，才不会把去重整条关掉而没人报警。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
        tmp_path: pytest 提供的临时目录路径。
    """
    from jobbot.bridge import make_score
    from jobbot.models import Job
    from jobbot.storage import Storage

    payload = payload_for(cfg, "weak-002")
    job = payload["job"]

    same_id_cfg = _ledger_cfg(cfg, tmp_path)
    Storage(same_id_cfg.storage.db).record_planned(
        Job(platform="boss", job_id=job["id"], title=job["title"], company=job["company"], url=job["url"]),
        88,
        "g",
        "r1",
    )
    same_id = make_score(same_id_cfg, profile, payload)
    assert same_id["duplicate"] is False
    assert same_id["passed"] is True

    other_cfg = _ledger_cfg(cfg, tmp_path / "second")
    Storage(other_cfg.storage.db).record_planned(
        Job(platform="boss", job_id="另一个编号", title=job["title"], company=job["company"], url=job["url"]),
        88,
        "g",
        "r1",
    )
    other = make_score(other_cfg, profile, payload)
    assert other["duplicate"] is False
    assert other["passed"] is True

def test_score_survives_unreadable_ledger(cfg, profile, tmp_path):
    """台账读不了（这里把 db 指成一个目录）⇒ /score 照常出分、按放行处理，并把读取错误如实带回来。

    这条挡的是「一次读盘失败把整场自动投递跑挂」——注释里承诺了 fail-open，代码必须真做到。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
        tmp_path: pytest 提供的临时目录路径。
    """
    import dataclasses

    from jobbot.bridge import make_score

    ledger_cfg = _ledger_cfg(cfg, tmp_path)
    # 指成一个**已存在的目录**：sqlite 打不开目录（`unable to open database file`）。
    # 指向「不存在的路径」不算读不到——Storage 会连带建父目录并新建一个空库，那条路根本不报错。
    broken = dataclasses.replace(ledger_cfg.storage, db=tmp_path)
    broken_cfg = dataclasses.replace(ledger_cfg, storage=broken)
    result = make_score(broken_cfg, profile, payload_for(broken_cfg, "weak-002"))
    assert result["ok"] is True
    assert result["duplicate"] is False
    assert result["duplicate_check_error"] != ""
    assert result["score"] >= broken_cfg.defaults.min_score
    assert result["passed"] is True



def test_ai_score_does_not_ask_the_model_for_a_hard_blocked_job(cfg, profile):
    """硬拦的岗位走不到精排：`MatchResult.passed = not skipped and score >= min`（models.py:40-41），
    而 `make_ai_score` 在 `passed=False` 时先早退（bridge.py:173-174），一次都不问模型。

    这一格挡的是「精排把一个被硬拦的岗位洗白成 passed」——它现在不发生，但靠的是**早退**，
    不是靠合并分算不出来：这条岗规则分 73（≥60），单看分数本该进计划。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_ai_score

    blocked = {
        "job": {
            "id": "http48-titleonly",
            "title": "实施顾问",
            "company": "示例制造软件公司",
            "salary": "15-25K",
            "salaryRaw": "15-25K",
            "area": "大连·中山区",
            "url": "https://www.zhipin.com/job_detail/http48-titleonly.html",
            "tags": ["3-5年", "本科"],
            "description": (
                "负责客户侧系统集成，参与 Java 接口联调与 Spring Boot 服务部署，"
                "使用 PostgreSQL 做数据迁移与 SQL 优化，并输出上线值守记录。"
            ),
        }
    }
    ai = FakeAI((100, ["精排非常喜欢这条岗"], []))
    result = make_ai_score(cfg, profile, ai, blocked)
    assert result["rule_score"] >= 60          # 分数本该过闸
    assert result["passed"] is False           # 但被标题硬闸否掉
    assert ai.calls == 0                       # 且一次都没问模型＝早退为真
    assert result["ai_applied"] is False
    assert any("既不含目标方向词也不是工程师序列" in reason for reason in result["reasons"])


def test_three_user_hard_gates_reach_send_gate_without_ai(cfg, profile):
    """验证 three user hard gates reach send gate without ai 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_ai_score

    base = {
        "id": "hard-gate",
        "title": "Java开发工程师",
        "company": "示例科技",
        "salary": "15-25K",
        "salaryRaw": "15-25K",
        "area": "大连·中山区",
        "tags": ["3-5年", "本科"],
        "description": "负责Java后端开发，熟练Spring Boot与PostgreSQL。",
    }
    cases = [
        ({**base, "description": base["description"] + "要求全日制本科及以上学历。"}, "学历"),
        ({**base, "description": base["description"] + "要求日语N1及以上。"}, "外语"),
        ({**base, "area": "日本·东京"}, "地区硬闸"),
    ]
    for job, gate in cases:
        ai = FakeAI((100, [], []))
        result = make_ai_score(cfg, profile, ai, {"job": job})
        assert result["passed"] is False
        assert result["skipped"] is True
        assert ai.calls == 0
        assert any(gate in reason for reason in result["reasons"])


def test_greeting_response_names_the_gate_that_blocked_it(cfg, profile):
    """硬拦岗的招呼语照旧生成（面板手工发送本来就不受分数闸管），但响应必须说清是哪一条闸拦的。

    以前这一腿只带 `passed`，于是「分数不够」与「被硬闸拦下」在 `verdicts.jsonl` 里长成同一种形状
    ——与第廿七批在 `/score` 那侧修掉的是同一个毛病。这里断言的正是「种类看得见」，不是行为变了。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import make_greeting

    blocked = {
        "job": {
            "id": "greet-hardblock",
            "title": "实施顾问",
            "company": "示例制造软件公司",
            "salary": "15-25K",
            "salaryRaw": "15-25K",
            "area": "大连·中山区",
            "url": "https://www.zhipin.com/job_detail/greet-hardblock.html",
            "tags": ["3-5年", "本科"],
            "description": (
                "负责客户侧系统集成，参与 Java 接口联调与 Spring Boot 服务部署，"
                "使用 PostgreSQL 做数据迁移与 SQL 优化，并输出上线值守记录。"
            ),
        }
    }
    result = make_greeting(cfg, profile, None, blocked)
    assert result["skipped"] is True
    assert result["passed"] is False
    assert result["score"] >= result["min_score"]   # 分数本该过闸 ⇒ 没有 skipped/reasons 就分不出来
    assert any("既不含目标方向词也不是工程师序列" in item for item in result["reasons"])
    assert result["greeting"]                       # 文案照旧生成：这格只改可见性，不改行为


def test_mark_sent_writes_the_ledger_and_closes_the_dedupe_gap(cfg, profile, tmp_path):
    """「乙」的主线：发完当场补账 ⇒ 不必等有人跑一次 `extension-import`，去重闸就能看见「这家投过了」。

    挡的是 2026-11-04 那个时差缺陷：桥对台账只查不写，`mark_sent` 的调用点在 `cli.py` 与
    `extension_import` 里，浏览器 `auto_send` 刚发出去的那几条在这段窗口里根本不存在。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
        tmp_path: pytest 提供的临时目录路径。
    """
    from jobbot.bridge import make_mark_sent, make_score
    from jobbot.storage import Storage

    ledger_cfg = _ledger_cfg(cfg, tmp_path)
    payload = payload_for(ledger_cfg, "weak-002")
    result = make_mark_sent(
        ledger_cfg, {**payload, "score": 96, "greeting": "您好，我是孙文昆。", "run": "r-test"}
    )
    assert result["ok"] is True, result
    assert result["status"] == "sent"
    assert result["by_status"] == {"sent": 1}
    # 落在哪个库必须回给调用方：路径写错会得到一份空台账，与「这家没投过」读数完全一样且不报错
    assert result["db"] == str(ledger_cfg.storage.db)
    assert Storage(ledger_cfg.storage.db).status_counts("boss") == {"sent": 1}

    # 下一场只是换了职位编号，公司与职位名都没变 ⇒ 这次要拦得住（不靠人工导入）
    scored = make_score(ledger_cfg, profile, {"job": {**payload["job"], "id": "另一个编号"}})
    assert scored["duplicate"] is True
    assert scored["passed"] is False
    assert scored["score"] >= ledger_cfg.defaults.min_score  # 拦住它的是去重，不许伪装成「分数不够」


def test_mark_sent_without_company_writes_nothing(cfg, tmp_path):
    """校验必须走在任何 `Storage()` 之前：`Storage` 会连带建父目录、建一份空库（storage.py:71-73）。

    探针／打错的字段名若先进去，磁盘上就留下一份「看着在用、其实空」的台账——去重从此永远放行。

    Args:
        cfg: 已加载的应用配置。
        tmp_path: pytest 提供的临时目录路径。
    """
    from jobbot.bridge import make_mark_sent

    ledger_cfg = _ledger_cfg(cfg, tmp_path)
    result = make_mark_sent(
        ledger_cfg, {"job": {"id": "no-company", "title": "Java开发工程师", "company": "", "area": "大连"}}
    )
    assert result["ok"] is False
    assert "缺少必要字段" in result["error"]
    assert not ledger_cfg.storage.db.exists()


def test_mark_sent_failure_is_a_row_not_a_raise(cfg, tmp_path):
    """消息已经发出去了，补账不能反过来把发送挂住 ⇒ 写不进去只回 `ok=false`＋原因，不许把异常抛到 HTTP 层。

    Args:
        cfg: 已加载的应用配置。
        tmp_path: pytest 提供的临时目录路径。
    """
    import dataclasses

    from jobbot.bridge import make_mark_sent

    ledger_cfg = _ledger_cfg(cfg, tmp_path)
    # 把库指成一个**已存在的目录**：sqlite 打不开目录。指「不存在的路径」不算写不了——那是新建一份空库。
    broken = dataclasses.replace(
        ledger_cfg, storage=dataclasses.replace(ledger_cfg.storage, db=tmp_path)
    )
    result = make_mark_sent(broken, {"job": {"id": "j1", "title": "Java开发工程师", "company": "示例科技"}})
    assert result["ok"] is False
    assert "写台账失败" in result["error"]
    assert result["job_id"] == "j1"


def test_cache_hit_still_writes_a_flow_row(tmp_path, monkeypatch):
    """缓存命中那一腿也必须落一行流水：否则那几条招呼语在 `verdicts.jsonl` 里彻底隐身，
    H 格会把「三条都生成过」读成「只生成过一条」（11-05 15:xx 那场 results=3 只 1 行）。

    Args:
        tmp_path: pytest 提供的临时目录路径。
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
    """
    import contextlib
    import socket
    import threading
    import time
    import urllib.error
    import urllib.request
    from dataclasses import replace
    from types import SimpleNamespace

    from jobbot import bridge
    from jobbot.bridge import serve_bridge
    from jobbot.config import load_config, load_profile

    cfg0 = load_config()
    cfg = replace(
        cfg0,
        storage=replace(cfg0.storage, verdicts=tmp_path / "trail.jsonl", db=tmp_path / "app.sqlite3"),
    )
    profile = load_profile(cfg.profile_path)

    class FakeClient:
        def __init__(self, *args):
            """初始化测试替身或辅助对象。

            Args:
                self: 当前测试类实例。
                *args: 可变位置参数。
            """
            pass

        def prepare(self):
            """实现测试替身的 prepare 方法。

            Args:
                self: 当前测试类实例。
            """
            return SimpleNamespace(ok=True, provider="fake", detail="", model="fake")

        def unload_all_local(self):
            """实现测试替身的 unload_all_local 方法。

            Args:
                self: 当前测试类实例。
            """
            pass

    canned_calls = []

    def fake_greeting(cfg, profile, ai_client, payload, logger=None):
        """提供 fake_greeting 辅助逻辑。

        Args:
            cfg: 已加载的应用配置。
            profile: 用于匹配与提示词生成的候选人简历。
            ai_client: 被测 AI 客户端。
            payload: 请求或事件携带的数据。
            logger: 日志记录器。
        """
        canned_calls.append(payload["job"]["id"])
        return {
            "ok": True, "error": "", "job_id": payload["job"]["id"],
            "greeting": "您好，我是孙文昆，二十一年 Java 后端。", "source": "ai",
            "score": 96, "min_score": 60, "passed": True, "risks": [], "reasons": [],
        }

    monkeypatch.setattr(bridge, "AIClient", FakeClient)
    monkeypatch.setattr(bridge, "make_greeting", fake_greeting)

    with contextlib.closing(socket.socket()) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    threading.Thread(target=serve_bridge, args=(cfg, profile, port), daemon=True).start()

    payload = {
        "job": {
            "id": "cache-hit-1",
            "title": "Java后端开发工程师",
            "company": "缓存示例科技",
            "salary": "12-18K",
            "area": "大连",
            "tags": ["Java", "3-5年"],
            "description": "",
        }
    }

    def post(endpoint: str) -> dict:
        """提供 post 辅助逻辑。

        Args:
            endpoint: 本地服务端点。
        """
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{endpoint}", data=data, headers={"Content-Type": "application/json"}
        )
        deadline = time.time() + 8
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except (urllib.error.URLError, ConnectionResetError, OSError):
                time.sleep(0.1)
        raise AssertionError(f"{endpoint} 没有响应")

    first = post("/ai_greeting")
    second = post("/ai_greeting")
    assert "cached" not in first, first
    assert second["cached"] is True, second
    assert canned_calls == ["cache-hit-1"], "命中缓存却还是问了生成一次 ⇒ 缓存本身失效了"

    rows = [
        json.loads(line)
        for line in (tmp_path / "trail.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [r["stage"] for r in rows] == ["greeting", "greeting"], rows
    assert all(r["job_id"] == "cache-hit-1" for r in rows)
    assert all(r["greeting_chars"] == len(first["greeting"]) for r in rows)
    # 走真 HTTP 写出来的那两行也要带正文头（`greeting_head` 是在 `verdict_row()` 里加的，
    # 但只有这条端到端路径能证明"桥真把这一格写进了盘"，而不是单测里我自己构造出来的）
    assert all(r.get("greeting_head") == first["greeting"][:80] for r in rows), [r.get("greeting_head") for r in rows]
    # 同一批两行必须分得开"真生成"与"命中缓存"，否则流水里的 n 会把一次生成数成两次
    assert rows[0]["cached"] is False and rows[1]["cached"] is True, [r.get("cached") for r in rows]


def test_greeting_flow_row_keeps_the_head_of_the_text():
    """流水要留下招呼语正文的前 80 字：只有字数的话，事后想数"到底提了档案里哪几条"只能去翻
    台账＋存储碎片＋快照帧（11-06 数覆盖率时凑到正文的只有 18 条就是这个原因），
    而 `.ldb` 一 compaction 那些正文永久取不回来。"""
    from jobbot.bridge import verdict_row

    job = {"title": "Java后端开发工程师", "company": "示例科技", "area": "大连"}
    long_greeting = "我是孙文昆，" + "主导过 Oracle→PostgreSQL 数据库迁移，" * 10
    row = verdict_row("greeting", job, {"job_id": "j1", "score": 96, "min_score": 60, "passed": True,
                                        "source": "ai", "greeting": long_greeting, "elapsed": 40.0})
    assert row["greeting_chars"] == len(long_greeting)
    assert row["greeting_head"] == long_greeting[:80]
    assert len(row["greeting_head"]) == 80

    short = verdict_row("greeting", job, {"job_id": "j2", "score": 96, "min_score": 60, "passed": True,
                                          "source": "ai", "greeting": "我是孙文昆，21年Java后端。"})
    assert short["greeting_head"] == "我是孙文昆，21年Java后端。"

    noscore = verdict_row("score", job, {"job_id": "j3", "score": 40, "min_score": 60, "passed": False})
    assert "greeting_head" not in noscore, "没有招呼语的那一腿不该凭空多出这一格"


def test_greeting_flow_row_keeps_the_tail_because_head_is_blind_there(profile):
    """末 40 字与末句缺陷标记必须进流水：只有 head 的流水对「错误率控制在。」这类残句是**盲的**。

    这条夹具的形状照 11-06 实测那条挑：正文 100+ 字、缺陷在尾巴上 ⇒ `greeting_head` 里看不到它。
    如果只加断言不加这一格，`greeting_head` 在场而缺陷照样漏网，流水会给出一个 0，
    而那个 0 说的是尺子不是数据。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import verdict_row
    from jobbot.greeting import tail_defect, validate_greeting

    job = {"title": "java全栈工程师", "company": "示例科技", "area": "大连"}
    broken = ("我是孙文昆，负责技术攻坚与逆向工程：主导过日本某大型银行手机银行「目标储蓄计划」核心模块，"
              "并在主导 Oracle→PostgreSQL 数据库迁移中实现了转换准确率 >99.97%，错误率控制在。")
    row = verdict_row("greeting", job, {"job_id": "j1", "score": 96, "min_score": 60, "passed": True,
                                       "source": "ai", "greeting": broken, "elapsed": 40.0})
    # 前提自证：这条正文确实长到 head 装不下，且校验确实放过它
    assert len(broken) > 80, "夹具太短 ⇒ head 就能看见尾巴，这一格失去意义"
    assert "控制在" not in row["greeting_head"], "head 里已经能看见缺陷 ⇒ 这一格的前提没了"
    from jobbot.models import Job

    # `Job` 的 `platform` 是必填位（第一遍我漏了它 ⇒ TypeError，不是判据错，是夹具错）
    target = Job(job_id="j1", platform="boss", title="java全栈工程师", company="示例科技",
                 description="负责后端开发", salary="15-25K")
    ok, _, reason = validate_greeting(broken, profile, target, 120)
    assert ok, f"这格要的是『校验过但读不通』那种正文，校验却拦了：{reason}"
    # 真正的断言：tail 与缺陷标记
    assert row["greeting_tail"] == broken[-40:]
    assert "控制在" in row["greeting_tail"], "尾 40 字没装下那半截 ⇒ 加了这格也照样盲"
    assert row["greeting_tail_defect"], "残句却报空 ⇒ 标记恒真，流水里的 0 就成了假读数"

    clean = "我是孙文昆，主导过 Oracle→PostgreSQL 数据库迁移，转换准确率 99.97%。"
    row2 = verdict_row("greeting", job, {"job_id": "j2", "score": 96, "min_score": 60, "passed": True,
                                         "source": "ai", "greeting": clean})
    assert row2["greeting_tail_defect"] == "", (
        f"合法句被判残 ⇒ 这一格会把好产出算成缺陷：{row2['greeting_tail_defect']}"
    )
    assert tail_defect(clean) == ""

    noscore = verdict_row("score", job, {"job_id": "j3", "score": 40, "min_score": 60, "passed": False})
    assert "greeting_tail" not in noscore and "greeting_tail_defect" not in noscore


def test_flow_row_marks_cache_hits_so_coverage_has_one_honest_denominator():
    """`cached` 要逐行进流水：命中缓存的那行与上一条逐字相同，算进覆盖率就是把一次生成数两遍。

    形状照 11-06 那次页面重注入：同一条岗白问模型 200.0＋209.1 秒，磁盘上是两行一模一样的正文。
    没有这枚键，事后谁也分不开「第二次生成」与「只是命中」，n 只能当上界读。
    两半负对照：非命中必须写成 False（缺键⇒「分不出」会被读成「这批没有重复」）；
    score 那一腿没有招呼语，不许带上这枚键。
    """
    from jobbot.bridge import verdict_row

    job = {"title": "java全栈工程师", "company": "示例科技", "area": "大连"}
    text = "我是孙文昆，主导过 Oracle→PostgreSQL 数据库迁移，转换准确率 99.97%。"
    命中 = verdict_row("greeting", job, {"job_id": "j1", "source": "ai", "greeting": text,
                                        "elapsed": 0.0, "cached": True})
    新生成 = verdict_row("greeting", job, {"job_id": "j1", "source": "ai", "greeting": text,
                                          "elapsed": 61.0})
    assert 命中["cached"] is True
    assert 新生成["cached"] is False, "非命中要写 False 而不是不留键"
    assert 命中["greeting_head"] == 新生成["greeting_head"], "夹具失效：这两行正文本该逐字相同"
    assert "cached" not in verdict_row("score", job, {"job_id": "j3", "score": 40, "passed": False})


def test_flow_row_carries_the_rescued_rejection(profile):
    """「这次成功、上一稿被拒」必须进流水：`greeting_retried_*` 两格是第 59 号盲区唯一的地盘证据。

    三档各挡一种谎：救回⇒有值；一次过⇒有键但为空（缺键会被读成"这代桥不认识这字段"）；
    最终回退⇒`reject_reason` 有值而 `retried_*` 不许把那份原因串过去。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import verdict_row

    job = {"title": "java全栈工程师", "company": "示例科技", "area": "大连"}
    文本 = "我是孙文昆，看到贵司要做Java后端开发，我有丰富经验，主导过统一 API 规范与技术文档。"
    救回 = verdict_row("greeting", job, {"greeting": 文本, "source": "ai",
                                       "retried_reason": "未包含任何简历技能",
                                       "retried_head": "您好，看到这个岗位，方便聊聊吗？"})
    assert 救回["greeting_retried_reason"] == "未包含任何简历技能"
    assert 救回["greeting_retried_head"].startswith("您好，看到这个岗位")
    assert 救回["greeting_reject_reason"] == ""

    一次过 = verdict_row("greeting", job, {"greeting": 文本, "source": "ai"})
    assert "greeting_retried_reason" in 一次过 and 一次过["greeting_retried_reason"] == ""

    回退 = verdict_row("greeting", job, {"greeting": "模板句", "source": "template",
                                       "reject_reason": "AI 返回空文本"})
    assert 回退["greeting_reject_reason"] == "AI 返回空文本"
    assert 回退["greeting_retried_reason"] == ""


def test_fallback_records_the_rejected_text_and_reason(profile):
    """回退不能只留「回退了」：被作废的原文与原因必须进流水。

    这条的形状照 11-06 生产重跑那次造：模型写了一句不含任何档案技能的正文，
    校验判「未包含任何简历技能」⇒ 发出去的是模板，而**当时磁盘上看不到那一句写了什么**。
    正对照=必须能读出原因与原文头；负对照=模板那条不许把 reject 也写成有值。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.greeting import build_greeting
    from jobbot.matcher import score_job
    from jobbot.models import Job

    cfg = _tail_cfg()
    target = Job(job_id="rb-1", platform="boss", title="对日java", company="示例科技",
                 description="负责 Java 微服务开发", salary="15-25K")
    match = score_job(target, profile, cfg.search, cfg.platform("boss").city)

    class NoSkillAI:
        enabled = True

        def write_greeting(self, job, m):
            """实现测试替身的 write_greeting 方法。

            Args:
                self: 当前测试类实例。
                job: 被测职位数据。
                m: 待处理的匹配或模拟对象。
            """
            return "我是孙文昆，日语能力可支撑对日沟通需求。"

    g = build_greeting(NoSkillAI(), profile, target, match, 120, min_chars=cfg.ai.min_greeting_chars)
    assert g.source == "template"
    assert g.reject_reason == "未包含任何简历技能", f"原因没记下来：{g.reject_reason!r}"
    assert "日语能力" in g.reject_head, f"被作废的原文没记下来：{g.reject_head!r}"

    class OkAI:
        enabled = True

        def write_greeting(self, job, m):
            """实现测试替身的 write_greeting 方法。

            Args:
                self: 当前测试类实例。
                job: 被测职位数据。
                m: 待处理的匹配或模拟对象。
            """
            return "我是孙文昆，负责 Java 后端开发，主导 Selenium 脚本维护平台，减少约 40% 工时。"

    ok = build_greeting(OkAI(), profile, target, match, 120, min_chars=cfg.ai.min_greeting_chars)
    assert ok.source == "ai"
    assert ok.reject_reason == "" and ok.reject_head == "", (
        "AI 成功那条不许带 reject（否则流水里的『有原因』分不清是回退还是正常）"
    )

    class OffAI:
        enabled = False  # 与 ai.enabled=False 同形：压根没问模型，不算"回退"

        def write_greeting(self, job, m):
            """实现测试替身的 write_greeting 方法。

            Args:
                self: 当前测试类实例。
                job: 被测职位数据。
                m: 待处理的匹配或模拟对象。
            """
            return None

    off = build_greeting(OffAI(), profile, target, match, 120)
    assert off.source == "template" and off.reject_reason == "" and off.reject_head == "", (
        "AI 关着时不算回退，reject 两格必须留空——否则流水里『有原因』分不清是没问还是答错")


def _tail_cfg():
    """提供 _tail_cfg 辅助逻辑。"""
    from jobbot.config import load_config

    return load_config()


def test_mark_sent_backfills_score_from_verdicts_when_extension_omits_it(cfg, tmp_path):
    """11-11 起日报「分数」列全 0：扩展发 `/mark_sent` 不带 score。桥侧从流水倒找同一 job_id 补上。

    Args:
        cfg: 已加载的应用配置。
        tmp_path: pytest 提供的临时目录路径。
    """
    import dataclasses
    import sqlite3

    from jobbot import bridge
    from jobbot.bridge import make_mark_sent

    base = _ledger_cfg(cfg, tmp_path)
    ledger_cfg = dataclasses.replace(
        base, storage=dataclasses.replace(base.storage, verdicts=tmp_path / "verdicts.jsonl")
    )
    payload = payload_for(ledger_cfg, "weak-002")
    bridge._RESULT_CACHE.clear()
    (tmp_path / "verdicts.jsonl").write_text(
        json.dumps({"stage": "greeting", "job_id": payload["job"]["id"], "score": 83}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    result = make_mark_sent(ledger_cfg, {**payload, "run": "r-score"})
    assert result["ok"] is True, result
    with sqlite3.connect(ledger_cfg.storage.db) as con:
        got = con.execute(
            "SELECT score FROM applications WHERE job_id=?", (payload["job"]["id"],)
        ).fetchone()
    assert got[0] == 83, "扩展没带 score 时，桥必须从流水补上（否则日报分数列恒 0）"


def test_mark_sent_prefers_payload_score_over_verdicts(cfg, tmp_path):
    """负对照：扩展真带了分数时以它为准，流水补不覆盖。

    Args:
        cfg: 已加载的应用配置。
        tmp_path: pytest 提供的临时目录路径。
    """
    import dataclasses
    import sqlite3

    from jobbot import bridge
    from jobbot.bridge import make_mark_sent

    base = _ledger_cfg(cfg, tmp_path)
    ledger_cfg = dataclasses.replace(
        base, storage=dataclasses.replace(base.storage, verdicts=tmp_path / "verdicts.jsonl")
    )
    payload = payload_for(ledger_cfg, "weak-002")
    bridge._RESULT_CACHE.clear()
    (tmp_path / "verdicts.jsonl").write_text(
        json.dumps({"stage": "greeting", "job_id": payload["job"]["id"], "score": 83}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    result = make_mark_sent(ledger_cfg, {**payload, "score": 96, "run": "r-score"})
    assert result["ok"] is True, result
    with sqlite3.connect(ledger_cfg.storage.db) as con:
        got = con.execute(
            "SELECT score FROM applications WHERE job_id=?", (payload["job"]["id"],)
        ).fetchone()
    assert got[0] == 96


def test_card_scan_distinguishes_polluted_from_clean():
    """第 12 号丙：度量落在每一行上，但**一条判定都不动**——先要求这把切刀分得开两种形状。"""
    from jobbot.bridge import card_scan

    污染 = ("职位描述 Java 后端 负责订单服务 熟悉 Spring Boot 与 MySQL 加分项 消息队列 "
            "上海 软件开发工程师 20-40K 北京 AI 智能体平台工程师 15-30K")
    干净 = ("职位描述 Java 后端 负责大连订单服务，Base 深圳 20-30K，五险一金；"
            "要求接受应届生可投（1-3 年），熟练 Spring Boot、MySQL。")
    数污, 首污 = card_scan(污染)
    数净, 首净 = card_scan(干净)
    assert 数污 >= 2 and 首污 is not None and 首污 > 0, (数污, 首污)
    # 「Base 深圳 20-30K」是合法的本岗写法：只有城市与薪资、没有中间那段职位名 ⇒ 不算列表卡
    assert (数净, 首净) == (0, None), (数净, 首净)


def test_flow_row_carries_the_desc_shape_fields(tmp_cfg):
    """score 行也要带得上三格：否则事后只能翻快照帧才知道"这一岗的正文混过列表卡"。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    from jobbot.bridge import verdict_row

    载荷正文 = ("职位描述 Java 后端 三年经验 负责订单与结算服务 "
                "杭州 Java游戏服务端开发 11-22K 苏州 Java 开发工程师 15-30K")
    行 = verdict_row("score", {"title": "Java 后端", "company": "某某科技", "area": "深圳·南山区",
                              "description": 载荷正文},
                    {"job_id": "j-desc-1", "score": 72, "min_score": 60, "passed": True, "risks": []})
    assert 行["desc_chars"] == len(载荷正文)
    assert 行["desc_card_hits"] == 2, 行["desc_card_hits"]
    assert 行["desc_first_card"] == 载荷正文.index("杭州 Java"), 行["desc_first_card"]

    没正文 = verdict_row("score", {"title": "Java 后端", "company": "某某科技"},
                         {"job_id": "j-desc-2", "score": 55, "min_score": 60, "passed": False, "risks": []})
    assert (没正文["desc_chars"], 没正文["desc_card_hits"], 没正文["desc_first_card"]) == (0, 0, None), 没正文


# ---- 11-18 第一百六十六批落的两格：正文入口截卡（#12 甲′）与招呼语行的分数与闸同底（#21 甲） ----

def _脏正文():
    """形状取自 11-18 平台实跑的那批：本岗正文后面并进了列表页其它岗位（`城市 职位 薪资`）。"""
    本岗 = ("职位描述 负责 Java 后端与 Spring Boot 微服务，做高并发订单系统，熟悉 MySQL 与 Redis 调优；"
             "参与过从选型、压测到上线的完整一轮，负责统一 API 规范与技术文档，带过 4 人小组做技术选型与线上排障，"
             "主导过 Oracle→PostgreSQL 数据库迁移与回归测试平台建设，长期支撑金融与通信客户的交易类系统。")
    隔壁 = " 北京 Java高级开发 30-45K 上海 支付后端开发 25-40K 深圳 大数据平台开发 35-60K"
    return 本岗 + 隔壁, 本岗


def test_clean_description_keeps_only_this_job(tmp_path):
    """甲′：第一枚列表卡（且出现在 120 字之后）之后的内容在**入口**就丢掉，四路吃同一份干净文本。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    from jobbot.bridge import card_scan, clean_description, job_from_payload

    脏, 干净 = _脏正文()
    assert len(脏) > 120 and len(干净) < len(脏)
    取 = clean_description(脏)
    assert 取 == 干净.rstrip(), 取[-40:]
    assert card_scan(取)[0] == 0, "截完还留着列表卡 ⇒ 截的位置不对"
    # 同一条岗走完整入口：评分/排除词/精排/提示词四条路读的都是 `job.description`
    回 = job_from_payload({"job": {"id": "x1", "title": "Java后端", "company": "某司", "description": 脏}})
    assert 回.description == 干净.rstrip(), 回.description[-40:]


def test_verdict_row_carries_strip_and_ai_material_fields():
    """第 28 号（戊）与第 6 号直接度量的三格必须进流水，且**旧调用形不许崩**。

    切除只留痕不写盘＝事后分不清"模板率降了"是模型变好还是我们改了句子；
    `job_asks_ai` 是那枚度量的分母，缺它就只剩分子（点数看着像 0 命中）。
    负对照：`result` 里根本没有这三枚键时（旧代码路径／缓存行）⇒ 落成 0/False/""，不能抛 KeyError。
    """
    from jobbot.bridge import verdict_row

    岗 = {"title": "AI应用开发工程师", "company": "示例科技", "area": "深圳"}
    行 = verdict_row("greeting", 岗, {"job_id": "n1", "score": 80, "passed": True, "source": "ai",
                                     "greeting": "我是孙文昆，看到贵司要做AI应用，我在Java后端开发上有经验。",
                                     "self_negation": 2, "ai_material": "Cursor", "job_asks_ai": True})
    assert 行["greeting_self_negation"] == 2, 行["greeting_self_negation"]
    assert 行["greeting_ai_material"] == "Cursor" and 行["job_asks_ai"] is True

    旧 = verdict_row("greeting", 岗, {"job_id": "n2", "score": 80, "passed": True, "source": "ai",
                                     "greeting": "我是孙文昆，看到贵司要做后端开发，我在Java后端开发上有经验。"})
    assert 旧["greeting_self_negation"] == 0 and 旧["job_asks_ai"] is False and 旧["greeting_ai_material"] == "", 旧


def test_verdict_row_keeps_both_lengths():
    """第 12 号（甲′）落盘的那对长度：`desc_chars`＝原始、`desc_kept_chars`＝真喂给评分的那份。

    只留前者会被人读成"截了还数得到 2000 字"，只留后者就看不出截了多少 ⇒ 两枚必须并排在盘上。
    负对照用同一份夹具的**头部**（把正文从第一枚卡起截头 ⇒ 卡落在 120 字之前）：
    按设计那种情况不截（宁可不截，截错＝把本岗要求砍掉），所以两枚必须相等。
    """
    from jobbot.bridge import CARD_TRIM_FROM, card_scan, clean_description, verdict_row

    脏, 干净 = _脏正文()
    数, 首 = card_scan(脏)
    assert 首 is not None and 首 >= CARD_TRIM_FROM, f"夹具前提没了：首卡@{首}＜{CARD_TRIM_FROM} ⇒ 本来就不该截"
    行 = verdict_row("score", {"title": "Java后端", "company": "某司", "description": 脏},
                     {"job_id": "keep-1", "score": 70, "passed": True})
    assert 行["desc_chars"] == len(脏) and 行["desc_card_hits"] == 数, 行
    assert 行["desc_kept_chars"] == len(clean_description(脏)) == len(干净.rstrip()), 行["desc_kept_chars"]
    assert 行["desc_kept_chars"] < 行["desc_chars"], "两枚相等＝这一格没在量截断，验收尺的『该截没截』那档也就恒盲"

    早 = 脏[首:]
    行早 = verdict_row("score", {"title": "Java后端", "company": "某司", "description": 早},
                       {"job_id": "keep-2", "score": 70, "passed": True})
    assert 行早["desc_card_hits"] > 0, "负对照的前提：这份头部里必须真有列表卡"
    assert 行早["desc_kept_chars"] == 行早["desc_chars"], "卡在前 120 字内却截了 ⇒ 把本岗要求砍掉的那种误伤"


def test_clean_description_leaves_early_card_alone():
    """负对照（不许截错本岗自己写的薪资行）：卡出现在前 120 字内 ⇒ 无法证明是隔壁岗 ⇒ 一字不动。"""
    from jobbot.bridge import clean_description

    短句 = "岗位职责 深圳 Java开发 20-35K：负责订单服务与 MySQL 优化，参与微服务治理。"
    assert len(短句) < 120, f"夹具要落在 120 字下界之内才测得到这条规则：{len(短句)}"
    assert clean_description(短句) == 短句, clean_description(短句)


def test_greeting_row_score_is_the_merged_one(tmp_path, monkeypatch):
    """第 21 号甲：招呼语那行流水的 `score` 要与投递闸同底（合并分），规则分另存 `rule_score`。

    现场凭据（11-18 三场 7 枚）：台账写 80/92/76/96…、闸用的是 77/76/69/83…，差 −8～+16 两侧都有
    ⇒ 报表上的数字与"为什么发/没发"不是同一枚。这格把两侧钉死：两枚都在，但谁是决策数写清。

    Args:
        tmp_path: pytest 提供的临时目录路径。
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
    """
    from jobbot.bridge import _merged_score_for, verdict_row

    cache = {"k": {"job_id": "j9", "ai_applied": True, "score": 76, "rule_score": 92, "ai_fit": 65}}
    monkeypatch.setattr("jobbot.bridge._RESULT_CACHE", cache)
    assert _merged_score_for(_cfg(tmp_path), "j9") == 76

    行 = verdict_row("greeting", {"title": "T", "company": "C", "area": "大连", "description": "d"},
                     {"job_id": "j9", "greeting": "您好，我是孙文昆，熟悉 Java。", "source": "ai",
                      "score": 76, "rule_score": 92, "min_score": 60, "passed": True})
    assert 行["score"] == 76 and 行["rule_score"] == 92, 行
    # 取不到合并分（没精排/桥刚重启）才退回规则分，且照样留下 `rule_score`
    assert _merged_score_for(_cfg(tmp_path), "没有这枚岗") is None


def _cfg(tmp_path):
    """提供 _cfg 辅助逻辑。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    from jobbot.config import load_config
    return load_config()
