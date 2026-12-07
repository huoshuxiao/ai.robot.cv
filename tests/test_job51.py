"""验证 51job 解析、适配器、登录 Cookie、计划链接与扩展注册。"""

from __future__ import annotations

import json
import sqlite3

from jobbot.adapters import Job51Adapter
from jobbot.adapters.job51 import parse_job_cards, parse_job_detail
from jobbot.cli import _login_cookie_present, _make_adapter, main
from jobbot.storage import Storage
from start_jobbot import auto_send_url

CARD_HTML = """
<div class="joblist-item">
  <div class="joblist-item-job sensors_exposure"
       sensorsdata="{&quot;jobId&quot;:&quot;174339424&quot;,&quot;jobArea&quot;:&quot;大连·甘井子区&quot;}">
    <span class="jname">Java后端开发工程师</span>
    <span class="sal">25-35K</span>
    <div class="area">大连·甘井子区</div>
    <div class="tags"><div class="tag">Java</div><div class="tag">Spring Boot</div></div>
    <span class="cname">大连样例软件有限公司</span>
    <button class="btn apply">投递</button>
  </div>
</div>
<div class="joblist-item">
  <div class="joblist-item-job sensors_exposure"
       sensorsdata="{&quot;jobId&quot;:&quot;174339425&quot;,&quot;jobArea&quot;:&quot;北京·海淀区&quot;}">
    <span class="jname">Java开发工程师</span>
    <span class="sal">25-40K</span>
    <div class="area">北京·海淀区</div>
    <span class="cname">北京样例科技有限公司</span>
    <button class="btn apply">投递</button>
  </div>
</div>
"""

DETAIL_HTML = """
<div class="cn"><div class="jTitle"><h1>Java后端开发工程师</h1><strong>25-35K</strong></div>
<p class="msg"><span class="type_2">大连·甘井子区</span></p></div>
<div class="job-detail"><div class="bmsg job_msg">负责 Java 后端服务开发，使用 Spring Boot、MySQL、Redis。</div></div>
"""


def test_51job_card_and_detail_parse(cfg):
    """验证 51job card and detail parse 的预期行为。

    Args:
        cfg: 已加载的应用配置。
    """
    selectors = {"search": {
        "card": ".joblist-item", "sensors": "[sensorsdata]", "title": ".jname",
        "company": ".cname", "salary": ".sal", "area": ".area", "tags": ".tags .tag",
    }, "detail": {
        "description": ".bmsg.job_msg", "salary": ".jTitle strong", "location": ".msg .type_2",
    }}
    jobs = parse_job_cards(CARD_HTML, "51job", selectors)
    assert [job.job_id for job in jobs] == ["174339424", "174339425"]
    assert jobs[0].company == "大连样例软件有限公司"
    assert jobs[0].salary == "25-35K"
    assert jobs[0].location == "大连·甘井子区"
    assert jobs[0].tags == ["Java", "Spring Boot"]
    assert jobs[0].url == "https://jobs.51job.com/dalian/174339424.html"
    detailed = parse_job_detail(DETAIL_HTML, jobs[0], selectors)
    assert "Spring Boot" in detailed.description
    assert detailed.url == jobs[0].url


def test_51job_adapter_factory_does_not_start_browser(cfg, profile):
    """验证 51job adapter factory does not start browser 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    adapter = _make_adapter(cfg, profile, "51job", headless=True)
    assert isinstance(adapter, Job51Adapter)
    assert adapter.platform.name == "51job"
    assert adapter.selectors["search_url"].startswith("https://we.51job.com/pc/search")


def test_51job_login_cookie_uses_configured_host(tmp_path, cfg):
    """验证 51job login cookie uses configured host 的预期行为。

    Args:
        tmp_path: pytest 提供的临时目录路径。
        cfg: 已加载的应用配置。
    """
    profile_dir = tmp_path / "profile"
    db = profile_dir / "Default" / "Network" / "Cookies"
    db.parent.mkdir(parents=True)
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE cookies (host_key TEXT, name TEXT)")
        conn.execute("INSERT INTO cookies VALUES ('.51job.com', 'uid')")
    assert _login_cookie_present(profile_dir, "51job", cfg.platform("51job").selectors)
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM cookies")
        conn.execute("INSERT INTO cookies VALUES ('.zhipin.com', 'access_token')")
    assert not _login_cookie_present(profile_dir, "51job", cfg.platform("51job").selectors)


def test_simulate_51job_cli_uses_selected_platform(tmp_cfg, tmp_profile, capsys):
    """验证 simulate 51job cli uses selected platform 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    fixture = tmp_cfg.root / "examples" / "51job_simulation_jobs.json"
    storage = Storage(tmp_cfg.storage.db)
    before = storage.status_counts("51job")
    code = main([
        "--config", str(tmp_cfg.path), "simulate", "--platform", "51job",
        "--fixture", str(fixture), "--limit", "10",
    ])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "平台 51job" in out
    assert "未写入投递台账" in out
    assert storage.status_counts("51job") == before
    reports = sorted((tmp_cfg.root / "simulations").glob("sim-*.json"))
    result = json.loads(reports[-1].read_text(encoding="utf-8"))
    assert result["platform"] == "51job"
    assert result["simulated"] is True
    assert {item["job"]["job_id"] for item in result["selected"]} == {
        "174339424", "174339425"
    }
    reasons = {item["job_id"]: item["reason"] for item in result["skipped"]}
    assert "同公司同职位" in reasons["174339426"]
    assert "薪资" in reasons["174339427"]
    assert "驻外" in reasons["174339428"] or "日本" in reasons["174339428"]
    assert "公司名命中排除词" in reasons["174339429"]


