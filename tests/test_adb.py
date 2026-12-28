import subprocess
import threading
from unittest.mock import Mock

import pytest

from ournotes_auto.config import INTL_PACKAGE, INTL_PLAY_PACKAGE, JP_PACKAGE, Config, DeviceConfig
from ournotes_auto.context import SetupError
from ournotes_auto.device import adb


def fake_adb(monkeypatch, installed=(), running=(), error=None, focus=None, pm_timeout=False, activities=""):
    """假的 adb：``pm list packages <过滤>`` 列出 ``installed`` 里含过滤串的（``pm_timeout`` 时超时），``pidof`` 只对 ``running`` 里的有输出；
    ``dumpsys window`` 里获得焦点的窗口属于 ``focus``（None 时没有这一行）；
    ``error`` 不为空时连接就抛出它。返回执行过的 shell 命令。"""
    calls = []

    def runner(cfg, timeout_s):
        if error is not None:
            raise error

        def run(*args, check=True):
            cmd = args[3:]  # 去掉 -s <serial> shell
            calls.append(cmd)
            if cmd[:3] == ("pm", "list", "packages") and pm_timeout:
                raise subprocess.TimeoutExpired(args, 15)
            if cmd[:3] == ("pm", "list", "packages"):
                out = "".join(f"package:{p}\n" for p in installed if cmd[3] in p)
            elif cmd[0] == "pidof":
                out = "4321\n" if cmd[1] in running else ""
            elif cmd == ("dumpsys", "window"):
                out = f"  mCurrentFocus=Window{{f1250d0 u0 {focus}/{focus}.MainActivity}}\n" if focus else ""
            elif cmd == ("dumpsys", "activity", "activities"):
                out = activities
            elif cmd == ("input", "keyevent", "4"):
                out = ""
            elif cmd[:2] == ("am", "force-stop"):
                out = ""
            elif cmd[0] == "monkey":
                if cmd[2] not in installed:
                    raise subprocess.CalledProcessError(adb.MONKEY_NO_APP, args)
                out = ""
            else:
                raise AssertionError(cmd)
            return subprocess.CompletedProcess(args, 0, stdout=out.encode(), stderr=b"")

        return "127.0.0.1:16416", run

    monkeypatch.setattr(adb, "_runner", runner)
    return calls


@pytest.mark.parametrize("installed,running,focus,expected", [
    ([JP_PACKAGE], [], None, JP_PACKAGE),
    ([INTL_PLAY_PACKAGE], [], None, INTL_PLAY_PACKAGE),
    ([JP_PACKAGE, INTL_PACKAGE], [JP_PACKAGE, INTL_PACKAGE], JP_PACKAGE, JP_PACKAGE),
    ([JP_PACKAGE, INTL_PLAY_PACKAGE], [JP_PACKAGE, INTL_PLAY_PACKAGE], INTL_PLAY_PACKAGE, INTL_PLAY_PACKAGE),
    ([JP_PACKAGE, INTL_PACKAGE], [INTL_PACKAGE], "launcher", INTL_PACKAGE),
    ([JP_PACKAGE, INTL_PACKAGE], [JP_PACKAGE], None, JP_PACKAGE),
    ([INTL_PACKAGE, INTL_PLAY_PACKAGE], [], None, INTL_PACKAGE),
])
def test_auto_server(monkeypatch, tmp_path, installed, running, focus, expected):
    monkeypatch.chdir(tmp_path)
    fake_adb(monkeypatch, installed, running, focus=focus)
    cfg = DeviceConfig(server="auto")
    adb.select_server(cfg)
    assert cfg.package == expected and cfg.server == ("jp" if expected == JP_PACKAGE else "intl")
    fake_adb(monkeypatch, error=AssertionError("截图时不能重新选服"))
    adb.resolve_package(cfg)


