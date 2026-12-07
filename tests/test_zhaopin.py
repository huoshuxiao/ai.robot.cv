"""验证智联解析、平台隔离、扩展交互、自动投递与访问限制。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from jobbot.adapters import ZhaopinAdapter
from jobbot.adapters.boss import load_selectors
from jobbot.adapters.zhaopin import parse_job_cards, parse_job_detail
from jobbot.bridge import city_for_payload, job_from_payload, make_mark_sent
from jobbot.cli import _login_cookie_present, _make_adapter, main
from jobbot.extension_import import import_extension_results
from jobbot.models import Job
from jobbot.simulation import simulate_jobs
from jobbot.storage import Storage

SEARCH_HTML = """
<div class="joblist-box__item">
  <a class="joblist-box__iteminfo" href="/jobdetail/CCZP001J001.htm">
    <span class="joblist-box__iteminfo__title">Java后端开发工程师</span>
    <span class="company__title">大连智联样例科技</span>
    <span class="joblist-box__iteminfo__salary">15-25K</span>
    <span class="joblist-box__iteminfo__job">大连·甘井子区</span>
    <span class="joblist-box__iteminfo__tag">3-5年</span>
    <span class="joblist-box__iteminfo__tag">本科</span>
  </a>
</div>
<div class="joblist-box__item">
  <a class="joblist-box__iteminfo" href="/jobdetail/CCZP002J002.htm">
    <span class="joblist-box__iteminfo__title">Java开发工程师</span>
    <span class="company__title">北京智联样例网络</span>
    <span class="joblist-box__iteminfo__salary">25-35K</span>
    <span class="joblist-box__iteminfo__job">北京·海淀区</span>
  </a>
</div>
"""

DETAIL_HTML = """
<div class="job-detail__title">Java后端开发工程师</div>
<div class="company__title">大连智联样例科技</div>
<div class="job-detail__salary">15-25K</div>
<div class="job-detail__location">大连·甘井子区</div>
<div class="job-detail__tags"><li>Spring Boot</li><li>MySQL</li></div>
<div class="describtion__detail-content">负责 Java 后端服务开发，使用 Spring Boot、MySQL、Redis。</div>
"""


def test_zhaopin_card_and_detail_parse(cfg):
    """验证 zhaopin card and detail parse 的预期行为。

    Args:
        cfg: 已加载的应用配置。
    """
    selectors = load_selectors(cfg.platform("zhaopin").selectors)
    jobs = parse_job_cards(SEARCH_HTML, "zhaopin", selectors)
    assert [job.job_id for job in jobs] == ["CCZP001J001", "CCZP002J002"]
    assert jobs[0].company == "大连智联样例科技"
    assert jobs[0].salary == "15-25K"
    assert jobs[0].location == "大连·甘井子区"
    assert jobs[0].tags == ["3-5年", "本科"]
    detailed = parse_job_detail(DETAIL_HTML, jobs[0], selectors)
    assert "Spring Boot" in detailed.description
    assert "Spring Boot" in detailed.tags and "MySQL" in detailed.tags
    assert detailed.url.endswith("CCZP001J001.htm")


def test_zhaopin_adapter_factory_does_not_start_browser(cfg, profile):
    """验证 zhaopin adapter factory does not start browser 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    adapter = _make_adapter(cfg, profile, "zhaopin", headless=True)
    assert isinstance(adapter, ZhaopinAdapter)
    assert adapter.platform.name == "zhaopin"
    assert adapter.selectors["search_url"].startswith("https://sou.zhaopin.com/")


def test_zhaopin_login_cookie_uses_configured_host(tmp_path, cfg):
    """验证 zhaopin login cookie uses configured host 的预期行为。

    Args:
        tmp_path: pytest 提供的临时目录路径。
        cfg: 已加载的应用配置。
    """
    profile_dir = tmp_path / "profile"
    db = profile_dir / "Default" / "Network" / "Cookies"
    db.parent.mkdir(parents=True)
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE cookies (host_key TEXT, name TEXT)")
        conn.execute("INSERT INTO cookies VALUES ('.zhaopin.com', 'at')")
    assert _login_cookie_present(
        profile_dir, "zhaopin", cfg.platform("zhaopin").selectors
    )
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM cookies")
        conn.execute("INSERT INTO cookies VALUES ('www.zhipin.com', 'zp_token')")
    assert not _login_cookie_present(
        profile_dir, "zhaopin", cfg.platform("zhaopin").selectors
    )


