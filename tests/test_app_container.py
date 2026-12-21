"""The app runs with Docker alone: one image for the chat and the commands, driven by ./renta-radar.sh."""
import os
import subprocess

import yaml

from src.config import ROOT

SERVICES = yaml.safe_load((ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
SCRIPT = ROOT / "renta-radar.sh"


def test_the_chat_and_the_commands_share_one_image():
    app, chat = SERVICES["app"], SERVICES["chat"]
    assert app["image"] == chat["image"] and app["build"] == chat["build"]
    assert app["profiles"] == ["tools"]  # `up` never starts it; `run` does
    assert app["user"] == chat["user"] and app["mem_limit"] and "ports" not in app


def test_commands_see_their_data_and_read_everything_else():
    assert set(SERVICES["app"]["volumes"]) == {
        "../data:/app/data", "../outputs:/app/outputs", "../config:/app/config:ro",
        "../examples:/app/examples:ro", "../tests/eval_queries.json:/app/tests/eval_queries.json:ro"}


def test_the_image_keeps_no_download_cache_or_installer():
    stages = (ROOT / "docker" / "app" / "Dockerfile").read_text(encoding="utf-8").split("\nFROM ")[1:]
    assert len(stages) == 2 and "--no-cache" in stages[0]
    assert "uv" not in [w for line in stages[1].splitlines() if line.startswith("COPY") for w in line.split("/")]


def _run(tmp_path, *args: str) -> list[str]:
    """Run a copy of the script against a fake docker, and return what it asked docker to do."""
    (tmp_path / "renta-radar.sh").write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    fake = tmp_path / "bin" / "docker"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text('#!/bin/sh\necho "$CHARTS_SUFFIX|$CHAT_PROFILE|$CHAT_LANG|$CHAT_UID $*" >> calls\n')
    fake.chmod(0o755)
    env = {"PATH": f"{fake.parent}:{os.environ['PATH']}"}
    subprocess.run(["bash", "renta-radar.sh", *args], cwd=tmp_path, env=env, check=True)
    return (tmp_path / "calls").read_text().splitlines()


def test_script_creates_the_folders_as_the_user_before_docker_can(tmp_path):
    calls = _run(tmp_path, "up")
    assert (tmp_path / "data" / "raw_pdfs").is_dir() and (tmp_path / "outputs" / "charts").is_dir()
    assert f"|{os.getuid()} " in calls[0] and "up -d --build qdrant grafana chat" in calls[0]


def test_script_charts_sets_language_and_data_then_reloads_the_pages(tmp_path):
    export, up, restart = _run(tmp_path, "charts", "--demo", "--lang", "es")
    assert export.startswith("-es|demo|es|") and export.endswith("run --rm app charts --demo --lang es")
    assert up.endswith("up -d --build grafana chat") and restart.endswith("restart grafana chat")
    assert (tmp_path / "outputs" / "charts" / "profile").read_text().strip() == "demo"


def test_script_passes_other_commands_to_the_app(tmp_path):
    assert _run(tmp_path, "ask", "salary in 2022?")[-1].endswith("run --rm app ask salary in 2022?")


def test_script_is_executable():
    assert os.access(SCRIPT, os.X_OK)