@pytest.fixture
def launch_clock(monkeypatch):
    now = [0.0]
    stop = threading.Event()
    monkeypatch.setattr(adb.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(stop, "wait", lambda seconds: now.__setitem__(0, now[0] + seconds))
    return now, stop


def test_server_memory_and_ambiguity(monkeypatch, tmp_path, launch_clock):
    monkeypatch.chdir(tmp_path)
    both = [JP_PACKAGE, INTL_PACKAGE]
    fake_adb(monkeypatch, both, focus="launcher")
    with pytest.raises(SetupError, match="切换服务器"):
        adb.select_server(DeviceConfig(server="auto"))
    cfg = DeviceConfig(server="jp")
    adb.select_server(cfg)
    _, stop = launch_clock
    with pytest.raises(SetupError, match="前台"):
        adb.confirm_server(cfg, stop)
    assert not (tmp_path / "data").exists()
    fake_adb(monkeypatch, both, focus=JP_PACKAGE)
    adb.confirm_server(cfg, threading.Event())
    fake_adb(monkeypatch, both)
    cfg = DeviceConfig(server="auto")
    adb.select_server(cfg)
    assert cfg.package == JP_PACKAGE
    assert adb._last_server("a") != adb._last_server("b")
    fake_adb(monkeypatch, both, focus=INTL_PACKAGE)
    cfg = DeviceConfig(server="auto")
    adb.select_server(cfg)
    assert cfg.package == INTL_PACKAGE
    fake_adb(monkeypatch, [INTL_PLAY_PACKAGE], focus=JP_PACKAGE)
    cfg = DeviceConfig(server="intl", package=JP_PACKAGE)
    adb.select_server(cfg)
    assert cfg.package == INTL_PLAY_PACKAGE


def test_slow_intl_cold_start(monkeypatch, tmp_path, launch_clock):
    """#172：官网版启动后白屏超过五秒。只启动一次，焦点确认后才记住该服。"""
    from ournotes_auto.commands import _launch_game

    monkeypatch.chdir(tmp_path)
    now, stop = launch_clock
    cfg = Config(device=DeviceConfig(server="intl"))
    calls = fake_adb(monkeypatch, installed=[INTL_PACKAGE])

    def focus(run, serial):
        assert not (tmp_path / "data").exists()
        if now[0] == 4:
            raise subprocess.TimeoutExpired(["adb"], 2)
        return None if now[0] < 14 else INTL_PACKAGE + "/.Main"

    monkeypatch.setattr(adb, "_focus", focus)
    assert _launch_game(cfg, stop) == 0.0
    assert now[0] == 14
    assert sum(c[0] == "monkey" for c in calls) == 1
    assert adb.release.read_json(adb._last_server("127.0.0.1:16416")) == INTL_PACKAGE


@pytest.mark.parametrize("field", ["mResumedActivity: ", "topResumedActivity=", "ResumedActivity: "])
def test_confirm_server_without_window_focus(monkeypatch, tmp_path, launch_clock, field):
    monkeypatch.chdir(tmp_path)
    now, stop = launch_clock
    activities = f"  {field}ActivityRecord{{abcd u0 {INTL_PACKAGE}/com.bangdream.sirius.MainActivity t45}}"
    both = [INTL_PACKAGE, JP_PACKAGE]
    calls = fake_adb(monkeypatch, installed=both, running=both, activities=activities)
    cfg = DeviceConfig(server="auto")
    adb.select_server(cfg)
    assert cfg.package == INTL_PACKAGE and cfg.server == "intl"
    assert not adb.start_app(cfg)
    adb.confirm_server(cfg, stop)
    assert now[0] == 0 and not any(c[0] == "monkey" for c in calls)
    assert adb.release.read_json(adb._last_server("127.0.0.1:16416")) == INTL_PACKAGE


def test_background_process_does_not_prevent_launch(monkeypatch):
    calls = fake_adb(monkeypatch, installed=[INTL_PACKAGE], running=[INTL_PACKAGE])
    assert adb.start_app(DeviceConfig(server="intl"))
    assert [cmd[2] for cmd in calls if cmd[0] == "monkey"] == [INTL_PACKAGE]


def test_confirm_retries_slow_connection(monkeypatch, tmp_path, launch_clock):
    monkeypatch.chdir(tmp_path)
    now, stop = launch_clock
    fake_adb(monkeypatch, focus=INTL_PACKAGE)
    runner = Mock(side_effect=[subprocess.TimeoutExpired("adb connect", 2), adb._runner(DeviceConfig(), 2)])
    monkeypatch.setattr(adb, "_runner", runner)
    adb.confirm_server(DeviceConfig(server="intl"), stop)
    assert runner.call_count == 2 and now[0] == 1


@pytest.mark.parametrize("focus,activities", [
    (JP_PACKAGE, f"mResumedActivity: ActivityRecord{{abc u0 {INTL_PACKAGE}/.Main t1}}"),
    (None, f"Hist #0: ActivityRecord{{abc u0 {INTL_PACKAGE}/.Main t1}}"),
    (None, f"mResumedActivity: ActivityRecord{{abc u0 {INTL_PACKAGE}/.Main t1}}\n"
           f"topResumedActivity=ActivityRecord{{def u0 {JP_PACKAGE}/.Main t2}}"),
    (None, ""),
])
def test_confirm_rejects_unproven_foreground(monkeypatch, tmp_path, launch_clock, focus, activities):
    monkeypatch.chdir(tmp_path)
    now, stop = launch_clock
    calls = fake_adb(monkeypatch, running=[INTL_PACKAGE], focus=focus, activities=activities)
    with pytest.raises(SetupError, match="前台"):
        adb.confirm_server(DeviceConfig(server="intl"), stop)
    assert now[0] == adb.SERVER_WAIT_S and not (tmp_path / "data").exists()
    if focus:
        assert ("dumpsys", "activity", "activities") not in calls


def test_stop_during_server_confirmation(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    calls = fake_adb(monkeypatch, focus="launcher")
    stop = Mock()
    stop.is_set.return_value = False
    stop.wait.return_value = True
    adb.confirm_server(DeviceConfig(server="intl"), stop)
    stop.wait.assert_called_once()
    assert calls == [("dumpsys", "window")] and not (tmp_path / "data").exists()


def test_auto_server_never_guesses(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for options in (dict(pm_timeout=True), dict(installed=["other.sirius"]), dict(
        installed=[JP_PACKAGE, INTL_PACKAGE], running=[JP_PACKAGE, INTL_PACKAGE]
    )):
        calls = fake_adb(monkeypatch, **options)
        with pytest.raises(SetupError):
            adb.select_server(DeviceConfig(server="auto"))
        assert not any(c[0] in ("monkey", "am") for c in calls)


def test_pinned_intl_keeps_foreground_package(monkeypatch):
    both = [INTL_PACKAGE, INTL_PLAY_PACKAGE]
    fake_adb(monkeypatch, both, both, focus=INTL_PLAY_PACKAGE)
    cfg = DeviceConfig(server="intl")
    adb.select_server(cfg)
    assert cfg.package == INTL_PLAY_PACKAGE


def resolved(monkeypatch, package, **kw) -> str:
    cfg = DeviceConfig(package=package)
    fake_adb(monkeypatch, **kw)
    adb.resolve_package(cfg)
    return cfg.package


def test_resolve_package_installed_one(monkeypatch):
    """国际服只装了其中一个版本：用装了的那个（#55 装的是 Google Play 版）。日服也装着不影响。"""
    assert resolved(monkeypatch, INTL_PACKAGE, installed=(INTL_PLAY_PACKAGE, JP_PACKAGE)) == INTL_PLAY_PACKAGE
    assert resolved(monkeypatch, INTL_PLAY_PACKAGE, installed=(INTL_PACKAGE,)) == INTL_PACKAGE
    assert resolved(monkeypatch, INTL_PACKAGE, installed=(INTL_PACKAGE, JP_PACKAGE)) == INTL_PACKAGE
    assert resolved(monkeypatch, INTL_PACKAGE) == INTL_PACKAGE  # 都没装：不改，启动时照常报错


def test_resolve_package_both_installed(monkeypatch):
    """两个版本都装了：用正在运行的那个，都在运行或都没运行时照配置。"""
    both = (INTL_PACKAGE, INTL_PLAY_PACKAGE)
    assert resolved(monkeypatch, INTL_PACKAGE, installed=both, running=(INTL_PLAY_PACKAGE,)) == INTL_PLAY_PACKAGE
    assert resolved(monkeypatch, INTL_PLAY_PACKAGE, installed=both, running=(INTL_PACKAGE,)) == INTL_PACKAGE
    assert resolved(monkeypatch, INTL_PACKAGE, installed=both, running=both) == INTL_PACKAGE
    assert resolved(monkeypatch, INTL_PACKAGE, installed=both) == INTL_PACKAGE


def test_resolve_package_other_servers(monkeypatch):
    """日服或自己填的其他包名：不查也不改。"""
    calls = fake_adb(monkeypatch, installed=(INTL_PACKAGE, INTL_PLAY_PACKAGE))
    for package in (JP_PACKAGE, "com.example.game"):
        cfg = DeviceConfig(package=package)
        adb.resolve_package(cfg)
        assert cfg.package == package
    assert calls == []


def test_resolve_package_adb_error(monkeypatch):
    """adb 出错时不改，留给之后启动 / 连接时报错。"""
    for error in (FileNotFoundError("adb.exe"), subprocess.TimeoutExpired("adb", 15)):
        assert resolved(monkeypatch, INTL_PACKAGE, error=error) == INTL_PACKAGE


def test_start_app_not_installed(monkeypatch):
    """游戏没装时说清楚，而不是抛 monkey 的退出码（#62）；国际服两个包名都没装时报配置的那个（#151 的退路只在
    另一个能启动时改用它）。"""
    from ournotes_auto.context import SetupError

    fake_adb(monkeypatch, installed=(INTL_PLAY_PACKAGE,))
    assert adb.start_app(DeviceConfig(package=INTL_PLAY_PACKAGE))
    with pytest.raises(SetupError, match=f"没装 {JP_PACKAGE}"):
        adb.start_app(DeviceConfig(package=JP_PACKAGE))
    fake_adb(monkeypatch, installed=())
    with pytest.raises(SetupError, match=f"没装 {INTL_PACKAGE}"):
        adb.start_app(DeviceConfig(package=INTL_PACKAGE))


def test_start_app_tries_the_other_intl_package(monkeypatch):
    """#151：adb 慢、``pm list packages`` 超时问不出装的是哪个版本时，启动撞在没装的那个上也会改用另一个
    国际服包名，并更新配置。没经过 resolve_package、配置的就是没装的那个时同样兜底。"""
    cfg = DeviceConfig(package=INTL_PACKAGE)
    calls = fake_adb(monkeypatch, installed=(INTL_PLAY_PACKAGE,), pm_timeout=True)
    adb.resolve_package(cfg)  # 超时：不改
    assert cfg.package == INTL_PACKAGE
    assert adb.start_app(cfg)
    assert cfg.package == INTL_PLAY_PACKAGE
    assert [c[0] for c in calls] == ["pm", "pidof", "monkey", "monkey"]
    cfg = DeviceConfig(package=INTL_PLAY_PACKAGE)
    fake_adb(monkeypatch, installed=(INTL_PACKAGE,))
    assert adb.start_app(cfg) and cfg.package == INTL_PACKAGE


def test_restart_app_tries_the_other_intl_package(monkeypatch):
    """重启同样兜底（#151）"""
    cfg = DeviceConfig(package=INTL_PACKAGE)
    calls = fake_adb(monkeypatch, installed=(INTL_PLAY_PACKAGE,))
    adb.restart_app(cfg)
    assert cfg.package == INTL_PLAY_PACKAGE
    assert [c[0] for c in calls] == ["am", "monkey", "monkey"]


def test_start_app_brings_background_game_to_front(monkeypatch):
    """游戏在运行但模拟器停在桌面：用 monkey 切回前台（不 force-stop）；已在前台或读不到焦点窗口时什么都不做。"""
    cfg = DeviceConfig(package=INTL_PACKAGE)
    calls = fake_adb(monkeypatch, installed=(INTL_PACKAGE,), running=(INTL_PACKAGE,), focus="app.lawnchair")
    assert adb.start_app(cfg)
    assert [c[0] for c in calls] == ["pidof", "dumpsys", "monkey"]
    for focus in (INTL_PACKAGE, None):
        calls = fake_adb(monkeypatch, installed=(INTL_PACKAGE,), running=(INTL_PACKAGE,), focus=focus)
        assert not adb.start_app(cfg)
        assert "monkey" not in [c[0] for c in calls]


DAEMON_FAILED = b"* daemon not running; starting now at tcp:5037\n* failed to start daemon\n"
NO_PORTS = (
    "--- adb starting (pid 68020) ---\n"
    "11-01 14:04:03.691 68020 27984 F adb     : fdevent_poll.cpp:64 failed to create fdevent interrupt socketpair: "
    "no buffer space\n"
)


def fake_connect(monkeypatch, tmp_path, fails, log="", hog=""):
    """假的 adb connect：前 ``fails`` 次失败（退出码 1，输出 adb 起不来）。adb 日志的内容是 ``log``，
    连接最多的进程是 ``hog``。返回执行过的命令。"""
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        if len(calls) <= fails:
            raise subprocess.CalledProcessError(1, cmd, b"", DAEMON_FAILED)
        return subprocess.CompletedProcess(cmd, 0, b"connected to 127.0.0.1:16416\n", b"")

    (tmp_path / "adb.log").write_text(log, encoding="utf-8")
    monkeypatch.setattr(adb, "ADB_LOG", tmp_path / "adb.log")
    monkeypatch.setattr(adb.subprocess, "run", run)
    monkeypatch.setattr(adb.time, "sleep", lambda s: None)
    monkeypatch.setattr(adb, "_port_hog", lambda: hog)
    return calls


def test_connect_retries(monkeypatch, tmp_path):
    """adb 后台服务起不来时 connect 退出码为 1：隔一会儿重试。"""
    calls = fake_connect(monkeypatch, tmp_path, fails=adb.CONNECT_TRIES - 1)
    adb.connect("adb.exe", "127.0.0.1:16416", 15)
    assert calls == [["adb.exe", "connect", "127.0.0.1:16416"]] * adb.CONNECT_TRIES


def test_connect_error_shows_output(monkeypatch, tmp_path):
    """都失败时报错里有 adb 的输出（原来只有「returned non-zero exit status 1」）；仍是 SubprocessError，原来接住它的地方照旧。"""
    fake_connect(monkeypatch, tmp_path, fails=99, log="--- adb starting (pid 1) ---\n")
    with pytest.raises(adb.AdbError) as e:
        adb.connect("adb.exe", "127.0.0.1:16416", 15)
    assert str(e.value) == "adb connect 127.0.0.1:16416 失败：* daemon not running; starting now at tcp:5037 / * failed to start daemon"
    assert isinstance(e.value, subprocess.SubprocessError)


def test_connect_error_ports_exhausted(monkeypatch, tmp_path):
    """adb 日志里最近一次启动时报 no buffer space：说明是本机的网络端口用光了，带上连接最多的进程。"""
    fake_connect(monkeypatch, tmp_path, fails=99, log="old\n" + NO_PORTS, hog="Leaky.exe（PID 1234，14094 个连接）")
    with pytest.raises(adb.AdbError, match=r"网络端口用光了.*「no buffer space」.*连接最多的是 Leaky\.exe（PID 1234，14094 个连接）"):
        adb.connect("adb.exe", "127.0.0.1:16416", 15)
    fake_connect(monkeypatch, tmp_path, fails=99, log=NO_PORTS)  # 查不到是哪个进程
    with pytest.raises(adb.AdbError, match="网络端口用光了.*重启电脑后恢复"):
        adb.connect("adb.exe", "127.0.0.1:16416", 15)
    # 后台服务早就起来了，之后端口用光：建服务连接失败的那行不带原因
    log = "--- adb starting (pid 5) ---\ncannot create service socket pair\n"
    fake_connect(monkeypatch, tmp_path, fails=99, log=log, hog="Leaky.exe（PID 1234，14094 个连接）")
    with pytest.raises(adb.AdbError, match="网络端口用光了.*「cannot create service socket pair」"):
        adb.connect("adb.exe", "127.0.0.1:16416", 15)


@pytest.mark.parametrize(
    "log",
    [
        "",
        NO_PORTS + "--- adb starting (pid 2) ---\nok\n",
        # socketpair 失败但不是端口用光（安全软件拦了本机回环连接）
        "--- adb starting (pid 3) ---\nF adb     : failed to create fdevent interrupt socketpair: permission denied\n",
    ],
)
def test_ports_hint_only_latest_start(monkeypatch, tmp_path, log):
    """以前哪次启动时端口用光过、没有日志、或者是别的原因：不提端口。"""
    fake_connect(monkeypatch, tmp_path, fails=0, log=log, hog="Leaky.exe（PID 1234，3 个连接）")
    if not log:
        (tmp_path / "adb.log").unlink()
    assert adb.ports_hint() == ""


def test_port_hog(monkeypatch):
    """netstat 里 TCP 连接最多的 PID，再用 tasklist 查它的名字；TIME_WAIT 记在 PID 0 名下，不算。"""
    netstat = (
        "\r\nActive Connections\r\n\r\n  Proto  Local Address          Foreign Address        State           PID\r\n"
        "  TCP    0.0.0.0:135            0.0.0.0:0              LISTENING       99\r\n"
        + "  TCP    127.0.0.1:50001        127.0.0.1:443          CLOSE_WAIT      1234\r\n" * 3
        + "  TCP    127.0.0.1:50002        127.0.0.1:443          TIME_WAIT       0\r\n" * 5
        + "  TCP    0.0.0.0:445            0.0.0.0:0              LISTENING       4\r\n" * 4
    )
    tasklist = '"Leaky.exe","1234","Console","1","10,000 K"\r\n'

    def run(cmd, **kw):
        out = netstat if cmd[0] == "netstat" else tasklist if cmd[2] == "PID eq 1234" else "INFO: none\r\n"
        return subprocess.CompletedProcess(cmd, 0, out.encode("ascii"), b"")

    monkeypatch.setattr(adb.subprocess, "run", run)
    assert adb._port_hog() == "Leaky.exe（PID 1234，3 个连接）"
    tasklist = "INFO: No tasks are running which match the specified criteria.\r\n"  # 进程刚好退出了
    assert adb._port_hog() == "未知进程（PID 1234，3 个连接）"

    def broken(cmd, **kw):
        raise FileNotFoundError(cmd[0])

    monkeypatch.setattr(adb.subprocess, "run", broken)
    assert adb._port_hog() == ""


def test_front_window_and_back(monkeypatch):
    """看广告用：读获得焦点的窗口（``包名/界面``，读不到为 None），按返回键。广告的界面也算游戏在前台（同一个包名）。"""
    cfg = DeviceConfig(package=INTL_PLAY_PACKAGE)
    calls = fake_adb(monkeypatch, focus=INTL_PLAY_PACKAGE)
    assert adb.front_window(cfg) == f"{INTL_PLAY_PACKAGE}/{INTL_PLAY_PACKAGE}.MainActivity"
    assert adb.app_in_front(cfg)
    adb.press_back(cfg)
    assert calls[-1] == ("input", "keyevent", "4")
    fake_adb(monkeypatch, focus="com.android.vending")
    assert adb.front_window(cfg).startswith("com.android.vending/") and not adb.app_in_front(cfg)
    fake_adb(monkeypatch)
    assert adb.front_window(cfg) is None and not adb.app_in_front(cfg)


def fake_stop(monkeypatch, running, dies=True):
    """假的 adb：``pidof`` 对 ``running`` 里的有输出，``am force-stop`` 之后（``dies`` 时）不再有。返回执行过的 shell 命令。"""
    calls, alive = [], set(running)

    def runner(cfg, timeout_s):
        def run(*args, check=True):
            cmd = args[3:]
            calls.append(cmd)
            if cmd[:2] == ("am", "force-stop") and dies:
                alive.discard(cmd[2])
            out = "4321\n" if cmd[0] == "pidof" and cmd[1] in alive else ""
            return subprocess.CompletedProcess(args, 0, stdout=out.encode(), stderr=b"")

        return "127.0.0.1:16416", run

    monkeypatch.setattr(adb, "_runner", runner)
    return calls


def test_stop_app(monkeypatch):
    """#144 退出游戏：在运行就 force-stop 这个包（只动游戏，不关模拟器），没在运行时什么都不做。"""
    cfg = DeviceConfig(package=INTL_PLAY_PACKAGE)
    calls = fake_stop(monkeypatch, running=(INTL_PLAY_PACKAGE,))
    assert adb.stop_app(cfg) is True
    assert calls == [("pidof", INTL_PLAY_PACKAGE), ("am", "force-stop", INTL_PLAY_PACKAGE), ("pidof", INTL_PLAY_PACKAGE)]
    calls = fake_stop(monkeypatch, running=(JP_PACKAGE,))  # 在运行的是别的包：不动它
    assert adb.stop_app(cfg) is False and calls == [("pidof", INTL_PLAY_PACKAGE)]


def test_stop_app_still_running(monkeypatch):
    """结束之后游戏还在：说清楚，不当作已经退出。"""
    fake_stop(monkeypatch, running=(INTL_PACKAGE,), dies=False)
    with pytest.raises(adb.AdbError, match="还在运行"):
        adb.stop_app(DeviceConfig(package=INTL_PACKAGE))
