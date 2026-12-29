import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from ournotes_auto import commands, runner, sources
from ournotes_auto.cli import build_parser
from ournotes_auto.config import INTL_PACKAGES, JP_PACKAGE, Config
from ournotes_auto.release import EXIT_RERUN, EXIT_UPDATE
from ournotes_auto.runner import NavigationError, RunStats


class Nav:
    def __init__(self, calls, fail=False):
        self.calls = calls
        self.fail = fail

    def ensure_in_game(self, timeout_s=180.0):
        self.calls.append("in_game")
        if self.fail:
            raise NavigationError("180s 内未能进入游戏")


def fake_run(monkeypatch, launched, fail=False, stats=None, cfg=None, **attrs):
    """把 ``run`` 命令用到的设备、导航、循环都换成假的，返回调用顺序。``stats`` 是循环的结果，
    ``attrs`` 设到命令参数上；传给 Runner 的参数记在 ``runner.Runner.args``。"""
    calls = []
    monkeypatch.setattr(commands, "_launch_game", lambda cfg, stop: calls.append("launch") or (0.0 if launched else None))

    @contextmanager
    def open_context(cfg, stop, watch_combo=False, record=True):
        calls.append("open")
        yield SimpleNamespace(nav=Nav(calls, fail), session=None, client=None, catalog=None, store=None)

    class Runner:
        def __init__(self, *args):
            Runner.args = args
            self.stats = RunStats()

        def run(self):
            calls.append("run")
            return stats or RunStats(plays=1)

    monkeypatch.setattr(commands, "open_context", open_context)
    monkeypatch.setattr(sources, "make_source", lambda cfg, catalog, store=None: object())
    monkeypatch.setattr(runner, "Runner", Runner)
    args = build_parser().parse_args(["run"])
    args.stop = threading.Event()
    for key, value in attrs.items():
        setattr(args, key, value)
    return calls, commands.cmd_run(cfg or Config(), args)


def test_partial_run_error(monkeypatch):
    from ournotes_auto import notify

    stats = RunStats(plays=1, failures=5, reason="连续失败")
    code = fake_run(monkeypatch, launched=False, stats=stats)[1]
    assert code == 1
    events = []
    monkeypatch.setattr(notify, "push", lambda cfg, event, *args, **kwargs: events.append(event))
    notify.task_end(Config().notify, "run", "挂机", code, stats.summary(), "", 30)
    assert events == ["error"]


def test_run_skips_arena_maintenance_during_launch(monkeypatch, caplog):
    def maintenance(self):
        raise runner.ArenaMaintenance("激奏舞台维护中")

    monkeypatch.setattr(Nav, "ensure_in_game", maintenance)
    with caplog.at_level("INFO"):
        calls, code = fake_run(monkeypatch, launched=True, arena=True)
    assert code == 0 and calls == ["launch", "open"]
    assert "跳过本次激奏舞台" in caplog.text


def test_run_launches_game_first(monkeypatch):
    """游戏没在运行时 run 先启动它，等进了游戏再开始循环（#46）。"""
    calls, code = fake_run(monkeypatch, launched=True, verbose=1)
    assert runner.Runner.args[1].launch_started_at == 0.0 and runner.Runner.args[1].debug_shots
    assert calls == ["launch", "open", "in_game", "run"] and code == 0


def test_stop_during_launch_does_not_open_device(monkeypatch):
    from ournotes_auto.device import adb

    args = build_parser().parse_args(["start"])
    args.stop = threading.Event()
    monkeypatch.setattr(adb, "resolve_package", lambda cfg: None)
    monkeypatch.setattr(adb, "start_app", lambda cfg: True)
    monkeypatch.setattr(args.stop, "wait", lambda seconds: args.stop.set())
    monkeypatch.setattr(commands, "_device", lambda cfg: pytest.fail("已停止，不应再连接设备"))
    assert commands.cmd_start(Config(), args) == 130


def test_launch_grace_starts_before_waiting_for_device(monkeypatch):
    from ournotes_auto.device import adb

    now = [10.0]
    monkeypatch.setattr(adb, "resolve_package", lambda cfg: None)
    monkeypatch.setattr(adb, "start_app", lambda cfg: True)
    monkeypatch.setattr(commands.time, "monotonic", lambda: now[0])
    stop = threading.Event()
    monkeypatch.setattr(stop, "wait", lambda s: now.__setitem__(0, now[0] + s))
    assert commands._launch_game(Config(), stop) == 10.0 and now[0] == 13.0
    monkeypatch.setattr(adb, "start_app", lambda cfg: False)
    assert commands._launch_game(Config(), stop) is None


