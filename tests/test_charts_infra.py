"""The Grafana container stays local, needs no login, sends nothing and never sees the ledger."""
import re
import subprocess

import yaml

from src.config import ROOT

REQUIRED_ENV = {
    "GF_PLUGINS_PREINSTALL_SYNC=frser-sqlite-datasource@4.1.3",
    "GF_AUTH_ANONYMOUS_ENABLED=true",
    "GF_AUTH_ANONYMOUS_ORG_ROLE=Viewer",
    "GF_AUTH_DISABLE_LOGIN_FORM=true",
    "GF_AUTH_BASIC_ENABLED=false",
    "GF_ANALYTICS_REPORTING_ENABLED=false",
    "GF_ANALYTICS_CHECK_FOR_UPDATES=false",
    "GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES=false",
    "GF_NEWS_NEWS_FEED_ENABLED=false",
    "GF_SECURITY_DISABLE_GRAVATAR=true",
    "GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH=/etc/grafana/dashboards/at-a-glance.json",
}


def _grafana() -> dict:
    compose = yaml.safe_load((ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8"))
    return compose["services"]["grafana"]


def _recipe(target: str) -> str:
    text = (ROOT / "Makefile").read_text(encoding="utf-8")
    return re.search(rf"^{target}:[^\n]*\n((?:\t[^\n]*\n)+)", text, re.M).group(1)


def test_grafana_is_local_pinned_and_default():
    g = _grafana()
    assert g["ports"] == ["127.0.0.1:3000:3000"] and "profiles" not in g and g["mem_limit"]
    assert re.fullmatch(r"grafana/grafana:13\.\d+\.\d+", g["image"])


def test_grafana_mounts_only_charts_and_provisioning():
    (export, *others) = _grafana()["volumes"]
    # Docker must never create the export folder itself: it would belong to root
    assert export == {"type": "bind", "source": "../outputs/charts", "target": "/var/lib/rag_tax",
                      "read_only": True, "bind": {"create_host_path": False}}
    mounted = {"./grafana/provisioning", "./grafana/dashboards${CHARTS_SUFFIX-}", "grafana_data"}
    assert {v.split(":")[0] for v in others} == mounted
    assert all(v.endswith(":ro") for v in others if not v.startswith("grafana_data"))


def test_grafana_needs_no_login_and_sends_nothing():
    assert REQUIRED_ENV <= set(_grafana()["environment"])


def test_up_creates_the_charts_dir_and_starts_grafana():
    up = _recipe("up")
    assert "mkdir -p outputs/charts" in up and "grafana" in up
    assert "mkdir -p outputs/charts" in _recipe("up-local")


def test_up_creates_the_folder_for_your_pdfs():
    for target in ("up", "up-local"):
        assert re.search(r"mkdir -p .*data/raw_pdfs", _recipe(target)), target


def test_quick_start_exports_the_charts_before_grafana_is_read():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    quick = readme.split("## Quick Start")[1].split("## Docker only")[0]
    assert quick.index("make demo") < quick.index("make charts DEMO=1") < quick.index("make ingest")
    assert re.search(r"^make charts  ", quick, re.M)  # and again for your own filings


def test_datasource_reads_the_export_only():
    spec = yaml.safe_load(
        (ROOT / "docker/grafana/provisioning/datasources/rag_tax.yaml").read_text(encoding="utf-8"))
    (ds,) = spec["datasources"]
    assert (ds["uid"], ds["type"], ds["jsonData"]["path"]) == (
        "rag_tax", "frser-sqlite-datasource", "/var/lib/rag_tax/metrics.db")


def test_only_the_readme_screenshots_may_be_committed_as_images():
    def ignored(path: str) -> bool:
        return subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT).returncode == 0

    assert not ignored("docs/screenshots/overview.png")
    for path in ("overview.png", "docs/overview.png", "docs/screenshots/scan.jpg", "outputs/x.png"):
        assert ignored(path), path


def test_clean_leaves_the_export_folder_behind():
    clean = _recipe("clean")
    assert clean.index("rm -rf") < clean.index("mkdir -p outputs/charts")


def test_a_dashboard_removed_from_the_code_leaves_grafana_too():
    path = ROOT / "docker" / "grafana" / "provisioning" / "dashboards"
    providers = [p for f in path.glob("*.y*ml") for p in yaml.safe_load(f.read_text(encoding="utf-8"))["providers"]]
    assert providers and all(p["disableDeletion"] is False for p in providers)
