"""MuMu 自动启动的离线测试。"""

import json
import subprocess
from unittest.mock import Mock

import pytest

from ournotes_auto import cli
from ournotes_auto.config import DeviceConfig
from ournotes_auto.context import SetupError
from ournotes_auto.device import mumu_start


@pytest.fixture
def device(tmp_path):
    folder = tmp_path / "MuMu Player/nx_main"
    (folder / "sdk").mkdir(parents=True)
    for file in ("adb.exe", "MuMuManager.exe", "sdk/external_renderer_ipc.dll"):
        (folder / file).touch()
    return DeviceConfig(instance=1, mumu_path=str(folder.parent))


@pytest.mark.parametrize("active", [True, False])
def test_start_once_and_wait_for_boot(device, active, monkeypatch):
    status = json.dumps(dict(index="1", is_process_started=active, error_code=0)).encode()
    outputs = [status] + ([] if active else [b""]) + [
        subprocess.TimeoutExpired("adb", 1), b"", b"0", b"", b"1", b"", b"", b"1", b"package:ok"]
    run = Mock(side_effect=outputs)
    monkeypatch.setattr(mumu_start, "_run", run)
    monkeypatch.setattr(mumu_start.time, "sleep", lambda _: None)
    assert mumu_start.ensure_started(device, lambda: False)
    calls = [c.args[1:] for c in run.call_args_list]
    assert calls[0] == ("info", "-v", "1")
    assert calls.count(("control", "-v", "1", "launch")) == int(not active)
    assert calls[-1] == ("-s", "127.0.0.1:16416", "shell", "pm", "path", "android")


def test_bad_device_and_cancellation(device, monkeypatch):
    run = Mock(return_value=b'{"index":"0","error_code":0,"is_process_started":false}')
    monkeypatch.setattr(mumu_start, "_run", run)
    with pytest.raises(SetupError, match="无法确认"):
        mumu_start.ensure_started(device, lambda: False)
    run.return_value = b'{"index":"1","error_code":0,"is_process_started":false}'
    assert not mumu_start.ensure_started(device, lambda: True)
    device.adb_serial = "127.0.0.1:16384"
    with pytest.raises(SetupError, match="一致"):
        mumu_start.ensure_started(device, lambda: False)
    assert run.call_count == 2


def test_timeout(device, monkeypatch):
    monkeypatch.setattr(mumu_start, "running", lambda _: True)
    with pytest.raises(SetupError, match="超时"):
        mumu_start.ensure_started(device, lambda: False, timeout=0)


def test_cli_start_is_opt_in(monkeypatch, tmp_path):
    from ournotes_auto import commands

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_setup_logging", lambda *a, **kw: None)
    monkeypatch.setattr(commands, "cmd_start", Mock(return_value=0))
    monkeypatch.setattr(commands, "cmd_quit", Mock(return_value=0))
    start = Mock(return_value=False)
    monkeypatch.setattr(mumu_start, "ensure_started", start)
    assert cli.main(["start"]) == 0
    assert cli.main(["--start-mumu", "quit"]) == 0
    start.assert_not_called()
    assert cli.main(["--start-mumu", "start"]) == 130
    assert start.call_count == commands.cmd_start.call_count == 1