def test_51job_plan_url_uses_new_search_template(tmp_cfg, capsys):
    """验证 51job plan url uses new search template 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code = main([
        "--config", str(tmp_cfg.path), "plan-url", "--platform", "51job",
        "--run", "job51-url", "--port", "9876",
    ])
    out = capsys.readouterr().out.strip().splitlines()[-1]
    assert code == 0
    assert out.startswith("https://we.51job.com/pc/search?")
    assert "jobArea=230300" in out and "metro=%E5%A4%A7%E8%BF%9E" in out
    assert "jobbot_run=job51-url" in out and "jobbot_bridge_port=9876" in out
    assert "jobbot_max_pages=" in out


def test_51job_auto_send_url_binds_job_id():
    """验证 51job auto send url binds job id 的预期行为。"""
    url = auto_send_url([{
        "passed": True,
        "job": {
            "id": "174339424", "platform": "51job",
            "url": "https://we.51job.com/pc/search?keyword=Java&jobArea=230300",
        },
    }], "51job-run")
    assert url.endswith("#jobbot_auto=auto_send&jobbot_run=51job-run&jobbot_job_id=174339424")


def test_51job_detail_delay_is_configured_random_interval(root):
    """验证 51job detail delay is configured random interval 的预期行为。

    Args:
        root: 仓库根目录或测试指定的根路径。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node 不可用")
    background = (root / "extension" / "background.js").read_text(encoding="utf-8")
    body = background.split("function job51DetailDelayMs", 1)[1].split(
        "async function readJob51Detail", 1
    )[0]
    script = f"""
      function job51DetailDelayMs{body}
      if (job51DetailDelayMs(2, 5, () => 0) !== 2000) throw new Error('下限错');
      if (job51DetailDelayMs(2, 5, () => 1) !== 5000) throw new Error('上限错');
      if (job51DetailDelayMs(0, 0, () => 0.5) !== 0) throw new Error('零 interval 错');
      console.log('JOB51_DETAIL_DELAY_CASES=3 RED=0');
    """
    result = subprocess.run([node, "-e", script], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert "RED=0" in result.stdout


def test_51job_extension_registered(root):
    """验证 51job extension registered 的预期行为。

    Args:
        root: 仓库根目录或测试指定的根路径。
    """
    manifest = json.loads((root / "extension" / "manifest.json").read_text(encoding="utf-8"))
    content = (root / "extension" / "content.js").read_text(encoding="utf-8")
    background = (root / "extension" / "background.js").read_text(encoding="utf-8")
    assert manifest["version"] == "0.5.80"
    assert "https://we.51job.com/*" in manifest["host_permissions"]
    assert "https://jobs.51job.com/*" in manifest["host_permissions"]
    assert "https://we.51job.com/pc/search*" in manifest["content_scripts"][0]["matches"]
    assert 'const PLATFORM = IS_51JOB ? "51job"' in content
    assert 'job51JobFromCard(card)' in content
    card_block = content.split("function extractCardJob(card)", 1)[1].split("function pickCard", 1)[0]
    assert "if (IS_51JOB) return job51JobFromCard(card);" in card_block
    assert 'job51_read_detail' in content and 'job51_read_detail' in background
    assert 'chrome.tabs.create' in background and 'chrome.scripting.executeScript' in background
    assert "Date.now() + 15000" in background
    assert 'jobbot_job_id=' in content
    assert 'extension:auto_apply' in content
    assert 'async function job51Apply(current)' in content
    assert 'q(".apply-btn-new")' in content
    assert 'location.hostname === "jobs.51job.com"' in content
    assert "job51ApplySuccess" in content
    assert "current.resumeLocalName" in content
    assert "current.resumeNonLocalName" in content
    assert "resumeLocalName: state.resumeLocalName" in content
    assert "resumeNonLocalName: state.resumeNonLocalName" in content
    assert "孙文昆-大连" not in content
    assert "孙文昆-北上广深" not in content
    assert ".attachment_resume_dialog" in content
    assert 'auto: "apply"' in content
    assert "attempt < 3" in content