def test_simulate_zhaopin_cli_uses_selected_platform(tmp_cfg, tmp_profile, capsys):
    """验证 simulate zhaopin cli uses selected platform 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    fixture = tmp_cfg.root / "examples" / "zhaopin_simulation_jobs.json"
    storage = Storage(tmp_cfg.storage.db)
    before = storage.status_counts("zhaopin")
    code = main([
        "--config", str(tmp_cfg.path), "simulate", "--platform", "zhaopin",
        "--fixture", str(fixture), "--limit", "10",
    ])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "平台 zhaopin" in out
    assert "未写入投递台账" in out
    assert storage.status_counts("zhaopin") == before
    reports = sorted((tmp_cfg.root / "simulations").glob("sim-*.json"))
    assert reports
    result = json.loads(reports[-1].read_text(encoding="utf-8"))
    assert result["platform"] == "zhaopin"
    assert result["simulated"] is True
    assert {item["job"]["job_id"] for item in result["selected"]} == {
        "CCZP001J001", "CCZP002J002"
    }
    reasons = {item["job_id"]: item["reason"] for item in result["skipped"]}
    assert "同公司同职位" in reasons["CCZP003J003"]
    assert "薪资" in reasons["CCZP004J004"]
    assert "驻外" in reasons["CCZP005J005"] or "日本" in reasons["CCZP005J005"]
    assert "学历" in reasons["CCZP006J006"] or "外语" in reasons["CCZP006J006"]


def test_simulation_platform_quota_is_isolated(tmp_cfg, tmp_profile):
    """验证 simulation platform quota is isolated 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
    """
    storage = Storage(tmp_cfg.storage.db)
    job = Job(
        platform="boss", job_id="same-id", title="Java后端开发工程师",
        company="同岗公司", salary="15-25K", location="大连",
        description="负责 Java 后端开发，使用 Spring Boot、MySQL、Redis。",
        tags=["Java", "Spring Boot"], raw={"search_city": "大连"},
    )
    storage.record_planned(job, 90, "hi", "boss-run")
    storage.mark_sent("boss", job.job_id)
    zhaopin_job = Job.from_dict({**job.__dict__, "platform": "zhaopin"})
    result = simulate_jobs(
        tmp_cfg, tmp_profile, storage, [zhaopin_job], limit=1, platform_name="zhaopin"
    )
    assert result["platform"] == "zhaopin"
    assert [item["job"]["job_id"] for item in result["selected"]] == ["same-id"]


def test_bridge_payload_platform_city_and_ledger_are_isolated(tmp_cfg, tmp_profile):
    """验证 bridge payload platform city and ledger are isolated 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
    """
    payload = {
        "platform": "zhaopin",
        "job": {
            "id": "same-id", "platform": "zhaopin", "title": "Java后端开发工程师",
            "company": "同岗公司", "salary": "15-25K", "area": "大连",
            "description": "负责 Java 后端开发，使用 Spring Boot、MySQL、Redis。",
            "tags": ["Java", "Spring Boot"], "searchCity": "大连",
        },
    }
    job = job_from_payload(payload)
    assert job.platform == "zhaopin"
    assert city_for_payload(tmp_cfg, payload) == "大连"
    storage = Storage(tmp_cfg.storage.db)
    boss_job = Job.from_dict({**job.__dict__, "platform": "boss"})
    storage.record_planned(boss_job, 90, "hi", "boss-run")
    storage.mark_sent("boss", boss_job.job_id)
    result = make_mark_sent(tmp_cfg, {**payload, "score": 80, "run": "zp-run"}, logger=None)
    assert result["ok"] is True
    assert storage.get("zhaopin", "same-id")["status"] == "sent"
    assert storage.get("boss", "same-id")["status"] == "sent"


def test_extension_import_uses_selected_platform(tmp_cfg):
    """验证 extension import uses selected platform 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    storage = Storage(tmp_cfg.storage.db)
    payload = {
        "run": "zp-import",
        "records": [{
            "status": "sent",
            "job": {"id": "zp-import-1", "title": "Java开发工程师", "company": "智联公司"},
        }],
    }
    counts = import_extension_results(storage, payload, "zhaopin")
    assert counts["sent"] == 1
    assert storage.get("zhaopin", "zp-import-1")["status"] == "sent"
    assert storage.get("boss", "zp-import-1") is None


