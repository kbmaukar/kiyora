from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app import config, kira_cli, sandbox

_GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.test",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.test",
}


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=os.environ | _GIT_IDENTITY,
        capture_output=True,
        text=True,
        check=True,
    )


def _repo(path: Path) -> None:
    path.mkdir(parents=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "test@example.test")
    _git(path, "config", "user.name", "Test")
    (path / "README.md").write_text("hello\n")
    (path / ".gitignore").write_text("data/\n")
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", "init")


def _workspace(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    _repo(repo)
    monkeypatch.setattr(config, "BASE_DIR", repo)
    monkeypatch.setattr(config, "CHAT_WORKSPACE_DIR", tmp_path / "workspaces")
    clone = sandbox.ensure_workspace("ses_land")
    return repo, clone


def test_land_fetches_the_branch_into_the_real_repo(tmp_path, monkeypatch):
    repo, clone = _workspace(tmp_path, monkeypatch)
    original_branch = _git(repo, "branch", "--show-current").stdout.strip()
    (clone / "feature.txt").write_text("new work\n")
    _git(clone, "add", "feature.txt")
    _git(clone, "commit", "-q", "-m", "add feature")

    assert kira_cli.land("ses_land") == 0
    branch = _git(repo, "rev-parse", "--verify", "refs/heads/kira/ses_land")
    assert branch.returncode == 0
    content = _git(repo, "show", "kira/ses_land:feature.txt").stdout
    assert content == "new work\n"
    # Landing fetches, it does not move HEAD.
    assert _git(repo, "branch", "--show-current").stdout.strip() == original_branch


def test_land_refuses_uncommitted_workspace_work(tmp_path, monkeypatch):
    _repo, clone = _workspace(tmp_path, monkeypatch)
    (clone / "feature.txt").write_text("not committed\n")
    with pytest.raises(kira_cli.LandError, match="uncommitted"):
        kira_cli.land("ses_land")


def test_land_refuses_a_dirty_real_repo(tmp_path, monkeypatch):
    repo, clone = _workspace(tmp_path, monkeypatch)
    (clone / "feature.txt").write_text("new work\n")
    _git(clone, "add", "feature.txt")
    _git(clone, "commit", "-q", "-m", "add feature")
    (repo / "README.md").write_text("dirty\n")
    with pytest.raises(kira_cli.LandError, match="uncommitted"):
        kira_cli.land("ses_land")


def test_resolve_clone_accepts_the_path(tmp_path, monkeypatch):
    _repo, clone = _workspace(tmp_path, monkeypatch)
    assert kira_cli.resolve_clone(str(clone)) == clone.resolve()
    assert kira_cli.resolve_clone("ses_land") == clone.resolve()


def test_resolve_clone_rejects_an_unknown_ref(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CHAT_WORKSPACE_DIR", tmp_path / "empty")
    with pytest.raises(kira_cli.LandError, match="no workspace"):
        kira_cli.resolve_clone("ses_missing")


_BASHES = list(dict.fromkeys(["/bin/bash", shutil.which("bash") or "/bin/bash"]))


@pytest.mark.parametrize("bash", _BASHES)
@pytest.mark.parametrize("agent_overrides", [False, True])
@pytest.mark.parametrize(
    ("extra_args", "expected_agent", "expected_auto"),
    [([], "kira-guide", False), (["--admin"], "kira-admin", True)],
)
def test_launcher_ask_uses_bundled_kira_agents_and_stable_argv(
    tmp_path, bash, agent_overrides, extra_args, expected_agent, expected_auto
):
    home = tmp_path / "home"
    ai_bin = home / "ai" / "bin"
    config_dir = home / ".config" / "ai"
    ai_bin.mkdir(parents=True)
    config_dir.mkdir(parents=True)
    (config_dir / "env.sh").write_text(f'AI_HOME="{home / "ai"}"\n')
    (ai_bin / "ask.py").write_text(
        "import sys\nprint(sys.stdin.read(), end='')\n"
    )
    opencode = home / "opencode"
    captured_args = home / "opencode-args.txt"
    opencode.write_text(
        "#!/usr/bin/env bash\n"
        "printf '%s\\n' \"$@\" > \"$KIYORA_TEST_ARGS\"\n"
        "agent=''\n"
        "while [ \"$#\" -gt 0 ]; do\n"
        "  if [ \"$1\" = '--agent' ]; then agent=\"$2\"; break; fi\n"
        "  shift\n"
        "done\n"
        "[ -f \"$PWD/.opencode/agents/$agent.md\" ] || exit 42\n"
        "printf '{\"agent\":\"%s\"}\\n' \"$agent\"\n"
    )
    opencode.chmod(0o755)
    launcher = config.BASE_DIR / "deploy" / "kiyora-wsl"
    kiyora_config = home / "kiyora.toml"
    kiyora_config.write_text(
        f'[assistant]\nopencode_bin = "{opencode}"\n',
        encoding="utf-8",
    )
    env = os.environ | {
        "HOME": str(home),
        "KIYORA_APP_DIR": str(config.BASE_DIR),
        "KIYORA_OPENCODE_BIN": str(home / "missing-opencode"),
        "KIYORA_TEST_ARGS": str(captured_args),
        "KIYORA_CONFIG": str(kiyora_config),
        "KIYORA_PYTHON": sys.executable,
    }
    env.pop("KIYORA_OPENCODE_BIN", None)
    env.pop("KIYORA_OPENCODE_BIN", None)
    if agent_overrides:
        env["KIYORA_CHAT_AGENT_GUIDE"] = "custom-guide"
        env["KIYORA_CHAT_AGENT_ADMIN"] = "custom-admin"

    result = subprocess.run(
        [bash, str(launcher), "ask", *extra_args, "hello"],
        cwd=config.BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert f'{{"agent":"{expected_agent}"}}' in result.stdout
    assert captured_args.read_text().splitlines() == [
        "run",
        "--format",
        "json",
        "--agent",
        expected_agent,
        *(["--auto"] if expected_auto else []),
        "hello",
    ]


@pytest.mark.parametrize(
    ("extra_args", "expected_port", "use_app_config"),
    [
        ([], "9877", False),
        (["-p", "9878"], "9878", False),
        ([], "9876", True),
    ],
)
def test_launcher_start_honors_kiyora_host_port_and_explicit_port(
    tmp_path, extra_args, expected_port, use_app_config
):
    home = tmp_path / "home"
    app_dir = tmp_path / "app"
    ai_home = home / "ai"
    bin_dir = ai_home / "bin"
    fake_path = tmp_path / "path"
    (home / ".config" / "ai").mkdir(parents=True)
    (app_dir / "app").mkdir(parents=True)
    (app_dir / ".venv/bin").mkdir(parents=True)
    bin_dir.mkdir(parents=True)
    fake_path.mkdir()
    (app_dir / "app/__init__.py").write_text("")
    (app_dir / "app/main.py").write_text("")
    (app_dir / "app/config.py").write_text(
        'HOST = "0.0.0.0"\nPORT = 9876\nOPENCODE_BIN = "/configured/opencode"\n'
    )
    app_python = app_dir / ".venv/bin/python"
    app_python.symlink_to(sys.executable)
    (home / ".config" / "ai/env.sh").write_text(f'AI_HOME="{ai_home}"\n')
    marker = tmp_path / "uvicorn-args.txt"
    uvicorn = app_dir / ".venv/bin/uvicorn"
    uvicorn.write_text(
        "#!/usr/bin/env bash\n"
        "printf '%s\\n' \"$@\" > \"$KIYORA_TEST_UVICORN_ARGS\"\n"
        "printf '%s:%s\\n' \"$KIYORA_HOST\" \"$KIYORA_PORT\" >> "
        "\"$KIYORA_TEST_UVICORN_ARGS\"\n"
    )
    uvicorn.chmod(0o755)
    curl = fake_path / "curl"
    curl.write_text(
        "#!/usr/bin/env bash\n"
        "[ -f \"$KIYORA_TEST_UVICORN_ARGS\" ]\n"
    )
    curl.chmod(0o755)
    for name in ("pgrep", "ss"):
        command = fake_path / name
        command.write_text("#!/usr/bin/env bash\nexit 1\n")
        command.chmod(0o755)
    setsid = fake_path / "setsid"
    setsid.write_text("#!/usr/bin/env bash\nexec \"$@\"\n")
    setsid.chmod(0o755)
    launcher = config.BASE_DIR / "deploy" / "kiyora-wsl"
    env = os.environ | {
        "HOME": str(home),
        "PATH": f"{fake_path}:{os.environ['PATH']}",
        "KIYORA_APP_DIR": str(app_dir),
        "KIYORA_TEST_UVICORN_ARGS": str(marker),
        "KIYORA_HOST": "0.0.0.0",
        "KIYORA_PORT": "9877",
        "KIYORA_NO_BROWSER": "1",
    }
    if use_app_config:
        env.pop("KIYORA_HOST")
        env.pop("KIYORA_PORT")

    result = subprocess.run(
        ["/bin/bash", str(launcher), "start", *extra_args],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert marker.read_text().splitlines() == [
        "app.main:app",
        "--host",
        "0.0.0.0",
        "--port",
        expected_port,
        "0.0.0.0:" + expected_port,
    ]


def test_launcher_help_does_not_require_project_or_system_python(tmp_path):
    home = tmp_path / "home"
    ai_home = home / "ai"
    bin_dir = ai_home / "bin"
    fake_path = tmp_path / "path"
    app_dir = tmp_path / "app"
    (home / ".config" / "ai").mkdir(parents=True)
    (app_dir / "app").mkdir(parents=True)
    bin_dir.mkdir(parents=True)
    fake_path.mkdir()
    (app_dir / "app/main.py").write_text("")
    (home / ".config" / "ai/env.sh").write_text(f'AI_HOME="{ai_home}"\n')
    python3 = fake_path / "python3"
    python3.write_text("#!/usr/bin/env bash\nexit 99\n")
    python3.chmod(0o755)
    launcher = config.BASE_DIR / "deploy" / "kiyora-wsl"
    env = os.environ | {
        "HOME": str(home),
        "PATH": f"{fake_path}:/usr/bin:/bin",
        "KIYORA_APP_DIR": str(app_dir),
    }

    result = subprocess.run(
        ["/bin/bash", str(launcher), "--help"],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "Usage: kiyora-wsl <command>" in result.stdout


@pytest.mark.parametrize(
    ("comfy_url", "expected_base"),
    [
        ("", "http://127.0.0.1:8188"),
        ("   ", "http://127.0.0.1:8188"),
        (" http://127.0.0.1:9999/ ", "http://127.0.0.1:9999"),
    ],
)
def test_launcher_free_treats_blank_comfy_url_as_absent(
    tmp_path, comfy_url, expected_base
):
    # Intercept urlopen in the launcher's Python child so no renderer is contacted.
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "sitecustomize.py").write_text(
        "import os\n"
        "import urllib.error\n"
        "import urllib.request\n"
        "def _record(request, *args, **kwargs):\n"
        "    url = getattr(request, 'full_url', request)\n"
        "    with open(os.environ['KIYORA_TEST_URL_LOG'], 'a', encoding='utf-8') as handle:\n"
        "        handle.write(url + '\\n')\n"
        "    raise urllib.error.URLError('intercepted')\n"
        "urllib.request.urlopen = _record\n",
        encoding="utf-8",
    )
    url_log = tmp_path / "urls.log"
    (tmp_path / ".config" / "ai").mkdir(parents=True)
    (tmp_path / ".config" / "ai" / "env.sh").write_text(
        f'AI_HOME="{tmp_path / "ai"}"\n', encoding="utf-8"
    )
    launcher = config.BASE_DIR / "deploy" / "kiyora-wsl"
    env = os.environ | {
        "HOME": str(tmp_path),
        "PYTHONPATH": str(shim),
        "KIYORA_COMFY_URL": comfy_url,
        "KIYORA_TEST_URL_LOG": str(url_log),
    }

    result = subprocess.run(
        ["/bin/bash", str(launcher), "free"],
        cwd=config.BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 1, result.stdout + result.stderr
    assert "ComfyUI is not running" in result.stderr
    requested = url_log.read_text(encoding="utf-8").splitlines()
    assert requested == [expected_base + "/system_stats"]
