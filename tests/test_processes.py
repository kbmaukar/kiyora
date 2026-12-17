from __future__ import annotations

from app import processes


def test_pid_alive_reaps_an_exited_child(monkeypatch):
    monkeypatch.setattr(processes.os, "kill", lambda pid, sig: None)
    calls = []

    def waitpid(pid, options):
        calls.append((pid, options))
        return pid, 0

    monkeypatch.setattr(processes.os, "waitpid", waitpid)
    monkeypatch.setattr(processes, "process_state", lambda pid: "Z")

    assert processes.pid_alive(4242) is False
    assert calls == [(4242, processes.os.WNOHANG)]


def test_pid_alive_treats_unreapable_zombie_as_exited(monkeypatch):
    monkeypatch.setattr(processes.os, "kill", lambda pid, sig: None)
    monkeypatch.setattr(
        processes.os,
        "waitpid",
        lambda pid, options: (_ for _ in ()).throw(ChildProcessError()),
    )
    monkeypatch.setattr(processes, "process_state", lambda pid: "Z")

    assert processes.pid_alive(4242) is False


def test_pid_alive_keeps_running_process_alive(monkeypatch):
    monkeypatch.setattr(processes.os, "kill", lambda pid, sig: None)
    monkeypatch.setattr(processes.os, "waitpid", lambda pid, options: (0, 0))
    monkeypatch.setattr(processes, "process_state", lambda pid: "S")

    assert processes.pid_alive(4242) is True


def test_linux_stat_handles_spaces_and_parentheses_in_comm():
    fields_after_comm = [
        "Z",
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
        "7",
        "8",
        "9",
        "10",
        "11",
        "12",
        "13",
        "14",
        "15",
        "16",
        "17",
        "18",
        "7123456",
    ]
    record = f"4242 (GPU worker) (child)) {' '.join(fields_after_comm)}"

    parsed = processes.parse_linux_stat(record)

    assert parsed == {
        "pid": "4242",
        "comm": "GPU worker) (child)",
        "state": "Z",
        "start_id": "7123456",
    }


def test_process_consumers_share_linux_stat_parser(monkeypatch):
    from app import cli, stack

    expected = {
        "pid": "4242",
        "comm": "GPU worker) (child)",
        "state": "Z",
        "start_id": "7123456",
    }
    monkeypatch.setattr(processes, "linux_stat", lambda pid: expected)

    assert processes.process_state(4242) == "Z"
    assert cli._process_start_id(4242) == "7123456"
    assert stack._process_start_id(4242) == "7123456"
