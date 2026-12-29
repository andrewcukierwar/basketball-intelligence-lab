"""Dry runs of the #931 installers. Nothing is copied or loaded."""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parents[1] / "scripts"
PREFIX = "com.basketball-intelligence-lab."


def install(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPTS / args[0]), *args[1:]],
        capture_output=True, text=True, check=False, env={**os.environ, **env},
    )  # fmt: skip


@pytest.mark.parametrize(
    "job", ["ops-watchdog", "pit-archive", "capture-movement", "tipoff", "injury-quarters"]
)
def test_jobs_render_without_installing(tmp_path: Path, job: str) -> None:
    render, support = tmp_path / "render", tmp_path / "support dir"
    args = (
        job,
        "--live",
        "/live",
        "--store",
        "/store",
        "--runner",
        "/run",
        "--support-dir",
        str(support),
    )
    done = install("install_ops_launchd.sh", *args, "--render-dir", str(render))
    assert done.returncode == 0, done.stderr
    assert "dry run" in done.stdout and not support.exists()
    text = (render / f"{PREFIX}{job}.plist").read_bytes()
    plist = plistlib.loads(text)
    assert plist["Label"] == PREFIX + job and b"@" not in text
    assert "/store" in plist["ProgramArguments"] or job in ("ops-watchdog", "tipoff")
    assert job != "tipoff" or "/run/config.json" in plist["ProgramArguments"]
    # Rendering again would overwrite it.
    again = install("install_ops_launchd.sh", *args, "--render-dir", str(render))
    assert again.returncode == 73


@pytest.mark.parametrize(
    "args", [("other",), ("ops-watchdog",), ("tipoff",), ("pit-archive", "--live", "/a"),
             ("ops-watchdog", "--live", "relative"), ("ops-watchdog", "--live", "/a/../b"),
             ("ops-watchdog", "--live")]
)  # fmt: skip
def test_bad_arguments_are_refused(args: tuple[str, ...]) -> None:
    assert install("install_ops_launchd.sh", *args).returncode in (64, 65)


OLD = "/x/basketball-intelligence-lab/.venv/bin/python"
# Records its calls. ``bootstrap`` fails while the plist names the new environment.
LAUNCHCTL = """#!/bin/bash
echo "$1" >> "$CALLS"
case "$1" in
  print) echo "state = $STATE" ;;
  bootout) if [ -n "$SPOIL" ]; then rm "$LAUNCH_AGENTS"/*.plist.new; fi ;;
  bootstrap) if [ -n "$REFUSE" ] && grep -q "venv/bin/python" "$3" && ! grep -q "$OLD" "$3"; then exit 5; fi ;;
esac
"""


@pytest.fixture
def machine(tmp_path: Path) -> dict[str, str]:
    """A job, a support folder with its new environment, and a pretend launchctl."""
    agents, job, tools = tmp_path / "agents", tmp_path / "support/a-job", tmp_path / "bin"
    for folder in (agents, job / "venv/bin", tools):
        folder.mkdir(parents=True)
    body = {"Label": PREFIX + "a-job", "ProgramArguments": [OLD, "x"], "StartInterval": 120}
    (agents / f"{PREFIX}a-job.plist").write_bytes(plistlib.dumps(body))
    for name, text in (
        (job / "venv/bin/python", "#!/bin/bash\n"),
        (tools / "launchctl", LAUNCHCTL),
    ):
        name.write_text(text)
        name.chmod(0o755)
    return {
        "LAUNCH_AGENTS": str(agents), "SUPPORT_ROOT": str(tmp_path / "support"), "RETRY_S": "0",
        "PATH": f"{tools}:{os.environ['PATH']}", "CALLS": str(tmp_path / "calls"), "OLD": OLD,
        "STATE": "not running", "REFUSE": "", "SPOIL": "",
    }  # fmt: skip


def isolate(machine: dict[str, str], *args: str) -> tuple[int, str, list[str]]:
    """Exit status, the job's Python afterwards, and what launchctl was asked.

    Nothing else in the plist may change.
    """
    done = install("isolate_launchd_venv.sh", "a-job", *args, **machine)
    plist = plistlib.loads((Path(machine["LAUNCH_AGENTS"]) / f"{PREFIX}a-job.plist").read_bytes())
    python = plist["ProgramArguments"].pop(0)
    assert plist == {
        "Label": PREFIX + "a-job", "ProgramArguments": ["x"], "StartInterval": 120
    }  # fmt: skip
    calls = Path(machine["CALLS"])
    asked = calls.read_text().split() if calls.exists() else []
    return done.returncode, python, asked