@pytest.mark.parametrize("debug", [False, True])
def test_game_navigator_debug_and_launch(monkeypatch, tmp_path, debug):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(commands, "_ocr", lambda cfg: object())
    args = build_parser().parse_args((["-v"] if debug else []) + ["start"])
    args.stop = threading.Event()
    src = SimpleNamespace(ipc=SimpleNamespace(refresh_display_id=lambda: None))
    nav = commands._game_navigator(Config(), args, src, object(), 10.0)
    assert nav.launch_started_at == 10.0 and nav.debug_shots is debug


def test_run_game_already_running(monkeypatch):
    calls, code = fake_run(monkeypatch, launched=False)
    assert calls == ["launch", "open", "run"] and code == 0


def test_run_launch_cannot_enter_game(monkeypatch, caplog):
    calls, code = fake_run(monkeypatch, launched=True, fail=True)
    assert calls == ["launch", "open", "in_game"] and code == 1
    assert "未能进入游戏" in caplog.text


def test_run_restart_for_update(monkeypatch):
    """挂机为换上新版本退出时返回 EXIT_UPDATE，Agent 看到后换完再用同样的参数重启它。"""
    calls, code = fake_run(monkeypatch, launched=False, stats=RunStats(restart=True))
    assert calls == ["launch", "open", "run"] and code == EXIT_UPDATE == 75


def test_run_rerun_tasks(monkeypatch):
    """挂机在游戏日期变更后退出时返回 EXIT_RERUN，Agent 看到后重跑前面的任务再用同样的参数重启它。"""
    calls, code = fake_run(monkeypatch, launched=False, stats=RunStats(plays=3, rerun=True))
    assert calls == ["launch", "open", "run"] and code == EXIT_RERUN == 76


@pytest.mark.parametrize("unmatched, code", [(True, 0), (False, 1)])
def test_run_arena_no_match_ends_normally(monkeypatch, unmatched, code):
    """#113：激奏舞台很久都没匹配到对局（这个时段没人）就结束，算正常结束，接着跑后面的任务（之前失败过一局也一样）。"""
    stats = RunStats(failures=1, no_match=12, unmatched=unmatched)
    assert fake_run(monkeypatch, launched=False, stats=stats)[1] == code


def test_run_passes_update_event(monkeypatch):
    """args.update 作为第 9 个参数、args.gate（「停止时打完当前这首」）作为第 11 个参数传给 Runner；
    没有它们时（不是从命令行入口来的）传 None。"""
    from ournotes_auto.songgate import SongGate

    update = threading.Event()
    gate = SongGate(threading.Event())
    fake_run(monkeypatch, launched=False, update=update, gate=gate)
    assert len(runner.Runner.args) == 11 and runner.Runner.args[8] is update and runner.Runner.args[10] is gate
    # 导航也知道「收到了停止请求、正等这首打完」：这时游戏不在了就不重启、不干等
    nav = runner.Runner.args[1]
    assert nav.stop_pending() is False
    gate.request()
    assert nav.stop_pending() is True
    assert not hasattr(build_parser().parse_args(["run"]), "update")
    fake_run(monkeypatch, launched=False)
    assert len(runner.Runner.args) == 11 and runner.Runner.args[8] is None and runner.Runner.args[10] is None


def test_run_passes_tracker(monkeypatch):
    """统计页的运行记录：任务名用界面上的任务名（命令行里是「命令行」），挂机看 --wait-lb；
    loop.continues（重跑的任务、重新启动的挂机）记上接着前面的运行。"""
    from ournotes_auto.stats import Tracker

    fake_run(monkeypatch, launched=False, label="挂机", wait_lb=True, lb_auto=True)
    tracker = runner.Runner.args[9]
    assert isinstance(tracker, Tracker) and (tracker.session.task, tracker.session.idle) == ("挂机", True)
    assert tracker.session.continues is False
    fake_run(monkeypatch, launched=False)
    assert (runner.Runner.args[9].session.task, runner.Runner.args[9].session.idle) == ("命令行", False)
    cfg = Config()
    cfg.loop.continues = True
    fake_run(monkeypatch, launched=False, cfg=cfg)
    assert runner.Runner.args[9].session.continues is True


