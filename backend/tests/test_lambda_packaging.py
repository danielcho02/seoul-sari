import hashlib
import json
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def prepare_test_repo(tmp_path: Path) -> Path:
    source = Path(__file__).resolve().parents[2] / "infra" / "prepare_lambda_source.py"

    script = tmp_path / "infra" / source.name
    script.parent.mkdir(parents=True)
    shutil.copy2(source, script)

    backend = tmp_path / "backend"
    api = backend / "sari" / "api"
    api.mkdir(parents=True)

    (api / "main.py").write_text("", encoding="utf-8")
    (backend / "requirements.txt").write_text("", encoding="utf-8")

    return script


def test_common_package_without_commute_data(tmp_path, monkeypatch):
    script = prepare_test_repo(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(script), "--common-only"])

    runpy.run_path(str(script), run_name="__main__")

    target = tmp_path / "infra" / ".lambda-src"

    assert (target / "common" / "sari" / "api" / "main.py").is_file()
    assert not (target / "api").exists()


def test_reject_mismatched_commute_hash(tmp_path, monkeypatch):
    script = prepare_test_repo(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(script)])

    derived = tmp_path / "backend" / "data" / "derived"
    derived.mkdir(parents=True)

    (derived / "commute_graph_v1.json").write_text('{"version": 1}', encoding="utf-8")

    (derived / "dong_station_walk_v1.json").write_text(
        '{"graph_sha256": "invalid"}', encoding="utf-8"
    )

    with pytest.raises(RuntimeError, match="Commute graph hash mismatch"):
        runpy.run_path(str(script), run_name="__main__")


def test_full_package_with_valid_commute_data(tmp_path, monkeypatch):
    script = prepare_test_repo(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(script)])

    derived = tmp_path / "backend" / "data" / "derived"
    derived.mkdir(parents=True)

    graph = derived / "commute_graph_v1.json"
    graph.write_text('{"version": 1}', encoding="utf-8")

    digest = hashlib.sha256(graph.read_bytes()).hexdigest()

    walk = derived / "dong_station_walk_v1.json"
    walk.write_text(
        json.dumps({"graph_sha256": digest}),
        encoding="utf-8",
    )

    runpy.run_path(str(script), run_name="__main__")

    target = tmp_path / "infra" / ".lambda-src"

    for source in (graph, walk):
        packaged = target / "api" / "data" / "derived" / source.name
        assert packaged.read_bytes() == source.read_bytes()

    assert not (target / "common" / "data").exists()


def test_rebuild_replaces_stale_source(tmp_path, monkeypatch):
    script = prepare_test_repo(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(script), "--common-only"])

    source = tmp_path / "backend" / "sari" / "api" / "main.py"

    runpy.run_path(str(script), run_name="__main__")

    source.write_text("VERSION = 2\n", encoding="utf-8")

    runpy.run_path(str(script), run_name="__main__")

    packaged = tmp_path / "infra" / ".lambda-src" / "common" / "sari" / "api" / "main.py"

    assert packaged.read_bytes() == source.read_bytes()


BUILD_SCRIPT = Path(__file__).resolve().parents[2] / "infra" / "build_lambda.py"


@pytest.mark.parametrize(
    "function",
    [None, "ExplanationFunction", "MigrateFunction", "LoadFunction", "CollectFunction"],
)
def test_build_prepares_source_before_sam(monkeypatch, function):
    calls = []
    argv = [str(BUILD_SCRIPT)]

    if function:
        argv.extend(["--common-function", function])

    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(shutil, "which", lambda name: "fake-sam")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda command, **kwargs: calls.append(command),
    )

    runpy.run_path(str(BUILD_SCRIPT), run_name="__main__")

    assert len(calls) == 2
    assert Path(calls[0][1]).name == "prepare_lambda_source.py"
    assert calls[1][:2] == ["fake-sam", "build"]
    assert "--no-cached" in calls[1]

    assert ("--common-only" in calls[0]) == (
        function in {"ExplanationFunction", "MigrateFunction", "CollectFunction"}
    )
    if function:
        assert function in calls[1]
        assert "--build-dir" in calls[1]


def test_build_stops_when_preparation_fails(monkeypatch):
    calls = []

    def fail(command, **kwargs):
        calls.append(command)
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(sys, "argv", [str(BUILD_SCRIPT)])
    monkeypatch.setattr(shutil, "which", lambda name: "fake-sam")
    monkeypatch.setattr(subprocess, "run", fail)

    with pytest.raises(subprocess.CalledProcessError):
        runpy.run_path(str(BUILD_SCRIPT), run_name="__main__")

    assert len(calls) == 1
    assert Path(calls[0][1]).name == "prepare_lambda_source.py"


def test_build_finds_sam_from_path_on_linux(monkeypatch):
    calls = []
    lookups = []

    def find_sam(name):
        lookups.append(name)
        return "/usr/local/bin/sam" if name == "sam" else None

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "argv", [str(BUILD_SCRIPT)])
    monkeypatch.setattr(shutil, "which", find_sam)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda command, **kwargs: calls.append(command),
    )

    runpy.run_path(str(BUILD_SCRIPT), run_name="__main__")

    assert lookups == ["sam"]
    assert calls[1][0] == "/usr/local/bin/sam"


def test_build_finds_windows_sam_fallback(monkeypatch):
    calls = []
    lookups = []
    windows_sam = "C:/Program Files/Amazon/AWSSAMCLI/bin/sam.cmd"

    def find_sam(name):
        lookups.append(name)
        return windows_sam if name == windows_sam else None

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "argv", [str(BUILD_SCRIPT)])
    monkeypatch.setattr(shutil, "which", find_sam)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda command, **kwargs: calls.append(command),
    )

    runpy.run_path(str(BUILD_SCRIPT), run_name="__main__")

    assert lookups == ["sam", windows_sam]
    assert calls[1][0] == windows_sam