@pytest.mark.skipif(sys.platform != "darwin", reason="plutil is part of macOS")
class TestIsolation:
    def test_it_only_plans_by_default(self, machine: dict[str, str]) -> None:
        assert isolate(machine) == (0, OLD, [])
        assert install("isolate_launchd_venv.sh", "../x", **machine).returncode == 64
        assert install("isolate_launchd_venv.sh", "none", **machine).returncode == 66

    def test_it_changes_the_python_and_can_change_it_back(self, machine: dict[str, str]) -> None:
        code, python, asked = isolate(machine, "--install")
        assert code == 0 and python.endswith("a-job/venv/bin/python")
        assert asked == ["print", "print", "bootout", "bootstrap"]
        assert isolate(machine, "--rollback")[:2] == (0, OLD)

    def test_a_running_job_is_left_alone(self, machine: dict[str, str]) -> None:
        for state in ("running", "spawn scheduled", ""):
            code, python, asked = isolate({**machine, "STATE": state}, "--install")
            assert code != 0 and python == OLD and set(asked) == {"print"}

    def test_a_refused_plist_leaves_the_job_loaded_as_before(self, machine: dict[str, str]) -> None:
        code, python, asked = isolate({**machine, "REFUSE": "1"}, "--install")
        assert code != 0 and python == OLD
        assert asked == ["print", "print", "bootout"] + ["bootstrap"] * 11
        # It can be tried again.
        assert isolate(machine, "--install")[0] == 0

    def test_a_failed_change_of_the_plist_is_undone_too(self, machine: dict[str, str]) -> None:
        code, python, asked = isolate({**machine, "SPOIL": "1"}, "--install")
        assert code != 0 and python == OLD
        assert asked == ["print", "print", "bootout", "bootstrap"]
        left = {p.name for p in Path(machine["LAUNCH_AGENTS"]).iterdir()}
        assert left == {f"{PREFIX}a-job.plist"}


def test_the_tipoff_job_must_read_the_live_runners_config(tmp_path: Path) -> None:
    agents = tmp_path / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    body = {"ProgramArguments": ["python", "--config", "/elsewhere/config.json"]}
    (agents / f"{PREFIX}live-865.plist").write_bytes(plistlib.dumps(body))
    support = tmp_path / "support"
    args = ("tipoff", "--runner", str(tmp_path), "--support-dir", str(support), "--install")
    done = install("install_ops_launchd.sh", *args, HOME=str(tmp_path))
    assert done.returncode != 0 and not support.exists()
    assert [p.name for p in agents.iterdir()] == [f"{PREFIX}live-865.plist"]


@pytest.mark.parametrize("job", ["ops-watchdog", "pit-archive"])
def test_ops_jobs_accept_python_override(tmp_path: Path, job: str) -> None:
    render = tmp_path / "render"
    custom_py = "/opt/custom/bin/python3.14"
    done = install(
        "install_ops_launchd.sh",
        job,
        "--live",
        "/live",
        "--store",
        "/store",
        "--python",
        custom_py,
        "--support-dir",
        str(tmp_path / "support"),
        "--render-dir",
        str(render),
    )
    assert done.returncode == 0, done.stderr
    plist = plistlib.loads((render / f"{PREFIX}{job}.plist").read_bytes())
    assert plist["ProgramArguments"][0] == custom_py
    # Relative --python must be refused.
    bad = install(
        "install_ops_launchd.sh",
        job,
        "--live",
        "/live",
        "--store",
        "/store",
        "--python",
        "relative/python",
    )
    assert bad.returncode == 64


def test_install_refuses_non_executable_python_before_creating_runtime(tmp_path: Path) -> None:
    support, tools = tmp_path / "support", tmp_path / "bin"
    tools.mkdir()
    fake_launchctl = tools / "launchctl"
    fake_launchctl.write_text("#!/bin/bash\nexit 1\n", encoding="utf-8")
    fake_launchctl.chmod(0o755)
    done = install(
        "install_ops_launchd.sh",
        "ops-watchdog",
        "--live",
        "/live",
        "--python",
        str(tmp_path / "does-not-exist-python"),
        "--support-dir",
        str(support),
        "--install",
        HOME=str(tmp_path),
        PATH=f"{tools}:{os.environ['PATH']}",
    )
    assert done.returncode == 66, done.stderr
    assert not (support / "runtime").exists()


def test_the_apex_job_renders_and_installs_nothing(tmp_path: Path) -> None:
    config = tmp_path / "config.json"
    config.write_text("{}")
    script = Path(__file__).resolve().parents[1] / "scripts/install_apex_live_launchd.sh"
    home = tmp_path / "home"
    subprocess.run(
        [str(script), "--config", str(config), "--render-dir", str(tmp_path / "out")],
        check=True,
        env={"PATH": "/usr/bin:/bin", "HOME": str(home)},
    )
    plist = plistlib.loads(
        (tmp_path / "out/com.basketball-intelligence-lab.apex-live.plist").read_bytes()
    )
    assert plist["ProgramArguments"][1:] == ["-m", "bil.models.apex_upstream.live", str(config)]
    assert plist["StartInterval"] == 300 and plist["RunAtLoad"] is False
    assert not home.exists()