def test_gekiso_args(monkeypatch):
    args = build_parser().parse_args(["run", "--gekiso"])
    fake_run(monkeypatch, launched=False, gekiso=args.gekiso, use_skip=True)
    cfg = runner.Runner.args[0]
    assert cfg.loop.gekiso and cfg.loop.multiplayer and not cfg.loop.arena and not cfg.loop.use_skip
    assert cfg.play.touch.great_ratio >= 0.01 and cfg.play.touch.jitter_ms >= 16
    for other in ("trial", "challenge", "arena"):
        with pytest.raises(commands.SetupError, match="不能同时打开"):
            fake_run(monkeypatch, launched=False, gekiso=True, **{other: True})


@pytest.mark.parametrize("option", ["wait_lb", "until_lb_empty", "lb_refill"])
def test_gekiso_no_pre_match_lb_options(monkeypatch, option):
    with pytest.raises(commands.SetupError, match="匹配后"):
        fake_run(monkeypatch, launched=False, gekiso=True, **{option: True})


def test_run_arena_selected(monkeypatch):
    args = build_parser().parse_args(["run", "--arena", "--arena-band", "selected", "--arena-bands", "mygo,mewtype"])
    fake_run(monkeypatch, launched=False, arena=True, arena_band=args.arena_band, arena_bands=args.arena_bands)
    assert runner.Runner.args[0].loop.arena_bands == "mygo,mewtype"
    for bands in ("", " , ", "mygo,unknown"):
        with pytest.raises(commands.SetupError, match="乐队"):
            fake_run(monkeypatch, launched=False, arena=True, arena_band="selected", arena_bands=bands)


def test_run_arena_args(monkeypatch):
    """--arena：激奏舞台打 -d 的难度（#134）、不跳过、至少 1% GREAT、时机偏移至少 ±16ms；--arena-band、--arena-games 选乐队和每个乐队的局数。"""
    args = build_parser().parse_args(["run", "--arena", "--arena-band", "rotate", "--arena-games", "2"])
    assert (args.arena, args.arena_band, args.arena_games) == (True, "rotate", 2)
    with pytest.raises(SystemExit):
        build_parser().parse_args(["run", "--arena-band", "poppin"])
    fake_run(monkeypatch, launched=False, arena=True, arena_band="rotate", arena_games=2, difficulty="hard", use_skip=True)
    cfg = runner.Runner.args[0]
    assert cfg.loop.arena and (cfg.loop.arena_band, cfg.loop.arena_games_per_band) == ("rotate", 2)
    assert (cfg.game.difficulty, cfg.loop.song_mode, cfg.loop.use_skip) == ("hard", "current", False)
    assert cfg.play.touch.great_ratio == 0.01 and cfg.play.touch.jitter_ms == 16.0
    with pytest.raises(commands.SetupError, match="不能同时打开"):
        fake_run(monkeypatch, launched=False, arena=True, challenge=True)


def test_switch_persists_only_after_entering_game(monkeypatch, tmp_path):
    from contextlib import nullcontext

    from ournotes_auto.records import RecordStore

    monkeypatch.chdir(tmp_path)
    cfg = Config()
    cfg.device.package = next(iter(INTL_PACKAGES))
    cfg.device.instance = 2
    store = RecordStore("data", instance=2)
    store.set_account(cfg.device.package, "old")
    store.set_ap_done(cfg.device.package, "hard", {"time": 1})
    nav = Nav([], fail=True)
    nav.switch_account = lambda *args: None
    args = build_parser().parse_args(["switch-account", "new"])
    args.stop = threading.Event()
    monkeypatch.setattr(commands, "_launch_game", lambda cfg, stop: None)
    monkeypatch.setattr(commands, "_device", lambda cfg: nullcontext((None, None)))
    monkeypatch.setattr(commands, "_game_navigator", lambda *args: nav)
    assert commands.cmd_switch_account(cfg, args) == 1
    assert store.account(cfg.device.package) == "old" and store.ap_done(cfg.device.package, "hard")
    nav.fail = False
    assert commands.cmd_switch_account(cfg, args) == 0
    assert store.account(cfg.device.package) == "new" and not RecordStore("data").account(cfg.device.package)