def test_zhaopin_extension_matches_search_root(tmp_cfg):
    """验证 zhaopin extension matches search root 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "extension" / "manifest.json").read_text(encoding="utf-8"))
    content = (root / "extension" / "content.js").read_text(encoding="utf-8")
    assert manifest["version"] == "0.5.80"
    assert "offscreen" in manifest["permissions"]
    assert "https://i.zhaopin.com/*" in manifest["host_permissions"]
    assert "https://i.zhaopin.com/im*" in manifest["content_scripts"][0]["matches"]
    assert "scripting" in manifest["permissions"]
    assert "https://sou.zhaopin.com/*" in manifest["content_scripts"][0]["matches"]
    assert "https://www.zhaopin.com/jobs/*" in manifest["content_scripts"][0]["matches"]
    assert any(block.get("world") == "MAIN" and block.get("js") == ["zhaopin.js"]
               for block in manifest["content_scripts"])
    assert 'location.pathname === "/"' in content
    assert 'card.getAttribute("data-jobbot-job")' in content
    assert 'card.hasAttribute("data-jobbot-job")' in content
    assert ".summary-planes__prechat" in content
    assert "const numeric = match[1].match(/J(\\d+)$/);" in content
    assert "autoSendCanResume" in content
    assert 'required("jobbot_exclude_companies")' in content
    assert 'required("jobbot_max_pages")' in content
    assert "autoPlanNextAction" in content
    assert "planCompanyTitleDuplicate(state, job)" in content
    assert 'required("jobbot_limit")' in content
    assert 'required("jobbot_max_pages")' in content
    assert "nextSendAt" in content
    assert "navigator.locks.request" in content
    assert "职位城市「${job.area}」不在搜索城市「${planCity}」" in content
    assert "companyExclusionHit(job, state.excludeCompanies || [])" in content
    assert "公司名命中排除词" in content
    assert "zhaopinSendConfirmed" in content
    assert 'IS_ZHAOPIN && location.hostname !== "i.zhaopin.com"' in content
    assert "zhaopinChatActivation(button.el)" in content
    assert "await activateChatButton(button, current.job)" in content
    assert 'waitFor(".im-sender__send-btn", 15000)' in content
    assert "await waitFor(chatInputSelector(), 15000)" in content
    assert 'const resultEvent = "jobbot:zhaopin-prechat-result"' in content
    assert 'new CustomEvent("jobbot:zhaopin-prechat"' in content
    main = (root / "extension" / "zhaopin.js").read_text(encoding="utf-8")
    assert 'eventName: "preChat"' in main
    assert "String(job.positionId) !== jobId" in main
    assert "jobbot:zhaopin-prechat-result" in main
    assert ".im-message__bubble--me .im-msg-text" in content
    assert ".im-session-item__preview-text" in content
    assert "IS_ZHAOPIN ? 60000 : 20000" in content
    assert "document.body.innerText.includes(snippet)" not in content
    assert ".deliver-greeting-modal" in content
    assert "sendButton.disabled" in content
    assert "requestAiResult" in content
    assert "jobbotAiTransport" in content
    background = (root / "extension" / "background.js").read_text(encoding="utf-8")
    assert "ensureOffscreen" in background
    assert "chrome.offscreen.createDocument" in background
    assert "startAiResult" in background
    assert "offscreen_ai_result" in background
    assert "jobbotAiResult:" in background
    assert (root / "extension" / "offscreen.html").exists()
    assert "chrome.runtime.onMessage" in (root / "extension" / "offscreen.js").read_text(encoding="utf-8")
    assert "offscreen_ai_result" in (root / "extension" / "offscreen.js").read_text(encoding="utf-8")


def test_zhaopin_widget_prechat_checks_job_identity(root):
    """验证 zhaopin widget prechat checks job identity 的预期行为。

    Args:
        root: 仓库根目录或测试指定的根路径。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node 不可用")
    source = (root / "extension" / "zhaopin.js").read_text(encoding="utf-8")
    script = f"""
      const vm = require('vm');
      const source = {json.dumps(source)};
      const run = (positionId) => {{
        const listeners = {{}};
        const posts = [];
        const results = [];
        const window = {{
          addEventListener: (name, fn) => {{(listeners[name] ||= []).push(fn);}},
          dispatchEvent: (event) => {{(listeners[event.type] || []).forEach((fn) => fn(event));}},
          setInterval: () => 0,
          __INITIAL_STATE__: {{
            jobDetail: {{detailedPosition: {{
              positionId, cityId: 530, number: 'CC120543470J40982393815',
              companyRootId: 12054347, staff: {{id: 1114053190}}, name: 'JAVA后端工程师-北京',
              companyId: 12054347, hasAppliedPosition: true, rpoProxy: false,
              subJobTypeLevel: '9000300110000',
            }}}},
            reportData: {{preactionid: 'action'}}, passportWidgetRefer: 'refer',
          }},
          zpWidget: {{postMessage: (...args) => posts.push(args)}},
        }};
        class CustomEvent {{
          constructor(type, init) {{this.type = type;this.detail = init.detail;}}
        }}
        window.addEventListener('jobbot:zhaopin-prechat-result', (event) => results.push(event.detail));
        const context = {{
          window, document: {{querySelectorAll: () => [], documentElement: {{}}}},
          MutationObserver: class {{observe() {{}}}}, setInterval: () => 0, CustomEvent,
        }};
        vm.runInNewContext(source, context);
        window.dispatchEvent(new CustomEvent('jobbot:zhaopin-prechat', {{
          detail: {{requestId: 'r1', jobId: '40982393815'}},
        }}));
        return {{posts, results}};
      }};
      const good = run(40982393815);
      if (good.posts.length !== 1 || !good.results[0].ok) throw new Error('匹配岗位未调用官方会话事件');
      const payload = good.posts[0][1];
      if (payload.jobId !== 40982393815 || payload.staffId !== 1114053190 ||
          payload.jobNumbers[0] !== 'CC120543470J40982393815') {{
        throw new Error('会话载荷没有绑定目标岗位');
      }}
      const bad = run(999);
      if (bad.posts.length !== 0 || bad.results[0].ok) throw new Error('错岗位仍被放行');
      console.log('ZHAOPIN_WIDGET_PRECHAT_POS=1 NEG=1 RED=0');
    """
    result = subprocess.run([node, "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert "POS=1 NEG=1 RED=0" in result.stdout


def test_zhaopin_chat_input_selector_ignores_extension_panel(root):
    """验证 zhaopin chat input selector ignores extension panel 的预期行为。

    Args:
        root: 仓库根目录或测试指定的根路径。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node 不可用")
    content = (root / "extension" / "content.js").read_text(encoding="utf-8")
    body = content.split("// BEGIN zhaopinChatInputSelector", 1)[1].split(
        "// END zhaopinChatInputSelector", 1
    )[0]
    script = f"""
      const body = {json.dumps(body)};
      const run = (source, isZhaopin) => new Function(
        'IS_ZHAOPIN', 'CHAT_INPUT', source + '\\nreturn chatInputSelector();'
      )(isZhaopin, 'textarea, .chat-input');
      if (run(body, true) !== '.im-sender__input') throw new Error('智联未锁定平台输入框');
      if (run(body, false) !== 'textarea, .chat-input') throw new Error('BOSS 输入框口径被改');
      const broken = body.replace('".im-sender__input"', '"textarea"');
      if (broken === body || run(broken, true) !== 'textarea') throw new Error('负对照没有命中旧选择器');
      console.log('ZHAOPIN_CHAT_INPUT_POS=2 NEG=1 RED=0');
    """
    result = subprocess.run([node, "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert "POS=2 NEG=1 RED=0" in result.stdout


def test_zhaopin_job_id_normalizes_leading_zero(root):
    """智联详情 URL 的前导零岗位号必须与计划岗位号一致。

    Args:
        root: 仓库根目录或测试指定的根路径。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node 不可用")
    content = (root / "extension" / "content.js").read_text(encoding="utf-8")
    body = content.split("// BEGIN zhaopinJobId", 1)[1].split(
        "// END zhaopinJobId", 1
    )[0]
    script = f"""
      const body = {json.dumps(body)};
      const run = (source) => new Function(source + '\\nreturn zhaopinJobId;')();
      const fn = run(body);
      if (fn('/jobdetail/CZ120537350J00114300610.htm') !== '114300610') throw new Error('前导零未归一化');
      if (fn('/jobdetail/CC857441410J40642583101.htm') !== '40642583101') throw new Error('普通数字岗位号被改坏');
      if (fn('/jobdetail/CCL1307987640J40934183503.htm') !== '40934183503') throw new Error('带前缀岗位号被改坏');
      if (fn('/jobs/') !== '') throw new Error('非详情页未返回空');
      const broken = body.replace('replace(/^0+', 'replace(/^9+');
      if (broken === body || run(broken)('/jobdetail/CZ120537350J00114300610.htm') === '114300610') {{
        throw new Error('负对照没有复现旧前导零行为');
      }}
      console.log('ZHAOPIN_JOB_ID_POS=4 NEG=1 RED=0');
    """
    result = subprocess.run([node, "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert "ZHAOPIN_JOB_ID_POS=4 NEG=1 RED=0" in result.stdout


def test_zhaopin_chat_button_requires_pointer_sequence(root):
    """验证 zhaopin chat button requires pointer sequence 的预期行为。

    Args:
        root: 仓库根目录或测试指定的根路径。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node 不可用")
    content = (root / "extension" / "content.js").read_text(encoding="utf-8")
    body = content.split("// BEGIN zhaopinChatActivation", 1)[1].split(
        "// END zhaopinChatActivation", 1
    )[0]
    script = f"""
      const body = {json.dumps(body)};
      const run = (source) => {{
        const events = [];
        const el = {{dispatchEvent: (event) => events.push(event)}};
        class MouseEvent {{
          constructor(type, init) {{Object.assign(this, {{type}}, init);}}
        }}
        new Function('MouseEvent', 'window', 'el', source + '\\nzhaopinChatActivation(el);')(
          MouseEvent, {{}}, el
        );
        return events;
      }};
      const expected = ['pointerover', 'pointerenter', 'pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'];
      const got = run(body);
      if (JSON.stringify(got.map((event) => event.type)) !== JSON.stringify(expected)) {{
        throw new Error('智联沟通按钮事件序列不完整');
      }}
      if (!got.every((event) => event.bubbles && event.cancelable && event.button === 0)) {{
        throw new Error('指针事件参数不完整');
      }}
      const broken = body.replace(', "click"', '');
      if (broken === body || run(broken).length !== expected.length - 1) {{
        throw new Error('负对照没有真实摘掉 click 事件');
      }}
      console.log('ZHAOPIN_CHAT_ACTIVATION_POS=1 NEG=1 RED=0');
    """
    result = subprocess.run([node, "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert "POS=1 NEG=1 RED=0" in result.stdout


def test_zhaopin_send_confirmation_requires_own_bubble(root):
    """验证 zhaopin send confirmation requires own bubble 的预期行为。

    Args:
        root: 仓库根目录或测试指定的根路径。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node 不可用")
    content = (root / "extension" / "content.js").read_text(encoding="utf-8")
    body = content.split("// BEGIN zhaopinSendConfirmation", 1)[1].split(
        "// END zhaopinSendConfirmation", 1
    )[0]
    script = f"""
      const greeting = "我是孙文昆，看到贵司要做Java后端开发及系统迁移。";
      let candidates = [];
      const qa = (selector) => selector.includes(".im-message__bubble--me") ? candidates : [];
      const text = (el) => el.textContent;
      {body}
      if (zhaopinSendConfirmed(greeting)) throw new Error("输入框正文被误判为已发送");
      candidates = [{{textContent: greeting}}];
      if (!zhaopinSendConfirmed(greeting)) throw new Error("真实本人气泡未确认");
      candidates = [{{textContent: greeting}}];
      if (!zhaopinSendConfirmed(greeting)) throw new Error("会话预览里的完整正文未确认");
      candidates = [{{textContent: "我是孙文昆，看到贵司要做"}}];
      if (zhaopinSendConfirmed(greeting)) throw new Error("通用开头被误判为完整正文");
      console.log("ZHAOPIN_CONFIRM_TEETH=4 RED=0");
    """
    result = subprocess.run([node, "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert "RED=0" in result.stdout


def test_auto_plan_pagination_action(root):
    """验证 auto plan pagination action 的预期行为。

    Args:
        root: 仓库根目录或测试指定的根路径。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node 不可用")
    content = (root / "extension" / "content.js").read_text(encoding="utf-8")
    body = content.split("// BEGIN autoPlanNextAction", 1)[1].split(
        "// END autoPlanNextAction", 1
    )[0]
    script = f"""
      {body}
      const base = {{results: [], limit: 10, page: 1, maxPages: 5, queueIndex: 0, queue: [{{}},{{}}]}};
      const cases = [
        [base, true, {{action: 'page', page: 2}}],
        [{{...base, page: 5}}, true, {{action: 'queue', queueIndex: 1}}],
        [{{...base, page: 1}}, false, {{action: 'queue', queueIndex: 1}}],
        [{{...base, results: Array(10)}}, true, {{action: 'done'}}],
        [{{...base, page: 5, queueIndex: 1}}, true, {{action: 'done'}}],
      ];
      for (const [state, allowPage, want] of cases) {{
        const got = autoPlanNextAction(state, allowPage);
        if (JSON.stringify(got) !== JSON.stringify(want)) throw new Error(JSON.stringify({{state, got, want}}));
      }}
      console.log('AUTO_PLAN_PAGINATION_CASES=5 RED=0');
    """
    result = subprocess.run([node, "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert "RED=0" in result.stdout


def test_auto_send_timing_guard(root):
    """验证 auto send timing guard 的预期行为。

    Args:
        root: 仓库根目录或测试指定的根路径。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node 不可用")
    content = (root / "extension" / "content.js").read_text(encoding="utf-8")
    body = content.split("// BEGIN autoSendTiming", 1)[1].split(
        "// END autoSendTiming", 1
    )[0]
    delay_body = content.split("// BEGIN autoSendDelayMs", 1)[1].split("\n", 1)[1].split(
        "// END autoSendDelayMs", 1
    )[0]
    script = f"""
      const PLATFORM = 'boss';
      const AUTO_SEND_KEY = 'jobbotAutoSendState';
      let tail = Promise.resolve();
      const navigator = {{locks: {{request: (name, operation) => {{
        const result = tail.then(operation);
        tail = result.catch(() => {{}});
        return result;
      }}}}}};
      let active = 0;
      let maxActive = 0;
      {body}
      {delay_body}
      if (autoSendWaitMs({{nextSendAt: 1000}}, 0) !== 1000) throw new Error('未来闸值算错');
      if (autoSendWaitMs({{nextSendAt: 1000}}, 1200) !== 0) throw new Error('过期闸值未放行');
      const timed = {{nextSendAt: 0, minIntervalSeconds: 20, records: [{{time: new Date(1000).toISOString()}}]}};
      if (autoSendWaitMs(timed, 10000) !== 11000) throw new Error('最后记录时间未兜住最小间隔');
      if (autoSendWaitMs(timed, 21000) !== 0) throw new Error('达到最小间隔后未放行');
      const operation = async () => {{
        active += 1;
        maxActive = Math.max(maxActive, active);
        await new Promise(resolve => setTimeout(resolve, 20));
        active -= 1;
      }};
      await Promise.all([
        withAutoSendLock({{run: 'r1'}}, operation),
        withAutoSendLock({{run: 'r1'}}, operation),
      ]);
      if (maxActive !== 1) throw new Error('并发标签页绕过单飞锁');
      const sendMin = autoSendDelayMs({{minIntervalSeconds: 20, maxIntervalSeconds: 45}}, () => 0);
      const sendMax = autoSendDelayMs({{minIntervalSeconds: 20, maxIntervalSeconds: 45}}, () => 1);
      if (sendMin !== 20000 || sendMax !== 45000) throw new Error('发送随机间隔仍为 NaN 或边界错');
      console.log('AUTO_SEND_TIMING_CASES=7 RED=0');
    """
    result = subprocess.run([node, "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert "RED=0" in result.stdout


def test_auto_navigation_delay_is_configured_random_interval(root):
    """验证 auto navigation delay is configured random interval 的预期行为。

    Args:
        root: 仓库根目录或测试指定的根路径。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node 不可用")
    content = (root / "extension" / "content.js").read_text(encoding="utf-8")
    body = content.split("// BEGIN autoNavigationDelayMs", 1)[1].split(
        "// END autoNavigationDelayMs", 1
    )[0]
    script = f"""
      {body}
      const navState = {{minNavigationSeconds: 2, maxNavigationSeconds: 5}};
      if (autoNavigationDelayMs(navState, () => 0) !== 2000) throw new Error('下限错');
      if (autoNavigationDelayMs(navState, () => 1) !== 5000) throw new Error('上限错');
      const zeroState = {{minNavigationSeconds: 0, maxNavigationSeconds: 0}};
      if (autoNavigationDelayMs(zeroState, () => 0.5) !== 0) throw new Error('零 interval 错');
      console.log('NAVIGATION_DELAY_CASES=3 RED=0');
    """
    result = subprocess.run([node, "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert "RED=0" in result.stdout


def test_platform_guard_stops_without_bypass(root):
    """验证 platform guard stops without bypass 的预期行为。

    Args:
        root: 仓库根目录或测试指定的根路径。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node 不可用")
    content = (root / "extension" / "content.js").read_text(encoding="utf-8")
    body = content.split("// BEGIN platformGuard", 1)[1].split(
        "// END platformGuard", 1
    )[0]
    script = f"""
      const location = {{href: 'https://www.zhipin.com/web/geek/job'}};
      const document = {{body: {{innerText: 'Java 后端开发'}}}};
      const q = () => null;
      const setStatus = (value) => {{ globalThis.status = value; }};
      const console = {{error: () => {{}}, log: (value) => process.stdout.write(value + '\\n')}};
      {body}
      if (platformGuardReason(location.href, document.body.innerText, false) !== '') throw new Error('正常页误拦');
      const verifyUrl = 'https://www.zhipin.com/web/passport/zp/verify.html';
      if (!platformGuardReason(verifyUrl, '', false)) throw new Error('验证 URL 未拦');
      if (!platformGuardReason('https://x/', '请完成安全验证', false)) throw new Error('验证文案未拦');
      if (!platformGuardReason('https://x/', '', true)) throw new Error('验证组件未拦');
      const state = {{run: 'r1', active: true, records: []}};
      let saved = null;
      const save = async (value) => {{ saved = JSON.parse(JSON.stringify(value)); }};
      if (await stopForPlatformGuard(state, save)) throw new Error('正常页被停止');
      location.href = 'https://www.zhipin.com/web/passport/zp/verify.html';
      if (!await stopForPlatformGuard(state, save)) throw new Error('验证页未停止');
      if (state.active !== false || state.requires_action !== true) throw new Error('停止状态未落盘');
      if (!saved || !saved.error.includes('人工处理')) throw new Error('人工接管告警缺失');
      console.log('PLATFORM_GUARD_CASES=5 RED=0');
    """
    result = subprocess.run([node, "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert "RED=0" in result.stdout


def test_plan_company_title_duplicate_does_not_consume_limit(root):
    """验证 plan company title duplicate does not consume limit 的预期行为。

    Args:
        root: 仓库根目录或测试指定的根路径。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node 不可用")
    content = (root / "extension" / "content.js").read_text(encoding="utf-8")
    body = content.split("// BEGIN planCompanyTitleDuplicate", 1)[1].split(
        "// END planCompanyTitleDuplicate", 1
    )[0]
    script = f"""
      const normText = (value) => (value || "").replace(/\\s+/g, "").toLowerCase();
      const sameCompanyTitle = (a, b) =>
        normText(a.company) === normText(b.company) && normText(a.title) === normText(b.title);
      {body}
      const state = {{results: [{{job: {{company: '粤辉人力', title: 'Java工程师'}}}}]}};
      if (!planCompanyTitleDuplicate(state, {{company: ' 粤辉人力 ', title: ' java工程师 '}})) {{
        throw new Error('同公司同职位未去重');
      }}
      if (planCompanyTitleDuplicate(state, {{company: '粤辉人力', title: 'Java高级工程师'}})) {{
        throw new Error('不同职位被误去重');
      }}
      if (planCompanyTitleDuplicate(state, {{company: '别家公司', title: 'Java工程师'}})) {{
        throw new Error('不同公司被误去重');
      }}
      console.log('PLAN_COMPANY_TITLE_CASES=3 RED=0');
    """
    result = subprocess.run([node, "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert "RED=0" in result.stdout


def test_zhaopin_plan_url_uses_zhaopin_search_template(tmp_cfg, capsys):
    """验证 zhaopin plan url uses zhaopin search template 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code = main([
        "--config", str(tmp_cfg.path), "plan-url", "--platform", "zhaopin",
        "--run", "zp-url", "--port", "9876",
    ])
    out = capsys.readouterr().out.strip().splitlines()[-1]
    assert code == 0
    assert out.startswith("https://sou.zhaopin.com/?jl=")
    assert "jobbot_run=zp-url" in out and "jobbot_bridge_port=9876" in out
    assert "jobbot_max_pages=" in out
    assert "jobbot_exclude_companies=" in out