def test_switch_account_intl_packages(monkeypatch, caplog):
    """切换账号只限国际服，Google Play 版的包名也算（#54）；日服不启动游戏直接报错。"""
    launched = []
    monkeypatch.setattr(commands, "_launch_game", lambda cfg, stop: launched.append(cfg.device.package))

    class Opened(Exception):
        pass

    def open_device(cfg):
        raise Opened

    monkeypatch.setattr(commands, "_device", open_device)
    args = build_parser().parse_args(["switch-account", "user_12"])
    args.stop = threading.Event()
    cfg = Config()
    for package in INTL_PACKAGES:
        cfg.device.package = package
        with pytest.raises(Opened):
            commands.cmd_switch_account(cfg, args)
    cfg.device.package = JP_PACKAGE
    assert commands.cmd_switch_account(cfg, args) == 2
    assert launched == list(INTL_PACKAGES) and "只有国际服能切换账号" in caplog.text


def test_run_challenge_auto_arg(monkeypatch):
    """--challenge-auto：挑战演出每局按持有的挑战pt 自动选消耗；不加时照 game.challenge_cost。"""
    assert build_parser().parse_args(["run", "--challenge", "--challenge-auto"]).challenge_auto is True
    fake_run(monkeypatch, launched=False, challenge=True, challenge_auto=True, song_mode="rotate")
    cfg = runner.Runner.args[0]
    assert cfg.loop.challenge and cfg.game.challenge_auto is True
    fake_run(monkeypatch, launched=False, challenge=True, song_mode="rotate")
    assert runner.Runner.args[0].game.challenge_auto is False


def test_run_trial_arg(monkeypatch):
    args = build_parser().parse_args(["run", "--trial", "--mode", "rotate", "--lb-cost", "0"])
    assert args.trial and not args.challenge
    fake_run(monkeypatch, launched=False, trial=True, song_mode="rotate", lb_cost=0)
    cfg = runner.Runner.args[0]
    assert cfg.loop.trial and not cfg.loop.challenge and cfg.game.lb_cost == 0
    fake_run(monkeypatch, launched=False, trial=True, wait_lb=True, lb_cost=0, lb_refill=5)
    cfg = runner.Runner.args[0]
    assert cfg.loop.wait_lb and cfg.game.lb_cost == 0 and not cfg.game.lb_refill
    fake_run(monkeypatch, launched=False, trial=True, lb_refill=5)
    cfg = runner.Runner.args[0]
    assert cfg.game.lb_cost == 3 and cfg.game.lb_refill and cfg.game.lb_refill_limit == 5
    with pytest.raises(commands.SetupError, match="不能同时打开"):
        fake_run(monkeypatch, launched=False, trial=True, challenge=True)


def quit_game(monkeypatch, stop_app):
    """运行 ``quit`` 命令；``stop_app`` 代替 adb.stop_app。返回 (退出码, 用到的包名)。"""
    from ournotes_auto.config import INTL_PACKAGE, INTL_PLAY_PACKAGE
    from ournotes_auto.device import adb

    monkeypatch.setattr(adb, "resolve_package", lambda device: setattr(device, "package", INTL_PLAY_PACKAGE))
    seen = []

    def stop(device):
        seen.append(device.package)
        return stop_app()

    monkeypatch.setattr(adb, "stop_app", stop)
    cfg = Config()
    cfg.device.package = INTL_PACKAGE
    args = build_parser().parse_args(["quit"])
    args.stop = threading.Event()
    return args.func(cfg, args), seen


def test_quit_command(monkeypatch, caplog):
    """#144 退出游戏：结束模拟器里装的那个版本的游戏；没在运行也算成功；adb 出错时报错、退出码 1（不是意外错误）。"""
    import subprocess

    from ournotes_auto.config import INTL_PLAY_PACKAGE

    with caplog.at_level("INFO", logger="ournotes_auto"):
        assert quit_game(monkeypatch, lambda: True) == (0, [INTL_PLAY_PACKAGE])
        assert quit_game(monkeypatch, lambda: False) == (0, [INTL_PLAY_PACKAGE])
    assert f"已退出游戏（{INTL_PLAY_PACKAGE}）" in caplog.text and f"游戏没有在运行（{INTL_PLAY_PACKAGE}）" in caplog.text

    def hung():
        raise subprocess.TimeoutExpired(["adb", "shell", "am", "force-stop"], 30)

    assert quit_game(monkeypatch, hung)[0] == 1
    assert "退出游戏失败" in caplog.text
