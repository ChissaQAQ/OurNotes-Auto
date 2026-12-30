"""用假对象验证全自动循环的编排逻辑。"""

import threading
import time
from datetime import datetime, timezone

import pytest

from ournotes_auto import sysmem
from ournotes_auto.charts.catalog import Catalog, Song
from ournotes_auto.charts.model import Chart
from ournotes_auto.config import Config
from ournotes_auto.player.executor import ExecStats
from ournotes_auto.player.guard import LifeDepleted, PlayInterrupted
from ournotes_auto.player.session import PlayOutcome, SyncFailed
from ournotes_auto.player.sync import NoFirstNote, SyncResult
from ournotes_auto.records import RecordStore
from ournotes_auto.result_reader import ResultCounts
from ournotes_auto.runner import (
    ARENA_NO_MATCH_S,
    IDLE_DAILY_JOBS,
    ArenaNoMatch,
    ArenaOutcome,
    NavigationError,
    Runner,
    SongLabel,
    next_daily_time,
)
from ournotes_auto.sources import make_source


def result_counts():
    return ResultCounts(
        counts={"perfect": 1000, "great": 27, "good": 0, "bad": 0, "miss": 0},
        fast={"perfect": 300, "great": 20, "good": 0, "bad": 0, "miss": 0},
        slow={"perfect": 700, "great": 7, "good": 0, "bad": 0, "miss": 0},
        score=123,
        combo=1027,
    )


class FakeNav:
    def __init__(self, title="诗超绊", diff="expert"):
        self.title, self.diff = title, diff
        self.calls = []
        self.skips = 0  # 剩余的跳过次数

    def ensure_band_confirm(self, difficulty=None):
        self.calls.append(f"ensure:{difficulty}")

    def skip_live(self, lb_short="zero"):
        self.calls.append(f"skip:{lb_short}")
        self.skips -= 1
        return self.skips >= 0

    def selected_song(self):
        return SongLabel(self.title, self.diff)

    def choose_next_song(self, mode):
        self.calls.append(f"next:{mode}")

    def selected_locked(self):
        return False

    def clear_status_filter(self):
        self.calls.append("clear_status")

    def start_live(self, lb_short="zero"):
        self.calls.append(f"start:{lb_short}")

    def retry_live(self):
        self.calls.append("retry")

    def lb_status(self, check=False):
        self.calls.append("lb_check" if check else "lb")
        return None, None

    def read_result(self, expected_total=None):
        self.calls.append("result")
        return result_counts()

    def leave_result(self):
        self.calls.append("leave")

    def run_daily(self, jobs):
        self.calls.append(f"daily:{','.join(jobs)}")
        return []

    def pending_task_rewards(self):
        return []

    def relogin(self):
        self.calls.append("relogin")

    def restart_game(self):
        self.calls.append("restart")
        return True


class FakeClient:
    def chart(self, mid, diff, title=""):
        return Chart(mid, diff, title)


class FakeSession:
    def __init__(
        self,
        fail=False,
        max_late=0.2,
        interrupt=False,
        stalls=(),
        fails=0,
        life_zeros=0,
        fps=(),
        interrupts=0,
        rough=False,
        timeouts=0,
    ):
        """``fail``：同步总是失败；``fails``：前几次同步失败，之后成功；``life_zeros``：前几次演奏中生命值归零；
        ``interrupt``：演奏总是被打断；``interrupts``：前几次被打断；``fps``：依次每次同步测到的出帧率（用完了是 60）；
        ``rough``：同步失败都只是残差偏大（``SyncResult.rough``）；``timeouts``：前几次到时限连首音符都没看到。"""
        self.timeouts = timeouts
        self.fail, self.max_late, self.interrupt, self.rough = fail, max_late, interrupt, rough
        self.interrupts = interrupts
        self.fps = list(fps)
        self.last_fps = None
        self.fails = fails
        self.life_zeros = life_zeros
        self.stalls = list(stalls)
        self.learned_offset_ms = 0.0
        self.retries: list[bool] = []  # 每次 play 的 retry 参数

    def play(self, chart, stop=None, retry=False, rough_ok=False):
        self.retries.append(retry)
        self.timeouts -= 1
        if self.timeouts >= 0:
            self.last_fps = None
            raise NoFirstNote("40.0s 内未检测到首音符（已处理 1968 帧）")
        failed = self.fail or self.fails > 0
        self.fails -= 1
        self.last_fps = self.fps.pop(0) if self.fps else 60.0
        sync = SyncResult(
            1.0, 0.0, [], -40.0, 0.835, 1.0, 1.0, 190.0, not failed, fps=self.last_fps, rough=failed and self.rough
        )
        if failed and not (rough_ok and sync.rough):
            raise SyncFailed("假失败", sync)
        self.interrupts -= 1
        if self.interrupt or self.interrupts >= 0:
            raise PlayInterrupted("演奏中途离开了演奏画面")
        self.life_zeros -= 1
        if self.life_zeros >= 0:
            raise LifeDepleted("演奏中生命值降到 0（整体对不上了）")
        stats = ExecStats(sent=10, lateness_ms=[self.max_late] * 5)
        return PlayOutcome(chart, None, sync, stats, 3.0 + self.learned_offset_ms, self.stalls)


def make(tmp_path, mode="current", **kw):
    cfg = Config()
    cfg.loop.max_plays = 2
    cfg.loop.song_mode = mode
    catalog = Catalog({100008: Song(100008, ["詩超絆", "Utachou", "詩超絆", "诗超绊"])})
    nav = FakeNav()
    store = RecordStore(tmp_path)
    return Runner(cfg, nav, FakeSession(**kw), FakeClient(), catalog, store), nav, store


@pytest.mark.parametrize("failure", ["timeout", "song", "difficulty", "unknown"])
def test_song_list_never_spends_on_wrong_song(tmp_path, failure):
    from types import SimpleNamespace

    from ournotes_auto.sources import SongList

    r, nav, store = make(tmp_path)
    r.cfg.loop.use_skip = True
    r.source = SongList([(100034 if failure == "song" else 100008, "expert")])
    nav.set_song_category = lambda _: None
    nav.diff = {"difficulty": "hard", "unknown": None}.get(failure, "expert")

    def select(mid):
        if failure == "timeout":
            raise TimeoutError
        return SimpleNamespace(empty=False, locked=False)

    nav.select_song = select
    stats = r.run()
    assert not any(c.startswith(("skip:", "start:")) for c in nav.calls)
    assert not store.history() and stats.failed


def test_split_play_at_game_day_boundary(tmp_path):
    from ournotes_auto.records import game_day, next_game_day

    r, _, store = make(tmp_path)
    boundary = next_game_day(1759999999)
    r.wall_clock = lambda: boundary + 10
    r._count_play(150)
    assert store.play_seconds(r.cfg.device.package, game_day(boundary - 1)) == 140
    assert store.play_seconds(r.cfg.device.package, game_day(boundary)) == 10


def test_date_change_rechecks_song_without_advancing(tmp_path):
    from ournotes_auto.runner import GameDateChanged

    runner, nav, store = make(tmp_path)
    runner.cfg.loop.max_plays = 1
    runner.cfg.loop.max_failures = 1
    start = nav.start_live

    def change_once(lb_short):
        nav.start_live = start
        raise GameDateChanged()

    nav.start_live = change_once
    stats = runner.run()
    assert stats.plays == 1 and stats.failures == 0
    assert nav.calls == ["ensure:expert", "ensure:expert", "start:zero", "result", "leave"]
    assert len(store.history()) == 1


def test_date_change_retry_bounded(tmp_path):
    from ournotes_auto.runner import GameDateChanged

    runner, nav, store = make(tmp_path)
    runner.cfg.loop.max_failures = 1

    def stuck(lb_short):
        raise GameDateChanged()

    nav.start_live = stuck
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == 1
    assert nav.calls.count("ensure:expert") == 2


def test_failure_after_play_is_error(tmp_path):
    r, nav, _ = make(tmp_path)
    start = nav.start_live

    def fail(*args):
        if r.stats.plays:
            raise TimeoutError
        start(*args)

    nav.start_live = fail
    stats = r.run()
    assert stats.plays == 1 and stats.failed


def test_runner_plays_and_autotunes(tmp_path):
    runner, nav, store = make(tmp_path)
    stats = runner.run()
    assert stats.plays == 2 and stats.full_combo == 2 and stats.all_perfect == 0
    assert nav.calls[:5] == ["ensure:expert", "start:zero", "result", "leave", "ensure:expert"]
    assert nav.calls[-1] == "leave"  # 打满局数后不再换歌
    hist = store.history()
    assert len(hist) == 2 and hist[0].fast == 320 and hist[0].slow == 707
    # SLOW 多 → offset 提前（负方向），第二局使用第一局学到的值
    assert store.learned_offset_ms < 0
    assert hist[0].offset_ms == 3.0 and hist[1].offset_ms < 3.0
    assert hist[0].stalls is None


def test_round_timing_reports_each_stage_and_ocr_deltas(tmp_path, caplog):
    from types import SimpleNamespace

    runner, nav, _ = make(tmp_path)
    values = iter([(4, 3, 2, 1.0), (6, 7, 3, 1.25), (9, 8, 4, 1.5), (11, 12, 5, 1.75)])
    nav.ocr = SimpleNamespace(counters=lambda: next(values))
    with caplog.at_level("DEBUG", logger="ournotes_auto.runner"):
        assert runner.run().plays == 2
    lines = [r.message for r in caplog.records if r.message.startswith("本局耗时")]
    assert len(lines) == 2
    for line in lines:
        assert all(phase in line for phase in ("选曲准备", "读谱", "同步及演奏", "等待和读取结算", "记录和统计", "离开结算"))
        assert "OCR 检测 2 次/单行 4 次/复用 1 次，识别 250ms" in line


def test_timing_cannot_mask_an_interrupted_round(tmp_path, caplog):
    from types import SimpleNamespace

    def interrupted(*args):
        raise InterruptedError("停止任务")

    runner, nav, _ = make(tmp_path)
    nav.ensure_band_confirm = interrupted
    nav.ocr = SimpleNamespace(counters=lambda: 1 / 0)
    with caplog.at_level("DEBUG", logger="ournotes_auto.runner"), pytest.raises(InterruptedError, match="停止任务"):
        runner.play_once()
    assert "选曲准备" in caplog.text


@pytest.mark.parametrize("commit_avail, warnings", [(sysmem.GB // 2, 1), (8 * sysmem.GB, 0)])
def test_runner_logs_memory(tmp_path, monkeypatch, caplog, commit_avail, warnings):
    """每局记一行内存（#94）；电脑内存快用完了只提醒一次，读不到就不记，照常打。"""
    status = sysmem.MemoryStatus(16 * sysmem.GB, sysmem.GB, 24 * sysmem.GB, commit_avail)
    monkeypatch.setattr(sysmem, "memory_status", lambda: status)
    runner, _, _ = make(tmp_path)
    with caplog.at_level("DEBUG", logger="ournotes_auto.runner"):
        assert runner.run().plays == 2
    assert sum(r.getMessage().startswith("本进程 ") for r in caplog.records) == 2
    assert sum(r.getMessage().startswith("电脑内存快用完了（") for r in caplog.records) == warnings
    monkeypatch.setattr(sysmem, "memory_status", lambda: None)
    caplog.clear()
    runner, _, _ = make(tmp_path / "none")
    with caplog.at_level("DEBUG", logger="ournotes_auto.runner"):
        assert runner.run().plays == 2
    assert not any(r.getMessage().startswith(("本进程 ", "电脑内存")) for r in caplog.records)


def test_runner_uses_skips_first(tmp_path):
    """使用跳过：每局前先把跳过次数用完再演奏；跳过不算局数，挑战演出不跳过。"""
    runner, nav, _ = make(tmp_path)
    runner.cfg.loop.use_skip = True
    runner.cfg.game.lb_cost = 3
    nav.skips = 2
    stats = runner.run()
    assert stats.plays == 2 and stats.skips == 2
    assert nav.calls[:5] == ["ensure:expert", "skip:zero", "skip:zero", "skip:zero", "start:zero"]
    assert nav.calls.count("skip:zero") == 4  # 第二局前又看了一次（次数用完了）
    runner, nav, _ = make(tmp_path / "challenge")
    runner.cfg.loop.use_skip = runner.cfg.loop.challenge = True
    nav.skips = 2
    runner.run()
    assert not any(c.startswith("skip") for c in nav.calls)

def test_runner_adds_chart_offset(tmp_path):
    """这张谱面学到了自己的 offset 时，演奏用全局 + 谱面的值；关掉按谱面修正就不加。"""
    for per_chart, used in ((True, -3.5), (False, -1.0)):
        runner, _, store = make(tmp_path / str(per_chart))
        runner.cfg.loop.max_plays = 1
        runner.cfg.autotune.per_chart = per_chart
        state = {"learned_offset_ms": -1.0, "chart_offsets": {"100008_expert": {"offset_ms": -2.5, "note_speed": 5.0}}}
        store._save_state(state)
        runner.run()
        assert store.history()[-1].offset_ms == 3.0 + used


def test_runner_records_stalls(tmp_path):
    runner, _, store = make(tmp_path, stalls=[(141071.4, 141691.2)])
    runner.run()
    assert store.history()[0].stalls == [[141071, 141691]]


def test_runner_stops_after_consecutive_failures(tmp_path):
    runner, nav, store = make(tmp_path, fail=True)
    runner.cfg.loop.max_plays = 0
    runner.cfg.loop.max_failures = 3
    stats = runner.run()
    assert stats.failures == 3 and stats.plays == 0
    # 每局先重试 sync_retries 次；失败的局也要等结算并离开，才能继续下一局
    assert nav.calls.count("retry") == 3 * runner.cfg.loop.sync_retries
    assert nav.calls.count("result") == 3 and nav.calls.count("leave") == 3
    assert store.history() == []


def test_sync_failure_retries_same_live(tmp_path):
    """首音符同步失败：暂停后从头重试这一局，不干等歌曲放完（消耗的 LB 不浪费）。"""
    runner, nav, store = make(tmp_path, fails=1)
    runner.cfg.loop.max_plays = 1
    stats = runner.run()
    assert stats.plays == 1 and stats.failures == 0
    assert nav.calls == ["ensure:expert", "start:zero", "retry", "result", "leave"]
    assert len(store.history()) == 1
    assert runner.session.retries == [False, True]  # 重试后歌曲立即开始，同步要沿用上一次的基线


def test_life_zero_retries_same_live(tmp_path):
    """演奏中生命值归零（整体对不上了）：和同步失败一样暂停从头重试，重试次数用完了等结算、不记录。"""
    runner, nav, store = make(tmp_path, life_zeros=1)
    runner.cfg.loop.max_plays = 1
    stats = runner.run()
    assert stats.plays == 1 and stats.failures == 0
    assert nav.calls == ["ensure:expert", "start:zero", "retry", "result", "leave"]
    assert len(store.history()) == 1

    runner, nav, store = make(tmp_path / "all", life_zeros=10)
    runner.cfg.loop.max_plays = 0
    runner.cfg.loop.max_failures = 1
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == 1
    assert nav.calls.count("retry") == runner.cfg.loop.sync_retries and nav.calls.count("result") == 1
    assert store.history() == []


def test_no_sync_retries(tmp_path):
    runner, nav, store = make(tmp_path, fails=1)
    runner.cfg.loop.max_plays = 0
    runner.cfg.loop.max_failures = 1
    runner.cfg.loop.sync_retries = 0
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == 1
    assert "retry" not in nav.calls and nav.calls.count("result") == 1


def test_unexpected_skip_retries_same_song_without_result_wait(tmp_path):
    from ournotes_auto.runner import UnexpectedSkip

    runner, nav, _ = make(tmp_path, fails=1)
    runner.cfg.loop.max_plays = 1
    runner.cfg.loop.max_failures = 1

    def unexpected():
        nav.calls.append("retry")
        raise UnexpectedSkip("确认跳过")

    nav.retry_live = unexpected
    stats = runner.run()
    assert stats.plays == 1 and stats.failures == 0
    assert nav.calls == ["ensure:expert", "start:zero", "retry", "ensure:expert", "start:zero", "result", "leave"]


def test_persistent_skip_cannot_retry_forever(tmp_path):
    from ournotes_auto.runner import UnexpectedSkip

    runner, nav, _ = make(tmp_path)
    runner.cfg.loop.max_failures = 1

    def stuck(lb_short):
        raise UnexpectedSkip("确认跳过")

    nav.start_live = stuck
    stats = runner.run()
    assert stats.failures == 1 and nav.calls == ["ensure:expert"] * 2


def test_failed_retry_waits_out_song(tmp_path):
    """重试不成（如歌已经放完、暂停没生效）：和原来一样等结算，本局算失败。"""
    from ournotes_auto.runner import NavigationError

    runner, nav, store = make(tmp_path, fails=1)
    runner.cfg.loop.max_plays = 0
    runner.cfg.loop.max_failures = 1

    def broken():
        nav.calls.append("retry")
        raise NavigationError("没有在演奏画面上")

    nav.retry_live = broken
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == 1
    assert nav.calls == ["ensure:expert", "start:zero", "retry", "result", "leave"]
    assert store.history() == []


def test_slow_game_is_restarted(tmp_path):
    """连续几局出帧率都很低（游戏运行太久变卡了）：换歌之前重启游戏，之后照常打。重试的同步也算。"""
    from ournotes_auto.runner import FPS_WINDOW

    runner, nav, store = make(tmp_path, fps=[58, 41, 40, 42, 38, 39], fails=1)
    runner.cfg.loop.max_plays = FPS_WINDOW + 1
    stats = runner.run()
    assert stats.plays == FPS_WINDOW + 1 and stats.failures == 0
    assert nav.calls.count("restart") == 1
    # 第一局同步失败重试（两次同步），第四局打完就攒够五次，中位数 41
    leaves = [i for i, c in enumerate(nav.calls) if c == "leave"]
    assert nav.calls.index("restart") == leaves[FPS_WINDOW - 2] + 1


def test_slow_game_restart_gives_up(tmp_path):
    """重启后还是一样卡（电脑本身忙不过来）：不再重启；不检查（min_fps 为 0）时从不重启。"""
    from ournotes_auto.runner import FPS_WINDOW

    runner, nav, _ = make(tmp_path, fps=[40] * 50)
    runner.cfg.loop.max_plays = 4 * FPS_WINDOW
    runner.run()
    assert nav.calls.count("restart") == 1 and not runner.frame_rate.enabled

    runner, nav, _ = make(tmp_path / "off", fps=[40] * 50)
    runner.cfg.loop.max_plays = 2 * FPS_WINDOW
    runner.frame_rate.enabled = False
    runner.run()
    assert "restart" not in nav.calls


def test_frame_rate_watch_recovers():
    from ournotes_auto.runner import FrameRateWatch

    watch = FrameRateWatch(50, window=3)
    for fps in (59, 60, None, 30):
        watch.add(fps)
    assert watch.slow() is None  # 中位数 59
    for fps in (31, 32):
        watch.add(fps)
    assert watch.slow() == 31
    watch.restarted()
    for fps in (60, 59):
        watch.add(fps)
    assert watch.slow() is None  # 还没攒够
    watch.add(58)
    assert watch.slow() is None
    for fps in (40, 41, 42):  # 恢复过一次之后又变卡：照样重启
        watch.add(fps)
    assert watch.slow() == 41 and watch.enabled


def test_interrupted_play_retries_same_live(tmp_path):
    """演奏中被暂停（看不到演奏画面太久）：和同步失败一样从头重试这一局，不点「终止」（#80）。"""
    runner, nav, store = make(tmp_path, interrupts=1)
    runner.cfg.loop.max_plays = 1
    stats = runner.run()
    assert stats.plays == 1 and stats.failures == 0
    assert nav.calls == ["ensure:expert", "start:zero", "retry", "result", "leave"]
    assert len(store.history()) == 1


def test_interrupted_play_leaves_recovery_to_navigation(tmp_path):
    """重试次数用完了，或者既不在演奏画面也不在暂停菜单（闪退等，重试不了）：不等结算，下一局开头的导航从当前画面恢复。"""
    runner, nav, store = make(tmp_path, interrupt=True)
    runner.cfg.loop.max_plays = 0
    runner.cfg.loop.max_failures = 2
    stats = runner.run()
    assert stats.failures == 2 and stats.plays == 0
    assert "result" not in nav.calls and nav.calls.count("ensure:expert") == 2
    assert nav.calls.count("retry") == 2 * runner.cfg.loop.sync_retries
    assert store.history() == []

    from ournotes_auto.runner import NavigationError

    runner, nav, store = make(tmp_path / "crash", interrupts=1)
    runner.cfg.loop.max_plays = 1

    def crashed():
        nav.calls.append("retry")
        raise NavigationError("没有在演奏画面上（看不到右上角的暂停按钮），不重试")

    nav.retry_live = crashed
    stats = runner.run()
    assert stats.plays == 1 and stats.failures == 1
    assert nav.calls[:4] == ["ensure:expert", "start:zero", "retry", "ensure:expert"]
    assert "result" not in nav.calls[:4]


def test_unreliable_execution_skips_autotune(tmp_path):
    runner, nav, store = make(tmp_path, max_late=9.0)
    runner.cfg.loop.max_plays = 1
    runner.run()
    assert len(store.history()) == 1
    assert store.learned_offset_ms == 0.0


def test_full_combo_fixes_misread_combo(tmp_path):
    runner, nav, store = make(tmp_path)
    runner.cfg.loop.max_plays = 1
    read = nav.read_result
    nav.read_result = lambda expected_total=None: ResultCounts(**{**read().__dict__, "combo": 27})  # 1027 少读了一位
    runner.run()
    assert store.history()[0].max_combo == 1027


@pytest.mark.parametrize("combo, kept", [(159, None), (1159, 1159), (2000, None), (None, None)])
def test_impossible_combo_is_dropped(tmp_path, combo, kept):
    """断了 8 次、共 1777 个判定时最大连击至少 197：1159 少读开头的 1 成了 159，不记录。"""
    runner, nav, store = make(tmp_path)
    runner.cfg.loop.max_plays = 1
    counts = {"perfect": 1769, "great": 0, "good": 0, "bad": 8, "miss": 0}
    read = nav.read_result
    nav.read_result = lambda expected_total=None: ResultCounts(**{**read().__dict__, "counts": counts, "combo": combo})
    runner.run()
    assert store.history()[0].max_combo == kept


def test_failed_song_change_keeps_result(tmp_path):
    from ournotes_auto.runner import NavigationError

    runner, nav, store = make(tmp_path, mode="random")

    def broken(mode):
        nav.calls.append("next")
        raise NavigationError("假换歌失败")

    nav.choose_next_song = broken
    stats = runner.run()
    assert stats.plays == 2 and stats.failures == 0
    assert len(store.history()) == 2 and nav.calls.count("next") == 1


def test_song_change_keeps_failing(tmp_path):
    from ournotes_auto.runner import NavigationError

    runner, nav, store = make(tmp_path, mode="random")
    runner.cfg.loop.max_plays = 0
    runner.cfg.loop.max_failures = 3

    def broken(mode):
        raise NavigationError("假换歌失败")

    nav.choose_next_song = broken
    stats = runner.run()
    # 第一局不换歌；之后连续 3 次换歌失败就停，期间照常打当前曲目
    assert stats.plays == 3 and stats.failures == 0
    assert stats.failed and stats.reason == "连续换歌失败"


def test_random_mode_changes_song_between_plays(tmp_path):
    runner, nav, store = make(tmp_path, mode="random")
    runner.cfg.loop.max_plays = 3
    runner.run()
    assert [c for c in nav.calls if c.startswith(("ensure", "next"))] == [
        "ensure:expert",
        "next:random",
        "ensure:expert",
        "next:random",
        "ensure:expert",
    ]


def test_until_lb_empty(tmp_path):
    from ournotes_auto.runner import LbExhausted

    runner, nav, store = make(tmp_path)
    runner.cfg.loop.max_plays = 0
    runner.cfg.loop.until_lb_empty = True
    runner.cfg.game.lb_cost = 3
    starts = []

    def start_live(lb_short="zero"):
        starts.append(lb_short)
        if len(starts) == 3:
            raise LbExhausted("LB 已用完")

    nav.start_live = start_live
    stats = runner.run()
    assert stats.plays == 2 and stats.failures == 0
    assert starts == ["stop"] * 3


@pytest.mark.parametrize("flag", ["until_lb_empty", "wait_lb"])
def test_until_lb_empty_needs_lb_cost(tmp_path, flag):
    cfg = Config()
    setattr(cfg.loop, flag, True)
    with pytest.raises(ValueError):
        Runner(cfg, FakeNav(), FakeSession(), FakeClient(), Catalog({}), RecordStore(tmp_path))
    cfg.game.lb_cost = 0  # 挂机可以消耗 0（一直打），打到 LB 用完不行
    if flag == "wait_lb":
        Runner(cfg, FakeNav(), FakeSession(), FakeClient(), Catalog({}), RecordStore(tmp_path))
    else:
        with pytest.raises(ValueError):
            Runner(cfg, FakeNav(), FakeSession(), FakeClient(), Catalog({}), RecordStore(tmp_path))


class FakeStop(threading.Event):
    """记下挂机每次睡多久，不真的睡；``now`` 是睡过的总时长（给假时钟用）。"""

    def __init__(self):
        super().__init__()
        self.waits = []
        self.now = 0.0

    def wait(self, timeout=None):
        self.waits.append(timeout)
        self.now += timeout or 0
        return self.is_set()


def natural_runner(tmp_path, max_plays=2):
    runner, nav, store = make(tmp_path)
    runner.cfg.play.humanize.enabled = True
    runner.cfg.play.humanize.rest_every_plays = 1
    runner.cfg.play.humanize.rest_min_s = runner.cfg.play.humanize.rest_max_s = 4
    runner.cfg.play.humanize.rare_rest_chance = 0
    runner.cfg.play.humanize.long_rest_minutes = 0
    runner.cfg.loop.max_plays = max_plays
    runner.stop = FakeStop()
    runner.clock = runner.humanizer.clock = lambda: runner.stop.now
    return runner, nav, store


def test_natural_rest_is_between_plays_and_not_after_last(tmp_path):
    runner, nav, _ = natural_runner(tmp_path)
    assert runner.run().plays == 2
    assert runner.stop.waits == [4]
    assert nav.calls.count("start:zero") == 2
    assert runner.humanizer.plays == 2
    runner, _, _ = natural_runner(tmp_path / "one", max_plays=1)
    assert runner.run().plays == 1
    assert runner.stop.waits == []


def test_stop_during_natural_rest_does_not_start_another_song(tmp_path):
    runner, nav, _ = natural_runner(tmp_path)

    def stop_during_rest(seconds):
        runner.stop.set()
        return True

    runner.stop.wait = stop_during_rest
    stats = runner.run()
    assert stats.plays == 1 and stats.failures == 0
    assert nav.calls.count("start:zero") == 1


def test_natural_rest_is_skipped_when_song_source_is_exhausted(tmp_path):
    runner, _, _ = natural_runner(tmp_path, max_plays=0)
    runner.source.advance = lambda nav, first: first
    assert runner.run().plays == 1
    assert runner.stop.waits == []


def test_natural_rest_keeps_update_responsive(tmp_path):
    runner, nav, _ = natural_runner(tmp_path, max_plays=0)
    runner.cfg.loop.wait_lb = True
    runner.cfg.game.lb_cost = 3
    wait = runner.stop.wait

    def update_during_rest(seconds):
        runner.update.set()
        return wait(seconds)

    runner.stop.wait = update_during_rest
    stats = runner.run()
    assert stats.restart and stats.plays == 1
    assert nav.calls.count("start:stop") == 1


T_DAY = 1_793_000_000.0  # 假的电脑时间（Unix 秒）


def capped_runner(tmp_path, used_h, hours=2.0):
    """每日演奏上限 ``hours`` 小时、今天已演奏 ``used_h`` 小时；电脑时间跟着 FakeStop 睡过的时长走。"""
    from ournotes_auto.records import game_day

    runner, nav, store = make(tmp_path)
    runner.cfg.loop.daily_hours = hours
    runner.cfg.loop.max_plays = 3
    runner.stop = FakeStop()
    runner.wall_clock = lambda: T_DAY + runner.stop.now
    if used_h:
        store.add_play_seconds(runner.cfg.device.package, game_day(T_DAY), used_h * 3600)
    return runner, nav, store


def test_daily_cap_ends_non_idle_tasks(tmp_path):
    runner, nav, _ = capped_runner(tmp_path, used_h=2)
    stats = runner.run()
    assert stats.plays == 0 and stats.capped and stats.failures == 0
    assert not any(c.startswith("start") for c in nav.calls)
    assert "到了每日演奏上限" in stats.summary()


def test_daily_cap_counts_time_of_each_play(tmp_path):
    from ournotes_auto.records import game_day

    runner, _, store = capped_runner(tmp_path, used_h=0, hours=1)
    runner.cfg.loop.max_plays = 10
    t = [0.0]

    def clock():  # 每看一次时间过去 700 秒：一局至少算 700 秒
        t[0] += 700
        return t[0]

    runner.clock = clock
    stats = runner.run()
    assert stats.capped and 1 <= stats.plays < 10
    assert store.play_seconds(runner.cfg.device.package, game_day(T_DAY)) >= 3600
    assert store.play_seconds(runner.cfg.device.package, "2000-01-01") == 0  # 别的游戏日不算


def test_idle_waits_for_next_game_day_at_daily_cap(tmp_path):
    from ournotes_auto.records import next_game_day

    runner, nav, _ = capped_runner(tmp_path, used_h=3)
    runner.cfg.loop.wait_lb = True
    runner.cfg.game.lb_cost = 3
    runner.cfg.loop.max_plays = 1
    stats = runner.run()
    assert stats.plays == 1 and not stats.capped
    assert runner.wall_clock() >= next_game_day(T_DAY) + 300  # 等到下一个游戏日（换日后 5 分钟）才打
    assert max(runner.stop.waits) <= 600  # 分段等，期间照常检查更新、定时领取


def test_daily_cap_off_by_default(tmp_path):
    runner, _, _ = capped_runner(tmp_path, used_h=30, hours=0)
    assert runner.run().plays == 3


def idle(tmp_path, statuses, exhausted_at=(2,)):
    """挂机：第 ``exhausted_at`` 次 LIVE START 时 LB 用完，之后 ``lb_status`` 依次读到 ``statuses``。"""
    from ournotes_auto.runner import LbExhausted

    runner, nav, store = make(tmp_path, mode="random")
    runner.cfg.loop.max_plays = 3
    runner.cfg.loop.wait_lb = True
    runner.cfg.game.lb_cost = 3
    runner.stop = FakeStop()
    statuses = list(statuses)
    starts = []

    def start_live(lb_short="zero"):
        starts.append(lb_short)
        nav.calls.append("start")
        if len(starts) in exhausted_at:
            raise LbExhausted("LB 已用完")

    def lb_status(check=False):
        nav.calls.append("lb_check" if check else "lb")
        status = statuses.pop(0)
        if isinstance(status, Exception):
            raise status
        return status

    nav.start_live, nav.lb_status = start_live, lb_status
    return runner, nav, starts, statuses


def test_wait_lb_accepts_unlocked_cost(tmp_path):
    runner, nav, _, statuses = idle(tmp_path, [(3, 60), (3, None)])
    runner.cfg.game.lb_cost = 5
    nav.effective_lb_cost = lambda n: min(n, 3)
    assert runner.run().plays == 3 and not statuses and not runner.stop.waits


def test_wait_lb_resumes_same_song(tmp_path):
    """LB 用完后停在乐队确认页，按恢复倒计时睡到恢复够每局消耗数（弹窗核对过）再接着打这首。"""
    from ournotes_auto.runner import LB_POLL_MARGIN_S, LB_POLL_S

    seq = [(0, 120), (None, None), (3, 1700), (2, None), (3, 1500), (3, None)]
    runner, nav, starts, statuses = idle(tmp_path, seq)
    stats = runner.run()
    assert stats.plays == 3 and stats.failures == 0 and not statuses
    assert starts == ["stop"] * 4
    assert runner.stop.waits == [120 + LB_POLL_MARGIN_S, LB_POLL_S, LB_POLL_S]
    # 用完时不换歌：从 LB 用完到恢复后再开始之间只有等待
    waiting = ["ensure:expert", "lb"] * 3 + ["lb_check", "ensure:expert", "lb", "lb_check"]
    expected = ["ensure:expert", "start", "next:random", "ensure:expert", "start", *waiting]
    expected += ["ensure:expert", "start", "next:random", "ensure:expert", "start"]
    calls = [c for c in nav.calls if c not in ("result", "leave", "clear_status")]
    assert calls[: len(expected)] == expected


@pytest.mark.parametrize("top", [3, 4, 5])
def test_idle_auto_waits_for_unlocked_cost_and_checks_balance(tmp_path, top):
    seq = [(n, 60) for n in range(top)] + [(top, 60), (top - 1, None), (top, 60), (top, None)]
    runner, nav, starts, statuses = idle(tmp_path, seq)
    runner.cfg.game.lb_auto = True
    runner.cfg.game.lb_cost = None
    nav.effective_lb_cost = lambda n: min(n, top)
    assert runner.run().plays == 3 and not statuses
    assert len(runner.stop.waits) == top + 1 and nav.calls.count("lb_check") == 2
    assert starts == ["stop"] * 4


@pytest.mark.parametrize("cost,need", [(3, 3), (None, 4)])
def test_trial_idle_retries_selected_song_after_recovery(tmp_path, cost, need):
    """试炼轮换时因 LB 耗尽没开打，恢复到固定档或自动档的门槛后仍打同一首。"""
    from ournotes_auto.sources import make_source

    runner, nav, starts, statuses = idle(tmp_path, [(need - 1, 60), (need, 120), (need, None)])
    runner.cfg.loop.trial = True
    runner.cfg.loop.song_mode = "rotate"
    runner.cfg.loop.until_lb_empty = True
    runner.cfg.game.lb_cost = cost
    runner.cfg.game.lb_auto = cost is None
    nav.effective_lb_cost = lambda n: min(n, 4)
    runner.source = make_source(runner.cfg)
    nav.next_challenge_song = lambda: nav.calls.append("rotate")
    stats = runner.run()
    assert stats.plays == 3 and stats.failures == 0 and not statuses
    assert starts == ["stop"] * 4
    assert [c for c in nav.calls if c in ("rotate", "start", "lb_check")] == [
        "start", "rotate", "start", "lb_check", "start", "rotate", "start"
    ]


def test_stop_while_waiting_lb_is_not_a_failure(tmp_path):
    runner, nav, starts, _ = idle(tmp_path, [(1, 600)])

    def wait(timeout=None):
        runner.stop.waits.append(timeout)
        runner.stop.set()
        return True

    runner.stop.wait = wait
    stats = runner.run()
    assert stats.plays == 1 and stats.failures == 0 and len(starts) == 2


class FakeTracker:
    def __init__(self):
        self.calls = []
        self.statuses = []  # 统计页上的「正在做什么」，和 calls 分开看（已有的断言只认 calls）

    def start(self):
        self.calls.append("start")

    def update(self, stats):
        self.calls.append(("update", stats.plays))

    def finish(self, stats):
        self.calls.append(("finish", stats.plays))

    def status(self, kind, detail="", **extra):
        self.statuses.append((kind, detail, extra))


def test_runner_updates_tracker(tmp_path):
    """统计页：开始、每局后、结束时更新；中途出错退出时也记下这次运行。"""
    runner, nav, store = make(tmp_path)
    runner.tracker = FakeTracker()
    assert runner.run() is runner.stats
    assert runner.tracker.calls == ["start", ("update", 1), ("update", 2), ("finish", 2)]

    def interrupted():
        raise KeyboardInterrupt

    runner, nav, store = make(tmp_path)
    runner.tracker = FakeTracker()
    runner._loop = interrupted
    with pytest.raises(KeyboardInterrupt):
        runner.run()
    assert runner.tracker.calls == ["start", ("finish", 0)]


def test_wait_lb_counted(tmp_path):
    """挂机等 LB 恢复的时间记进统计，等的时候也更新统计页。"""
    seq = [(0, 120), (None, None), (3, 1700), (2, None), (3, 1500), (3, None)]
    runner, nav, starts, statuses = idle(tmp_path, seq)
    runner.clock = lambda: runner.stop.now
    runner.tracker = FakeTracker()
    T = 1790600000.0
    runner.wall_clock = lambda: T + runner.stop.now
    stats = runner.run()
    assert stats.lb_wait_s == sum(runner.stop.waits) > 0
    assert runner.tracker.calls == ["start", *[("update", 1)] * 4, ("update", 2), ("update", 3), ("finish", 3)]
    # 统计页上的「正在做什么」：每局前换歌、演奏；等 LB 时每次醒来报一遍持有几个、下一个什么时候恢复
    kinds = [k for k, _, _ in runner.tracker.statuses]
    assert kinds == ["select", "play", "select", "play", "lb", "lb", "lb", "play", "select", "play"]
    lb = [(d, e) for k, d, e in runner.tracker.statuses if k == "lb"]
    assert lb == [
        ("持有 0 个，每局消耗 3 个", {"eta": T + 120}),
        ("持有 ? 个，每局消耗 3 个", {"eta": None}),
        ("持有 2 个，每局消耗 3 个", {"eta": T + sum(runner.stop.waits[:2]) + 1700}),  # 弹窗核对出来不够：按顶栏的倒计时
    ]
    assert runner.tracker.statuses[1][1] == "诗超绊 · EXPERT"


def test_runner_records_session(tmp_path):
    from ournotes_auto.stats import PAGE_MD, Tracker, load_sessions

    runner, nav, store = make(tmp_path)
    runner.tracker = Tracker(tmp_path, "重复刷歌")
    runner.run()
    [s] = load_sessions(tmp_path)
    assert (s.task, s.plays, s.fc, s.ap) == ("重复刷歌", 2, 2, 0)
    assert "| 2 局 |" in (tmp_path / PAGE_MD).read_text(encoding="utf-8")

def test_wait_lb_keeps_waiting_after_navigation_error(tmp_path):
    """等待中导航失败（如日期变更后重新登录失败）算一次失败，下一轮接着等，不换歌。"""
    from ournotes_auto.runner import NavigationError

    runner, nav, starts, statuses = idle(tmp_path, [NavigationError("假导航失败"), (3, None), (3, None)])
    stats = runner.run()
    assert stats.plays == 3 and stats.failures == 1 and not statuses
    assert nav.calls.count("next:random") == 2
    assert runner.stop.waits == []


def test_stop_during_navigation_is_not_a_failure(tmp_path):
    from ournotes_auto.runner import NavigationError

    runner, nav, store = make(tmp_path)

    def stopped(lb_short="zero"):
        runner.stop.set()
        raise NavigationError("已停止")

    nav.start_live = stopped
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == 0


def test_stop_during_sync_is_not_a_failure(tmp_path):
    """同步时被停止（sync 抛 InterruptedError）：正常结束，不当成意外错误。"""
    runner, nav, store = make(tmp_path)

    def stopped(chart, stop=None, require_sync_ok=True, retry=False, rough_ok=False):
        runner.stop.set()
        raise InterruptedError("同步被中止")

    runner.session.play = stopped
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == 0


def test_idle_claims_studio_on_schedule(tmp_path):
    """定时收获：开始时先领一次（在换歌前）；等 LB 时到了领取时间也醒来去领，领完回乐队确认页接着等。"""
    seq = [(0, 1000), (0, 400), (3, None), (3, None)]
    runner, nav, starts, statuses = idle(tmp_path, seq)
    runner.cfg.loop.studio_claim_hours = 0.25
    runner.clock = lambda: runner.stop.now
    stats = runner.run()
    assert stats.plays == 3 and stats.failures == 0 and not statuses
    assert runner.stop.waits == [600, 300]  # 第二次本该睡到 LB 恢复（405s），先醒来领
    waiting = ["ensure:expert", "lb", "ensure:expert", "lb", "daily:studio", "ensure:expert", "lb", "lb_check"]
    expected = ["daily:studio", "ensure:expert", "start", "next:random", "ensure:expert", "start", *waiting]
    expected += ["ensure:expert", "start", "next:random", "ensure:expert", "start"]
    calls = [c for c in nav.calls if c not in ("result", "leave", "clear_status")]
    assert calls[: len(expected)] == expected


@pytest.mark.parametrize("mode", ["pending", "none", "off", "due", "stopped", "error"])
def test_studio_claim_checks_task_badges_without_rescheduling(tmp_path, mode):
    runner, nav, _ = make(tmp_path)
    runner.cfg.loop.wait_lb = True
    runner.cfg.loop.studio_claim_hours = 4
    runner.cfg.loop.daily_claim_time = "" if mode == "off" else "2:30"
    due = runner.wall_clock() + (-1 if mode == "due" else 3600)
    runner._next_daily = due

    def badges():
        assert mode in ("pending", "none", "error")
        if mode == "error":
            raise NavigationError("补领失败")
        return ["missions", "pass"] if mode == "pending" else []

    nav.pending_task_rewards = badges
    if mode == "stopped":
        runner.stop.set()
    runner._claim_studio()
    assert nav.calls == ["daily:studio"] + (["daily:missions,pass"] if mode == "pending" else [])
    assert runner._next_daily == due


def test_studio_claim_failure_keeps_playing(tmp_path):
    """领不成（回不到主界面、领取出错）只记录，过一会儿再领，不算演奏失败。"""
    from ournotes_auto.runner import NavigationError

    runner, nav, store = make(tmp_path)
    runner.cfg.loop.max_plays = 3
    runner.cfg.loop.studio_claim_hours = 1
    now = [0.0]
    runner.clock = lambda: now[0]
    outcomes = [NavigationError("回不到主界面"), ["录音室练习"], []]

    def run_daily(jobs):
        nav.calls.append("daily")
        out = outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out

    def leave_result():
        nav.calls.append("leave")
        now[0] += 3600  # 每局之间过了一个间隔

    nav.run_daily, nav.leave_result = run_daily, leave_result
    stats = runner.run()
    assert stats.plays == 3 and stats.failures == 0 and not outcomes
    assert [c for c in nav.calls if c in ("daily", "leave")] == ["daily", "leave"] * 3


@pytest.mark.parametrize("frozen", [False, True])
def test_studio_claim_stopped_or_frozen(tmp_path, frozen):
    """领取时被停止：不算失败；画面卡住不动：照常停止。都不再打歌。"""
    from ournotes_auto.runner import NavigationError, ScreenFrozen

    runner, nav, store = make(tmp_path)
    runner.cfg.loop.studio_claim_hours = 4

    def run_daily(jobs):
        if frozen:
            raise ScreenFrozen("画面 60s 没有变化")
        runner.stop.set()
        raise NavigationError("已停止")

    nav.run_daily = run_daily
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == int(frozen)
    assert not any(c.startswith("start") for c in nav.calls)


def test_studio_claim_retries_sooner(tmp_path):
    """录音室练习没领成时不等满间隔，最多 30 分钟后再领；领成了按间隔。"""
    from ournotes_auto.runner import STUDIO_RETRY_S

    runner, nav, store = make(tmp_path)
    runner.cfg.loop.studio_claim_hours = 4
    runner.clock = lambda: 100.0
    nav.run_daily = lambda jobs: ["录音室练习"]
    runner._claim_studio()
    assert runner._next_claim == 100 + STUDIO_RETRY_S == 1900
    runner.clock = lambda: 1900.0
    nav.run_daily = lambda jobs: []
    runner._claim_studio()
    assert runner._next_claim == 1900 + 4 * 3600
    runner.cfg.loop.studio_claim_hours = 0.25  # 间隔本来就短于 30 分钟时按间隔
    runner._next_claim = 0.0
    nav.run_daily = lambda jobs: ["录音室练习"]
    runner._claim_studio()
    assert runner._next_claim == 1900 + 900


def at(day, hour, minute):
    """2026-10-<day> hour:minute（本地时间）的 Unix 秒。"""
    return datetime(2026, 10, day, hour, minute).timestamp()


def test_next_daily_time():
    assert next_daily_time(at(3, 12, 0), (22, 30)) == at(3, 22, 30)
    assert next_daily_time(at(3, 22, 29), (22, 30)) == at(3, 22, 30)
    assert next_daily_time(at(3, 22, 30), (22, 30)) == at(4, 22, 30)  # 刚到点（刚领过）算明天
    assert next_daily_time(at(3, 23, 10), (22, 30)) == at(4, 22, 30)
    assert next_daily_time(at(3, 23, 10), (0, 5)) == at(4, 0, 5)


def test_idle_claims_daily_while_waiting_lb(tmp_path):
    """每天领取日常：开始时不领，等第一次到点；等 LB 时到了领取时间也醒来去领，领完回乐队确认页接着等。"""
    runner, nav, starts, statuses = idle(tmp_path, [(0, 1000), (3, None), (3, None)])
    runner.cfg.loop.daily_claim_time = "22:30"
    runner.wall_clock = lambda: at(3, 22, 25) + runner.stop.now
    stats = runner.run()
    assert stats.plays == 3 and stats.failures == 0 and not statuses
    assert runner.stop.waits == [300]  # 本该睡到 LB 恢复（1005s），先醒来领
    daily = "daily:" + ",".join(IDLE_DAILY_JOBS)
    waiting = ["ensure:expert", "lb", daily, "ensure:expert", "lb", "lb_check"]
    expected = ["ensure:expert", "start", "next:random", "ensure:expert", "start", *waiting]
    expected += ["ensure:expert", "start", "next:random", "ensure:expert", "start"]
    calls = [c for c in nav.calls if c not in ("result", "leave", "clear_status")]
    assert calls[: len(expected)] == expected
    assert nav.calls.count(daily) == 1 and runner._next_daily == at(4, 22, 30)
    assert "studio" not in IDLE_DAILY_JOBS and "story" not in IDLE_DAILY_JOBS


def test_idle_lb_cost_zero_plays_on(tmp_path):
    """挂机每局消耗选 0：有 LB 就消耗、用完消耗 0（由导航按持有数选），不等恢复，一直打；
    跨过领取时间时在两局之间（换歌前）领日常。"""
    runner, nav, store = make(tmp_path, mode="random")
    runner.cfg.loop.max_plays = 4
    runner.cfg.loop.wait_lb = True
    runner.cfg.game.lb_cost = 0
    runner.cfg.loop.daily_claim_time = "22:30"
    runner.stop = FakeStop()
    now = [at(3, 21, 0)]
    runner.wall_clock = lambda: now[0]

    def leave_result():
        nav.calls.append("leave")
        now[0] += 3600  # 每局之间过一小时

    nav.leave_result = leave_result
    stats = runner.run()
    assert stats.plays == 4 and stats.failures == 0
    assert runner.stop.waits == [] and "lb" not in nav.calls
    calls = [c for c in nav.calls if c in ("start:auto", "leave") or c.startswith("daily")]
    daily = "daily:" + ",".join(IDLE_DAILY_JOBS)
    assert calls == ["start:auto", "leave"] * 2 + [daily] + ["start:auto", "leave"] * 2
    assert nav.calls[nav.calls.index(daily) + 1] == "next:random"


def test_daily_claim_retries_then_waits_for_tomorrow(tmp_path):
    """日常没领全（或领取出错）隔 10 分钟再领一遍，一天最多 3 遍；电脑睡过几天也只补领一次。"""
    from ournotes_auto.runner import DAILY_RETRY_S, NavigationError

    runner, nav, store = make(tmp_path)
    runner.cfg.loop.daily_claim_time = "22:30"
    now = [at(3, 12, 0)]
    runner.wall_clock = lambda: now[0]
    outcomes = [["礼物盒"], NavigationError("回不到主界面"), ["任务"], [], []]
    jobs = []

    def run_daily(chosen):
        jobs.append(tuple(chosen))
        out = outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out

    nav.run_daily = run_daily
    runner._claim_daily()
    assert jobs == [] and runner._claim_wait() == 10.5 * 3600
    for i, minute in enumerate((30, 40, 50)):
        now[0] = at(3, 22, minute)
        runner._claim_daily()
        assert len(jobs) == i + 1
    assert DAILY_RETRY_S == 600 and runner._next_daily == at(4, 22, 30)  # 领了 3 遍还没领全：明天再领
    now[0] = at(4, 22, 31)
    runner._claim_daily()
    assert len(jobs) == 4 and runner._next_daily == at(5, 22, 30)
    now[0] = at(8, 9, 0)  # 电脑睡了几天
    runner._claim_daily()
    runner._claim_daily()
    assert len(jobs) == 5 and runner._next_daily == at(8, 22, 30) and not outcomes
    assert set(jobs) == {IDLE_DAILY_JOBS}


class ApSource:
    """记录 Runner 对选曲策略的回调。"""

    difficulty = "hard"

    def __init__(self, songs=2):
        self.left = songs
        self.log = []

    def advance(self, nav, first):
        self.log.append(("advance", first))
        self.left -= 1
        return self.left >= 0

    def done(self, song, difficulty, result, playable=True):
        self.log.append(("done", song.music_id, difficulty, result is not None, playable))

    def close(self, nav):
        self.log.append(("close",))


def test_runner_reports_to_source(tmp_path):
    runner, nav, store = make(tmp_path)
    runner.cfg.loop.max_plays = 0
    nav.diff = "hard"
    runner.source = src = ApSource(songs=2)
    stats = runner.run()
    assert stats.plays == 2
    assert src.log == [
        ("advance", True),
        ("done", 100008, "hard", True, True),
        ("advance", False),
        ("done", 100008, "hard", True, True),
        ("advance", False),
        ("close",),
    ]
    assert nav.calls[0] == "ensure:hard"


def test_runner_marks_missing_chart_unplayable(tmp_path):
    from ournotes_auto.charts.bdon import ChartNotFound

    runner, nav, store = make(tmp_path)
    runner.cfg.loop.max_plays = 0
    runner.cfg.loop.max_failures = 1
    runner.source = src = ApSource(songs=5)

    def missing(mid, diff, title=""):
        raise ChartNotFound(f"{mid}_{diff}")

    runner.client.chart = missing
    stats = runner.run()
    assert stats.failures == 1
    assert ("done", 100008, "expert", False, False) in src.log
    assert src.log[-1] == ("close",)


@pytest.mark.parametrize("error", [ConnectionError("无法下载"), ValueError("资源文件名无效")])
def test_runner_counts_chart_download_error_as_failure(tmp_path, error):
    runner, nav, store = make(tmp_path)
    runner.cfg.loop.max_plays = 0
    runner.cfg.loop.max_failures = 2
    runner.source = src = ApSource(songs=5)

    def offline(mid, diff, title=""):
        raise error

    runner.client.chart = offline
    stats = runner.run()  # 谱面站连不上：算失败，不是直接崩掉
    assert stats.failures == 2
    assert not any(entry[0] == "done" for entry in src.log)


class ArenaNav(FakeNav):
    """激奏舞台：首页的乐队、匹配后难度选择页上的曲名、结果弹窗（名次、段位分、判定数）。"""

    def __init__(self, title="诗超绊", band="mygo", counts=True):
        super().__init__(title)
        self.band, self.counts = band, counts

    def arena_band(self):
        return self.band

    def arena_select_band(self, band):
        self.calls.append(f"band:{band}")
        self.band = band

    def start_arena(self, lb_short="zero"):
        self.calls.append(f"arena:{lb_short}")
        return SongLabel(self.title, "expert", 27)

    def arena_ready(self):
        self.calls.append("ready")

    def read_arena_result(self, expected_total=None):
        self.calls.append("arena_result")
        return ArenaOutcome(2, 15, 1015, result_counts() if self.counts else None, 0)


def make_arena(tmp_path, nav=None, max_plays=2, **kw):
    runner, _, store = make(tmp_path, **kw)
    runner.cfg.loop.arena, runner.cfg.loop.max_plays = True, max_plays
    runner.nav = nav or ArenaNav()
    runner.source = make_source(runner.cfg)
    return runner, runner.nav, store


@pytest.mark.parametrize("band", ["current", "mygo", "rotate", "selected"])
def test_arena_maintenance_is_a_normal_early_exit(tmp_path, band, caplog):
    from ournotes_auto.runner import ArenaMaintenance

    runner, nav, store = make_arena(tmp_path)
    runner.cfg.loop.arena_band = band
    runner.cfg.loop.arena_bands = "mygo,mewtype"
    runner.source = make_source(runner.cfg)

    def maintenance(*args):
        nav.calls.append("maintenance")
        raise ArenaMaintenance("激奏舞台维护中")

    nav.ensure_band_confirm = nav.arena_select_band = maintenance
    with caplog.at_level("INFO"):
        stats = runner.run()
    assert not stats.failed and not stats.maintenance and stats.reason == "激奏舞台维护"
    assert stats.plays == stats.failures == stats.no_match == 0
    assert "激奏舞台维护中" in stats.summary()
    assert nav.calls == ["maintenance"] and "跳过本次激奏舞台" in caplog.text
    assert not store.history() and not store.arena_history()


def test_arena_maintenance_keeps_completed_round(tmp_path):
    from ournotes_auto.runner import ArenaMaintenance

    runner, nav, store = make_arena(tmp_path)
    start = nav.start_arena

    def start_until_maintenance(lb_short):
        if runner.stats.plays:
            raise ArenaMaintenance("激奏舞台维护中")
        return start(lb_short)

    nav.start_arena = start_until_maintenance
    stats = runner.run()
    assert not stats.failed and stats.reason == "激奏舞台维护"
    assert stats.plays == 1 and stats.failures == stats.no_match == 0
    assert len(store.history()) == len(store.arena_history()) == 1


def test_arena_plays_and_records(tmp_path):
    """激奏舞台：匹配、认歌、准备完毕后演奏，记下乐队、名次、段位分和判定数；判定数也照常记进演奏记录。"""
    runner, nav, store = make_arena(tmp_path)
    stats = runner.run()
    assert stats.plays == 2 and stats.failures == 0
    assert nav.calls == ["ensure:expert", "arena:zero", "ready", "arena_result", "leave"] * 2
    assert len(store.history()) == 2
    a = store.arena_history()
    assert len(a) == 2 and not store.records_path.samefile(store.arena_path)
    assert a[0].max_combo == store.history()[0].max_combo == 1027
    assert (a[0].band, a[0].placement, a[0].ap_gain, a[0].ap_total, a[0].lb_cost) == ("mygo", 2, 15, 1015, 0)
    assert (a[0].title, a[0].music_id, a[0].played, a[0].score, a[0].perfect, a[0].great, a[0].miss) == ("诗超绊", 100008, True, 123, 1000, 27, 0)


def test_arena_plays_set_difficulty(tmp_path):
    """激奏舞台打设定的难度（#134）：认歌、取谱面、记录都按这个难度。"""
    runner, nav, store = make_arena(tmp_path, max_plays=1)
    runner.cfg.game.difficulty = "hard"
    runner.source = make_source(runner.cfg)
    charts = []
    chart = runner.client.chart
    runner.client.chart = lambda mid, diff, title="": charts.append(diff) or chart(mid, diff, title)
    assert runner.run().plays == 1
    assert charts == ["hard"]
    (r,) = store.history()
    assert r.difficulty == "hard"


def test_arena_record_time(tmp_path):
    """激奏舞台的一局记的是它的演奏记录的时间（中间隔了一会儿也一样）：统计页按这个把激奏舞台打的局从普通演奏里分出来。"""
    runner, nav, store = make_arena(tmp_path, max_plays=1)
    record = runner._record

    def slow(outcome, rc):
        result = record(outcome, rc)
        time.sleep(0.05)
        return result

    runner._record = slow
    runner.run()
    (r,), (a,) = store.history(), store.arena_history()
    assert a.timestamp == r.timestamp and a.music_id == r.music_id


def test_arena_unknown_song_waits_out_match(tmp_path):
    """认不出歌：这局不演奏，照样等对局结束、记下名次，算失败；谱面站没有谱面时一样。"""
    runner, nav, store = make_arena(tmp_path, ArenaNav(title="不认识的歌", counts=False), max_plays=0)
    runner.cfg.loop.max_failures = 1
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == 1 and runner.session.retries == []
    assert nav.calls == ["ensure:expert", "arena:zero", "ready", "arena_result", "leave"]
    assert store.history() == []
    (a,) = store.arena_history()
    assert (a.title, a.music_id, a.played, a.placement, a.perfect) == ("不认识的歌", None, False, 2, None)

    from ournotes_auto.charts.bdon import ChartNotFound

    runner, nav, store = make_arena(tmp_path / "missing", max_plays=0)
    runner.cfg.loop.max_failures = 1

    def missing(mid, diff, title=""):
        raise ChartNotFound(f"{mid}_{diff}")

    runner.client.chart = missing
    assert runner.run().failures == 1 and runner.session.retries == []
    (a,) = store.arena_history()
    assert (a.music_id, a.played) == (100008, False)


def test_arena_invalid_chart_waits_out_match(tmp_path):
    runner, nav, store = make_arena(tmp_path, max_plays=0)
    runner.cfg.loop.max_failures = 1

    def invalid(mid, diff, title=""):
        raise ValueError("谱面分块格式错误")

    runner.client.chart = invalid
    assert runner.run().failures == 1 and runner.session.retries == []
    (a,) = store.arena_history()
    assert (a.music_id, a.played) == (100008, False)


def test_arena_no_retry(tmp_path):
    """激奏舞台演奏中没有暂停：同步失败不重试，等歌放完；结算页的判定数还是记在激奏舞台的记录里。"""
    runner, nav, store = make_arena(tmp_path, max_plays=1, fails=1)
    runner.cfg.loop.max_failures = 1
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == 1
    assert "retry" not in nav.calls and runner.session.retries == [False]
    assert store.history() == []
    (a,) = store.arena_history()
    assert not a.played and a.perfect == 1000


def test_arena_plays_rough_sync(tmp_path):
    """激奏舞台同步不可信只是因为残差偏大（#130）：照常演奏、记下结果，但不拿来修正 offset；
    能重试的自由演出照旧从头重试。"""
    runner, nav, store = make_arena(tmp_path, max_plays=1, fails=1, rough=True)
    stats = runner.run()
    assert stats.plays == 1 and stats.failures == 0
    assert "retry" not in nav.calls and runner.session.retries == [False]
    (r,) = store.history()
    assert r.offset_ms == 3.0 and store.learned_offset_ms == 0.0
    (a,) = store.arena_history()
    assert a.played
    runner, nav, _ = make(tmp_path / "free", fails=1, rough=True)
    runner.cfg.loop.max_plays = 1
    runner.run()
    assert "retry" in nav.calls and runner.session.retries == [False, True]


def test_arena_selected_first_read_failure_does_not_start_match(tmp_path):
    runner, nav, store = make_arena(tmp_path, max_plays=1)
    runner.cfg.loop.arena_band = "selected"
    runner.cfg.loop.arena_bands = "mewtype,dumbrock"
    runner.source = make_source(runner.cfg)

    def failed_read():
        assert not any(c.startswith("arena:") for c in nav.calls)
        nav.arena_band = lambda: nav.band
        nav.band = "dumbrock"
        raise NavigationError("读队失败")

    nav.arena_band = failed_read
    assert runner.run().plays == 1
    assert [a.band for a in store.arena_history()] == ["dumbrock"]


def test_arena_selected_retries_same_band_before_matching(tmp_path):
    class RetryNav(ArenaNav):
        attempts = 0

        def arena_select_band(self, band):
            self.attempts += 1
            if self.attempts == 1:
                raise NavigationError("切换失败")
            super().arena_select_band(band)

    runner, nav, store = make_arena(tmp_path, nav=RetryNav())
    runner.cfg.loop.arena_band = "selected"
    runner.cfg.loop.arena_bands = "dumbrock,mewtype"
    runner.source = make_source(runner.cfg)
    runner.run()
    assert nav.attempts == 3
    assert [a.band for a in store.arena_history()] == ["mewtype", "dumbrock"]


@pytest.mark.parametrize("band", ["mygo", None])
def test_arena_selected_rechecks_after_lb_wait(tmp_path, band):
    runner, nav, _ = make_arena(tmp_path)
    runner.cfg.loop.arena_band = "selected"
    runner.cfg.loop.arena_bands = "avemujica,mewtype"
    runner.source = make_source(runner.cfg)
    assert runner._advance(True)
    nav.band = band
    with pytest.raises(NavigationError, match="重新选队"):
        runner.play_once()
    assert not any(c.startswith("arena:") for c in nav.calls)
    assert runner._advance(False) and nav.band == "avemujica"


def test_gekiso_does_not_switch_bands_or_record_rank(tmp_path):
    runner, nav, store = make_arena(tmp_path, max_plays=2)
    runner.cfg.loop.arena = False
    runner.cfg.loop.gekiso = True
    runner.cfg.loop.arena_band = "selected"
    runner.source = make_source(runner.cfg)
    nav.arena_band = lambda: pytest.fail("普通对战不读段位乐队")
    runner.run()
    assert runner.stats.plays == 2 and not list(store.arena_history())
    assert nav.calls.count("ready") == 2 and not any(c.startswith("band:") for c in nav.calls)


def test_arena_rotate_bands(tmp_path):
    """轮流打每个乐队：每局前在首页换好乐队，记下的是这局选的乐队；打到 LB 用完时 LB 不够就停。"""
    runner, nav, store = make_arena(tmp_path, max_plays=3)
    runner.cfg.loop.arena_band = "rotate"
    runner.cfg.loop.until_lb_empty, runner.cfg.game.lb_cost = True, 2
    runner.source = make_source(runner.cfg)
    runner.run()
    assert [a.band for a in store.arena_history()] == ["mygo", "avemujica", "mewtype"]
    assert [c for c in nav.calls if c.startswith(("band:", "arena:"))] == [
        "band:mygo", "arena:stop", "band:avemujica", "arena:stop", "band:mewtype", "arena:stop"
    ]


class NoMatchNav(ArenaNav):
    """激奏舞台匹配：``matches`` 依次是每次匹配的结果（False 为到了时限也没匹配到对局，用完了一直没匹配到），
    每次匹配过 300 秒。"""

    def __init__(self, now, matches=()):
        super().__init__()
        self.now, self.matches = now, list(matches)

    def start_arena(self, lb_short="zero"):
        self.now[0] += 300
        if not (self.matches and self.matches.pop(0)):
            self.calls.append("no_match")
            raise ArenaNoMatch("300s 内没有匹配到对局")
        return super().start_arena(lb_short)

    def go_home(self):
        self.calls.append("home")


def no_match_runner(tmp_path, matches=()):
    now = [0.0]
    runner, nav, _ = make_arena(tmp_path, NoMatchNav(now, matches), max_plays=0)
    runner.clock = lambda: now[0]
    return runner, nav


def test_arena_no_match_moves_on(tmp_path):
    """#113：激奏舞台一直没匹配到对局（这个时段没人）不算失败、不按连续失败停下，从第一次匹配起
    ARENA_NO_MATCH_S（1 小时）都没匹配到才回主界面结束，接着跑后面的任务。"""
    runner, nav = no_match_runner(tmp_path)
    stats = runner.run()
    assert stats.failures == 0 and stats.plays == 0
    assert stats.no_match == ARENA_NO_MATCH_S / 300 and stats.unmatched
    assert nav.calls[-2:] == ["no_match", "home"] and nav.calls.count("home") == 1
    assert "没匹配到对局 12 次，提前结束" in stats.summary()


def test_arena_no_match_reset_by_match(tmp_path):
    """中间匹配到过对局：从那以后重新计时。"""
    runner, nav = no_match_runner(tmp_path, [False] * 11 + [True])
    stats = runner.run()
    assert stats.plays == 1 and stats.failures == 0 and stats.unmatched
    assert stats.no_match == 11 + ARENA_NO_MATCH_S / 300


def test_arena_no_match_go_home_fails(tmp_path):
    """结束时回不到主界面：照样结束（后面的任务自己会导航），不算失败。"""
    runner, nav = no_match_runner(tmp_path)

    def go_home():
        raise NavigationError("回不到主界面")

    nav.go_home = go_home
    stats = runner.run()
    assert stats.unmatched and stats.failures == 0

def test_runner_skips_close_when_stopped(tmp_path):
    from ournotes_auto.runner import NavigationError

    runner, nav, store = make(tmp_path)
    runner.source = src = ApSource()

    def stopped(lb_short="zero"):
        runner.stop.set()
        raise NavigationError("已停止")

    nav.start_live = stopped
    runner.run()
    assert ("close",) not in src.log


def test_failed_leave_keeps_result(tmp_path):
    """离开结算页失败（如没见过的结算页）：这一局已经记下，只算导航失败。"""
    from ournotes_auto.runner import NavigationError

    runner, nav, store = make(tmp_path)
    runner.cfg.loop.max_plays = 1
    runner.source = src = ApSource()

    def broken():
        raise NavigationError("未能离开结算页")

    nav.leave_result = broken
    stats = runner.run()
    assert stats.plays == 1 and stats.full_combo == 1 and stats.failures == 1
    assert len(store.history()) == 1
    assert ("done", 100008, "expert", True, True) in src.log


@pytest.mark.parametrize("where", ["leave", "advance"])
def test_frozen_screen_stops_at_once(tmp_path, where):
    """画面卡住不动：不再重试，也不去恢复选曲页的设置。"""
    from ournotes_auto.runner import ScreenFrozen

    runner, nav, store = make(tmp_path)
    runner.cfg.loop.max_plays = 0
    runner.source = src = ApSource(songs=5)

    def frozen(*a):
        raise ScreenFrozen("画面 60s 没有变化")

    if where == "leave":
        nav.leave_result = frozen
    else:
        advance = src.advance
        src.advance = lambda nav, first: advance(nav, first) if first else frozen()
    stats = runner.run()
    assert stats.plays == 1 and stats.failures == 1
    assert len(store.history()) == 1
    assert ("close",) not in src.log
    assert stats.failed and stats.reason == "画面冻结"
    assert [e for e in src.log if e[0] == "advance"] == [("advance", True)]


@pytest.mark.parametrize("where", ["start", "retry", "advance", "studio"])
def test_maintenance_fails_task_at_once(tmp_path, where):
    """服务器维护：不是挂机时任务直接失败（打过几局也算失败），不重试也不去恢复选曲页的设置。"""
    from ournotes_auto.runner import ServerMaintenance

    runner, nav, store = make(tmp_path, fails=1 if where == "retry" else 0)
    runner.cfg.loop.max_plays = 0
    runner.cfg.loop.studio_claim_hours = 4 if where == "studio" else 0
    runner.source = src = ApSource(songs=5)

    def maintenance(*a):
        raise ServerMaintenance("服务器维护中")

    if where == "start":
        nav.start_live = maintenance
    elif where == "retry":
        nav.retry_live = maintenance
    elif where == "advance":
        advance = src.advance
        src.advance = lambda nav, first: advance(nav, first) if first else maintenance()
    else:
        nav.run_daily = maintenance
    stats = runner.run()
    assert stats.maintenance and stats.failures == 1
    assert stats.plays == (1 if where == "advance" else 0)
    assert ("close",) not in src.log
    assert "relogin" not in nav.calls


def test_idle_waits_out_maintenance(tmp_path):
    """挂机遇到服务器维护：每 10 分钟回到标题画面重新登录看一次，开服后接着挂（这局不算失败）。"""
    from ournotes_auto.runner import MAINTENANCE_POLL_S, ServerMaintenance

    runner, nav, starts, statuses = idle(tmp_path, [], exhausted_at=())
    starts_live = nav.start_live
    logins = [ServerMaintenance("服务器维护中"), ServerMaintenance("服务器维护中"), None]

    def start_live(lb_short="zero"):
        starts_live(lb_short)
        if len(starts) == 2:
            raise ServerMaintenance("服务器维护中")

    def relogin():
        nav.calls.append("relogin")
        out = logins.pop(0)
        if out is not None:
            raise out

    nav.start_live, nav.relogin = start_live, relogin
    stats = runner.run()
    assert stats.plays == 3 and stats.failures == 0 and not stats.maintenance and not logins
    assert runner.stop.waits == [MAINTENANCE_POLL_S] * 3
    calls = [c for c in nav.calls if c not in ("result", "leave", "clear_status")]
    expected = ["ensure:expert", "start", "next:random", "ensure:expert", "start", "relogin", "relogin", "relogin"]
    assert calls[: len(expected) + 2] == [*expected, "next:random", "ensure:expert"]


def test_idle_maintenance_while_waiting_lb(tmp_path):
    """等 LB 恢复时遇到维护：开服后接着等 LB、打原来那首（不换歌）。"""
    from ournotes_auto.runner import MAINTENANCE_POLL_S, ServerMaintenance

    runner, nav, starts, statuses = idle(tmp_path, [ServerMaintenance("服务器维护中"), (3, None), (3, None)])
    stats = runner.run()
    assert stats.plays == 3 and stats.failures == 0 and not statuses
    assert runner.stop.waits == [MAINTENANCE_POLL_S]
    assert nav.calls.count("relogin") == 1 and nav.calls.count("next:random") == 2


@pytest.mark.parametrize("error", ["stop", "frozen", "update", "other"])
def test_idle_maintenance_wait_ends(tmp_path, error):
    """等开服时被停止：不算失败；重新登录时画面卡住、要求更新游戏：照常停止；遇到别的问题：交给下一局的导航。"""
    from ournotes_auto.runner import GameUpdateRequired, NavigationError, ScreenFrozen, ServerMaintenance

    runner, nav, starts, statuses = idle(tmp_path, [], exhausted_at=())
    runner.cfg.loop.max_plays = 2
    starts_live = nav.start_live

    def start_live(lb_short="zero"):
        starts_live(lb_short)
        if len(starts) == 1:
            if error == "stop":
                runner.stop.set()
            raise ServerMaintenance("服务器维护中")

    def relogin():
        nav.calls.append("relogin")
        if error == "frozen":
            raise ScreenFrozen("画面 60s 没有变化")
        if error == "update":
            raise GameUpdateRequired("游戏有新版本，请先手动更新游戏")
        raise NavigationError("180s 内未能进入游戏")

    nav.start_live, nav.relogin = start_live, relogin
    stats = runner.run()
    assert not stats.maintenance
    if error == "stop":
        assert stats.plays == 0 and stats.failures == 0 and "relogin" not in nav.calls
    elif error in ("frozen", "update"):
        assert stats.plays == 0 and stats.failures == 1
    else:
        assert stats.plays == 2 and stats.failures == 0 and nav.calls.count("relogin") == 1


@pytest.mark.parametrize("second", ["maintenance", "plays"])
def test_idle_maintenance_pushes(tmp_path, monkeypatch, second):
    """挂机遇到维护在后台推送一次：重新登录出了别的问题、下一局又回来等时不重复推送；开服后推送一次
    （等到开服的，或下一局的导航自己进了游戏、打完一局的）。"""
    from ournotes_auto import notify
    from ournotes_auto.runner import NavigationError, ServerMaintenance

    pushed = []
    monkeypatch.setattr(notify, "push", lambda cfg, event, title, text, wait=True: pushed.append((event, title, wait)))
    runner, nav, starts, statuses = idle(tmp_path, [], exhausted_at=())
    runner.cfg.loop.max_plays = 2
    starts_live = nav.start_live
    logins = [NavigationError("180s 内未能进入游戏"), None]

    def start_live(lb_short="zero"):
        starts_live(lb_short)
        if len(starts) == 1 or (len(starts) == 2 and second == "maintenance"):
            raise ServerMaintenance("服务器维护中")

    def relogin():
        nav.calls.append("relogin")
        if out := logins.pop(0):
            raise out

    nav.start_live, nav.relogin = start_live, relogin
    stats = runner.run()
    assert stats.plays == 2 and stats.failures == 0
    assert pushed == [("maintenance", "服务器维护中", False), ("maintenance", "已开服", False)]
    assert nav.calls.count("relogin") == (2 if second == "maintenance" else 1)


@pytest.mark.parametrize("plays", [0, 1])
def test_idle_restarts_for_update(tmp_path, plays):
    """挂机收到更新请求：在下一局开头退出，不多打、不恢复选曲页的设置（Agent 换完用同样的参数重新启动）。"""
    runner, nav, starts, _ = idle(tmp_path, [], exhausted_at=())
    runner.cfg.loop.max_plays = 0
    runner.source = src = ApSource(songs=5)
    if plays:
        leave = nav.leave_result

        def leave_result():
            leave()
            runner.update.set()  # 第一局打完时收到

        nav.leave_result = leave_result
    else:
        runner.update.set()  # 开始前就收到了
    stats = runner.run()
    assert stats.restart and stats.plays == plays and stats.failures == 0
    assert len(starts) == plays
    assert [e[0] for e in src.log] == ["advance", "done"] * plays  # 没再换歌，也没有 close
    if not plays:
        assert nav.calls == []


@pytest.mark.parametrize("where", ["lb", "maintenance"])
def test_update_while_idle_waiting(tmp_path, where):
    """等 LB 恢复、等开服时收到更新请求：醒来就退出，不再进乐队确认页、不重新登录，不算失败。"""
    from ournotes_auto.runner import LB_POLL_MARGIN_S, MAINTENANCE_POLL_S, ServerMaintenance

    if where == "lb":
        runner, nav, starts, statuses = idle(tmp_path, [(0, 120)])  # 醒来再读 LB 会因读完了出错
    else:
        runner, nav, starts, statuses = idle(tmp_path, [], exhausted_at=())
        starts_live = nav.start_live

        def start_live(lb_short="zero"):
            starts_live(lb_short)
            if len(starts) == 2:
                raise ServerMaintenance("服务器维护中")

        nav.start_live = start_live
        nav.relogin = lambda: pytest.fail("收到更新请求后不该再重新登录")
    runner.cfg.loop.max_plays = 0
    wait = runner.stop.wait

    def waiting(timeout=None):
        runner.update.set()  # 睡着的时候收到
        return wait(timeout)

    runner.stop.wait = waiting
    stats = runner.run()
    assert stats.restart and stats.plays == 1 and stats.failures == 0 and not stats.maintenance
    assert len(starts) == 2
    if where == "lb":
        assert runner.stop.waits == [120 + LB_POLL_MARGIN_S] and not statuses
        assert nav.calls[-2:] == ["ensure:expert", "lb"]
    else:
        assert runner.stop.waits == [MAINTENANCE_POLL_S]
        assert nav.calls[-1] == "start"


@pytest.mark.parametrize("case", ["max_plays", "no_wait_lb"])
def test_update_ignored_unless_idle_forever(tmp_path, case):
    """限了局数、不是挂机的任务总会结束：收到更新请求照常打完，等任务结束再更新。"""
    if case == "max_plays":
        runner, nav, starts, statuses = idle(tmp_path, [(0, 120), (3, None), (3, None)])  # 打 3 局，中间等一次 LB
        runner.update.set()
        stats = runner.run()
        assert stats.plays == 3 and len(starts) == 4 and not statuses
    else:
        runner, nav, store = make(tmp_path)
        runner.cfg.loop.max_plays = 0
        src = ApSource(songs=2)
        update = threading.Event()
        update.set()
        # 和 cmd_run 一样按位置传第 9 个参数
        runner = Runner(runner.cfg, nav, runner.session, runner.client, runner.catalog, store, None, src, update)
        assert runner.update is update
        stats = runner.run()
        assert stats.plays == 2 and src.log[-1] == ("close",)
    assert not stats.restart and stats.failures == 0


RERUN_SINCE = datetime(2026, 10, 27, 18, 0, tzinfo=timezone.utc).timestamp()  # 北京时间 2:00，一小时后游戏日期变更


def rerun_idle(tmp_path, statuses, exhausted_at=(2,), since=RERUN_SINCE, max_plays=0):
    """开着「每天重跑前面的任务」的挂机（前面的任务在 ``since`` 开始运行），其余同 :func:`idle`。"""
    runner, nav, starts, statuses = idle(tmp_path, statuses, exhausted_at)
    runner.cfg.loop.max_plays = max_plays
    runner.cfg.loop.rerun_since = since
    runner = Runner(runner.cfg, nav, runner.session, runner.client, runner.catalog, runner.store, runner.stop)
    return runner, nav, starts, statuses


def test_idle_reruns_between_plays(tmp_path):
    """前面的任务开始后游戏第一次日期变更、再过 5 分钟：在下一局开头退出（恢复选曲页的设置），不算失败；之前照常打。"""
    from ournotes_auto.records import next_game_day
    from ournotes_auto.runner import RERUN_DELAY_S

    runner, nav, starts, _ = rerun_idle(tmp_path, [], exhausted_at=())
    due = next_game_day(RERUN_SINCE) + RERUN_DELAY_S
    assert RERUN_DELAY_S == 300 and due == RERUN_SINCE + 3600 + 300 and runner._rerun_at == due
    runner.source = src = ApSource(songs=10)
    now = [RERUN_SINCE + 600]
    runner.wall_clock = lambda: now[0]
    leave = nav.leave_result

    def leave_result():
        leave()
        now[0] += 1200  # 每局之间过 20 分钟

    nav.leave_result = leave_result
    stats = runner.run()
    assert stats.rerun and not stats.restart and stats.plays == 3 and stats.failures == 0 and len(starts) == 3
    assert [e[0] for e in src.log] == ["advance", "done"] * 3 + ["close"]


def test_idle_reruns_while_waiting_lb(tmp_path):
    """等 LB 恢复时到了重跑的时间：按它醒来（不睡到下次看 LB），醒来就退出，不再进乐队确认页。"""
    from ournotes_auto.runner import LB_POLL_S

    runner, nav, starts, statuses = rerun_idle(tmp_path, [(0, 7200)])
    assert LB_POLL_S > 400
    runner.wall_clock = lambda: runner._rerun_at - 400 + runner.stop.now
    stats = runner.run()
    assert stats.rerun and stats.plays == 1 and stats.failures == 0 and not statuses
    assert runner.stop.waits == [400] and len(starts) == 2 and nav.calls.count("lb") == 1


def test_idle_rerun_waits_for_maintenance(tmp_path, monkeypatch):
    """等开服时到了重跑的时间：照常等到开服、重新登录（维护期间前面的任务也跑不了），回到两局之间再退出。"""
    from ournotes_auto import notify
    from ournotes_auto.runner import MAINTENANCE_POLL_S, ServerMaintenance

    monkeypatch.setattr(notify, "push", lambda *args, **kw: None)
    runner, nav, starts, _ = rerun_idle(tmp_path, [], exhausted_at=())
    runner.source = ApSource(songs=5)  # 不退出时打完 5 首结束，不会一直打下去
    runner.wall_clock = lambda: runner._rerun_at - 100 + runner.stop.now
    starts_live = nav.start_live

    def start_live(lb_short="zero"):
        starts_live(lb_short)
        if len(starts) == 2:
            raise ServerMaintenance("服务器维护中")

    nav.start_live = start_live
    nav.relogin = lambda: nav.calls.append("relogin")
    stats = runner.run()
    assert stats.rerun and stats.plays == 1 and stats.failures == 0 and not stats.maintenance
    assert runner.stop.waits == [MAINTENANCE_POLL_S] and nav.calls.count("relogin") == 1 and len(starts) == 2


def test_rerun_overdue_at_start_waits_for_game(tmp_path, monkeypatch):
    """挂机一开始就过了重跑的时间（维护期间为换新版本重新启动）：先等到开服、进游戏打一局再退出，
    不在进游戏之前就退出（维护期间前面的任务也跑不了）。"""
    from ournotes_auto import notify
    from ournotes_auto.runner import ServerMaintenance

    monkeypatch.setattr(notify, "push", lambda *args, **kw: None)
    runner, nav, starts, _ = rerun_idle(tmp_path, [], exhausted_at=())
    runner.source = src = ApSource(songs=5)
    runner.wall_clock = lambda: runner._rerun_at + 3600 + runner.stop.now
    advance = src.advance

    def advance_after_maintenance(nav, first):
        if not src.log:
            src.log.append(("maintenance", first))
            raise ServerMaintenance("服务器维护中")
        return advance(nav, first)

    src.advance = advance_after_maintenance
    nav.relogin = lambda: nav.calls.append("relogin")
    stats = runner.run()
    assert stats.rerun and stats.plays == 1 and stats.failures == 0 and len(starts) == 1
    assert nav.calls.count("relogin") == 1 and [e[0] for e in src.log] == ["maintenance", "advance", "done", "close"]


@pytest.mark.parametrize("continues", [True, False])
def test_daily_claimed_after_rerun(tmp_path, continues):
    """重跑完前面的任务接着挂机（continues）：重跑期间到了领取时间的马上补领（不然领取时间在重跑期间时每天都错过）；
    别的挂机照常等第一次到点。"""
    runner, nav, store = make(tmp_path)
    runner.cfg.loop.daily_claim_time = "3:10"
    runner.cfg.loop.rerun_since = at(28, 3, 5)
    runner.cfg.loop.continues = continues
    runner.wall_clock = lambda: at(28, 3, 15)
    jobs = []
    nav.run_daily = lambda chosen: jobs.append(tuple(chosen)) or []
    runner._claim_daily()
    assert len(jobs) == continues and runner._next_daily == at(29, 3, 10)


@pytest.mark.parametrize("case", ["max_plays", "off"])
def test_rerun_only_when_idle_forever(tmp_path, caplog, case):
    """限了局数（打完就结束）、没开「每天重跑前面的任务」：日期变更后照常打，不退出。"""
    with caplog.at_level("INFO", logger="ournotes_auto.runner"):
        runner, nav, starts, _ = rerun_idle(tmp_path, [], exhausted_at=(), since=RERUN_SINCE if case == "max_plays" else 0.0, max_plays=3)
    runner.wall_clock = lambda: RERUN_SINCE + 3 * 86400
    stats = runner.run()
    assert stats.plays == 3 and not stats.rerun and runner._rerun_at is None
    assert ("日期变更后不重跑前面的任务" in caplog.text) == (case == "max_plays")


# ---------------------------------------------------------------- 停止时打完当前这首（#115）


def _stoppable(method, stop):
    def call(*a, **kw):
        if stop.is_set():  # 真的导航在等画面时看到停止就抛错
            raise NavigationError("已停止")
        return method(*a, **kw)

    return call


def with_gate(runner):
    """接上 SongGate（开着「停止时打完当前这首」）；导航、演奏像真的一样，已停止时抛错。"""
    from ournotes_auto.songgate import SongGate

    nav, stop, play = runner.nav, runner.stop, runner.session.play
    for name in ("start_live", "retry_live", "read_result", "leave_result", "start_arena", "arena_ready", "read_arena_result"):
        if hasattr(nav, name):
            setattr(nav, name, _stoppable(getattr(nav, name), stop))

    def stoppable_play(chart, stop_=None, retry=False, rough_ok=False):
        if stop.is_set():
            raise InterruptedError("同步被中止")
        return play(chart, stop_, retry=retry, rough_ok=rough_ok)

    runner.session.play = stoppable_play
    gate = SongGate(stop)
    runner = Runner(runner.cfg, nav, runner.session, runner.client, runner.catalog, runner.store, stop, runner.source, gate=gate)
    return runner, gate


@pytest.mark.parametrize("where", ["start_live", "play", "read_result", "leave_result"])
def test_stop_outside_note_execution(tmp_path, where):
    """准备、同步、读成绩和离开结算时点停止都立即生效。已落盘的成绩不丢失。"""
    runner, nav, store = make(tmp_path)
    runner.cfg.loop.max_plays = 0
    runner, gate = with_gate(runner)
    target = runner.session if where == "play" else nav
    method = getattr(target, where)

    def requested(*a, **kw):
        assert not gate.request() and runner.stop.is_set()
        return method(*a, **kw)

    setattr(target, where, requested)
    stats = runner.run()
    assert runner.stop.is_set() and not gate.in_song
    assert stats.plays == len(store.history()) == int(where == "leave_result")
    assert stats.failures == 0 and "leave" not in nav.calls
    assert nav.calls.count("ensure:expert") == 1


@pytest.mark.parametrize("arena", [False, True])
def test_finish_at_last_note_does_not_enter_results(tmp_path, arena):
    runner, nav, store = make_arena(tmp_path) if arena else make(tmp_path)
    runner, gate = with_gate(runner)
    play = runner.session.play

    def requested(*args, **kwargs):
        with runner.session.gate.song():
            assert gate.request() and not runner.stop.is_set()
            return play(*args, **kwargs)

    runner.session.play = requested
    stats = runner.run()
    assert runner.stop.is_set() and not gate.in_song
    assert stats.plays == stats.failures == 0
    assert not {"result", "arena_result", "leave"}.intersection(nav.calls)
    assert not store.history() and not store.arena_history()


def test_stop_after_song_outside_song(tmp_path):
    """还没点 LIVE START（认歌、取谱面时）点停止：立即停止，这首不打。"""
    runner, nav, store = make(tmp_path)
    runner, gate = with_gate(runner)
    label = nav.selected_song

    def selected():
        assert gate.request() is False and runner.stop.is_set()  # 没在打歌：立即停止
        return label()

    nav.selected_song = selected
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == 0 and nav.calls == ["ensure:expert"]
    assert store.history() == []


def test_stop_after_song_then_hard_stop(tmp_path):
    """等这首打完时又被立即停止（等太久、关界面）：照常立即停止，不读结算，不算失败。"""
    runner, nav, store = make(tmp_path)
    runner, gate = with_gate(runner)

    def play(chart, stop=None, retry=False, rough_ok=False):
        with gate.song():
            assert gate.request() is True
            runner.stop.set()
            raise InterruptedError("演奏被中止")

    runner.session.play = play
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == 0 and not gate.in_song
    assert nav.calls == ["ensure:expert", "start:zero"]


def test_stop_after_song_error_in_song(tmp_path, caplog):
    """等待停止时演奏被中断，不执行重试，也不记录失败。"""
    runner, nav, store = make(tmp_path)
    runner, gate = with_gate(runner)

    def interrupted(*args, **kwargs):
        with gate.song():
            assert gate.request()
            raise PlayInterrupted("暂停")

    runner.session.play = interrupted
    stats = runner.run()
    assert runner.stop.is_set() and not gate.in_song
    assert stats.plays == stats.failures == 0 and "retry" not in nav.calls
    assert "这首歌没打完" in caplog.text


def test_stop_after_song_arena_matching(tmp_path):
    """激奏舞台还在匹配时点停止：对局没开始，立即停止。"""
    runner, nav, store = make_arena(tmp_path)
    runner, gate = with_gate(runner)
    start = nav.start_arena

    def matching(lb_short="zero"):
        assert gate.request() is False and runner.stop.is_set()
        return start(lb_short)

    nav.start_arena = matching
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == 0 and "ready" not in nav.calls
    assert store.arena_history() == []


@pytest.mark.parametrize("where", ["arena_ready", "read_arena_result", "leave_result"])
def test_arena_stop_outside_notes(tmp_path, where):
    """多人已匹配时也可停止。只有成绩和段位已写入时才算一局。"""
    runner, nav, store = make_arena(tmp_path)
    runner, gate = with_gate(runner)
    method = getattr(nav, where)

    def requested(*args, **kwargs):
        assert not gate.request() and runner.stop.is_set()
        return method(*args, **kwargs)

    setattr(nav, where, requested)
    stats = runner.run()
    assert stats.failures == 0 and "leave" not in nav.calls
    assert stats.plays == len(store.history()) == len(store.arena_history()) == int(where == "leave_result")


def test_stop_after_song_while_waiting_lb(tmp_path):
    """挂机等 LB 时点停止：没在打歌，立即停止。"""
    runner, nav, starts, _ = idle(tmp_path, [(1, 600)])
    runner, gate = with_gate(runner)

    def wait(timeout=None):
        runner.stop.waits.append(timeout)
        assert gate.request() is False
        return runner.stop.is_set()

    runner.stop.wait = wait
    stats = runner.run()
    assert stats.plays == 1 and stats.failures == 0 and len(starts) == 2 and len(runner.stop.waits) == 1


def test_stop_after_song_maintenance(tmp_path, monkeypatch):
    """挂机等这首打完时撞上维护：已经停了，不等开服、不重新登录，也不推送「开服后自动继续」。"""
    from ournotes_auto import notify
    from ournotes_auto.runner import ServerMaintenance

    pushed = []
    monkeypatch.setattr(notify, "push", lambda cfg, event, title, text, wait=True: pushed.append(event))
    runner, nav, starts, _ = idle(tmp_path, [], exhausted_at=())
    runner, gate = with_gate(runner)

    def read_result(expected_total=None):
        assert gate.request() is False
        raise ServerMaintenance("服务器维护中")

    nav.read_result = read_result
    nav.relogin = lambda: pytest.fail("已经停了，不该重新登录等开服")
    stats = runner.run()
    assert runner.stop.is_set() and stats.plays == 0 and stats.failures == 0 and len(starts) == 1
    assert pushed == [] and runner.stop.waits == []


def test_song_gate():
    """SongGate：打歌时收到停止请求等这首结束（出错也算）再停止，之后不再开始新的一首；
    没在打歌时立即停止；立即停止（没收到请求）不拦着开始，照旧由导航自己停。"""
    from ournotes_auto.songgate import SongGate

    stop = threading.Event()
    gate = SongGate(stop)
    with gate.song():
        assert gate.in_song
        assert gate.request() is True and not stop.is_set()
    assert stop.is_set() and not gate.in_song
    with pytest.raises(NavigationError):
        with gate.song():
            pytest.fail("收到停止请求后不该开始新的一首")
    assert not gate.in_song

    stop = threading.Event()
    gate = SongGate(stop)
    assert gate.request() is False and stop.is_set()

    stop = threading.Event()
    gate = SongGate(stop)
    with pytest.raises(ValueError):
        with gate.song():
            gate.request()
            raise ValueError
    assert stop.is_set() and not gate.in_song

    stop = threading.Event()
    gate = SongGate(stop)
    stop.set()
    with gate.song():
        assert gate.in_song
    assert not gate.in_song and not gate.pending


def test_song_gate_race():
    """停止请求正好在开始一首歌时到达（看过没收到请求、还没记下在打歌）：要么这首不开始，
    要么打完这首再停止；首批触控与停止请求由同一把锁决定顺序。"""
    from ournotes_auto.songgate import SongGate

    class Racy(SongGate):
        def __init__(self, stop):
            self.thread = None
            super().__init__(stop)

        @property
        def in_song(self):
            return self._in_song

        @in_song.setter
        def in_song(self, value):
            if value and self.thread is None:  # 正要记下在打歌时收到停止请求
                self.thread = threading.Thread(target=self.request)
                self.thread.start()
                self.thread.join(0.2)  # 有锁时请求等着锁；没锁的话请求在这里就做完了
            self._in_song = value

    stop = threading.Event()
    gate = Racy(stop)
    with gate.song():
        assert not stop.is_set()  # 开始了这首就打完再停
    gate.thread.join()
    assert stop.is_set() and not gate.in_song


# ---------------------------------------------------------------- 演奏画面不对劲：重启游戏


def test_no_first_note_once_retries(tmp_path):
    """到时限没看到首音符，第一次：照常暂停重试，不重启游戏。"""
    runner, nav, store = make(tmp_path, timeouts=1)
    runner.cfg.loop.max_plays = 1
    stats = runner.run()
    assert stats.plays == 1 and stats.failures == 0 and runner.session.retries == [False, True]
    assert nav.calls == ["ensure:expert", "start:zero", "retry", "result", "leave"]


def test_no_first_note_twice_restarts_game(tmp_path, caplog):
    """重试过还是连首音符都看不到：演奏画面不对劲，不再试、不等歌放完，重启游戏；这局算失败，下一局照常打。"""
    runner, nav, store = make(tmp_path, timeouts=2)
    runner.cfg.loop.max_plays = 1
    with caplog.at_level("WARNING", logger="ournotes_auto.runner"):
        stats = runner.run()
    assert stats.plays == 1 and stats.failures == 1 and runner.session.retries == [False, True, False]
    assert nav.calls == ["ensure:expert", "start:zero", "retry", "restart", "ensure:expert", "start:zero", "result", "leave"]
    assert "演奏画面不对劲，重启游戏" in caplog.text and "已重启游戏" in caplog.text
    assert len(store.history()) == 1 and "截图" not in caplog.text  # 假导航存不了截图：不影响流程


def test_abnormal_restart_keeps_screenshot(tmp_path, caplog):
    """重启游戏前把当时的画面留一张（事后好看是哪里不对劲），路径写进日志。"""
    runner, nav, store = make(tmp_path, timeouts=2)
    runner.cfg.loop.max_plays = 1
    shots = []
    nav.debug_shot = lambda name: shots.append(name) or "debug/nav/x_no_first_note.png"
    with caplog.at_level("WARNING", logger="ournotes_auto.runner"):
        runner.run()
    assert shots == ["no_first_note"] and "（截图 debug/nav/x_no_first_note.png）" in caplog.text


def test_abnormal_again_after_restart_stops(tmp_path, caplog):
    """重启游戏后下一局还是这样：再打只是白白消耗 LB，任务停下（只重启一次）。"""
    runner, nav, store = make(tmp_path, timeouts=99)
    runner.cfg.loop.max_plays = 0
    with caplog.at_level("ERROR", logger="ournotes_auto.runner"):
        stats = runner.run()
    assert stats.plays == 0 and stats.failures == 2 and nav.calls.count("restart") == 1
    assert nav.calls == ["ensure:expert", "start:zero", "retry", "restart", "ensure:expert", "start:zero", "retry"]
    assert "重启游戏后还是这样" in caplog.text and store.history() == []


def test_abnormal_restart_counts_anew_after_good_round(tmp_path):
    """重启后打成过一局，之后再遇到就重新算：还是先重启游戏，不直接停下。"""
    runner, nav, store = make(tmp_path, timeouts=2)
    runner.cfg.loop.max_plays = 2
    leave = nav.leave_result

    def again():
        leave()
        if nav.calls.count("leave") == 1:
            runner.session.timeouts = 2

    nav.leave_result = again
    stats = runner.run()
    assert stats.plays == 2 and stats.failures == 2 and nav.calls.count("restart") == 2


def test_no_first_note_without_restart_waits_out_song(tmp_path):
    """没法重启游戏：不再试第三次，这局放弃、等歌曲放完，和原来一样接着打。"""
    runner, nav, store = make(tmp_path, timeouts=2)
    runner.cfg.loop.max_plays = 0
    runner.cfg.loop.max_failures = 1
    nav.restart_game = lambda: nav.calls.append("restart") or False
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == 1
    assert nav.calls == ["ensure:expert", "start:zero", "retry", "restart", "result", "leave"]


def test_no_first_note_in_arena_never_restarts(tmp_path):
    """激奏舞台的对局退不出去：看不到首音符也不重启游戏，等这局结束。"""
    runner, nav, store = make_arena(tmp_path, max_plays=0, timeouts=99)
    runner.cfg.loop.max_failures = 2
    stats = runner.run()
    assert stats.failures == 2 and "restart" not in nav.calls and "retry" not in nav.calls
    assert nav.calls.count("arena_result") == 2


# ---------------------------------------------------------------- 「停止时打完当前这首」：这首打不成了就不再等


def test_stop_while_paused(tmp_path):
    gate = with_gate(make(tmp_path)[0])[1]
    hold = threading.Event()
    with gate.song(hold):
        hold.set()
        assert not gate.request() and gate.stop.is_set()


@pytest.mark.parametrize("kwargs", [{"fail": True}, {"timeouts": 99}])
def test_stop_before_retry_does_not_restart(tmp_path, kwargs):
    runner, nav, store = make(tmp_path, **kwargs)
    runner, gate = with_gate(runner)
    retry = nav.retry_live

    def requested():
        assert not gate.request() and runner.stop.is_set()
        retry()

    nav.retry_live = requested
    stats = runner.run()
    assert stats.plays == stats.failures == 0
    assert nav.calls == ["ensure:expert", "start:zero"]


def test_stop_request_after_abandon_is_immediate(tmp_path):
    """这局已经放弃、在等歌曲放完时才点停止：没有成绩可等，立即停止。"""
    runner, nav, store = make(tmp_path, fail=True)
    runner, gate = with_gate(runner)
    read = nav.read_result

    def requested(expected_total=None):
        assert gate.request() is False and runner.stop.is_set()
        return read(expected_total)

    nav.read_result = requested
    stats = runner.run()
    assert stats.plays == 0 and stats.failures == 0 and "leave" not in nav.calls
    assert nav.calls == ["ensure:expert", "start:zero", "retry", "retry"]


def test_stop_after_arena_sync_failure(tmp_path):
    runner, nav, store = make_arena(tmp_path, fail=True)
    runner, gate = with_gate(runner)
    read = nav.read_arena_result

    def requested(*a):
        assert not gate.request() and runner.stop.is_set()
        return read(*a)

    nav.read_arena_result = requested
    stats = runner.run()
    assert stats.plays == stats.failures == 0 and not store.arena_history()
    assert "leave" not in nav.calls


def test_idle_retries_unavailable_ads_while_waiting_lb(tmp_path):
    """挂机等 LB 时，到了再试广告的时间（今天的「看广告」没要到广告）也醒来去试，试完回乐队确认页接着等；没到时间不去。"""
    runner, nav, starts, statuses = idle(tmp_path, [(0, 1000), (3, None), (3, None)])
    start = at(3, 22, 25)
    runner.wall_clock = lambda: start + runner.stop.now
    due = [start + 300]

    def retry_ads(now):
        nav.calls.append("ads")
        due[0] = None  # 都要到了
        return []

    nav.ads_next = lambda now: due[0]
    nav.retry_ads = retry_ads
    stats = runner.run()
    assert stats.plays == 3 and stats.failures == 0
    assert runner.stop.waits == [300]  # 本该睡到 LB 恢复（1005s），先醒来再试广告
    waiting = ["ensure:expert", "lb", "ads", "ensure:expert", "lb", "lb_check"]
    expected = ["ensure:expert", "start", "next:random", "ensure:expert", "start", *waiting]
    calls = [c for c in nav.calls if c not in ("result", "leave", "clear_status")]
    assert calls[: len(expected)] == expected and nav.calls.count("ads") == 1


def test_idle_ad_retry_error_does_not_stop_idle(tmp_path):
    """再试广告时导航出错：记下来接着挂机；画面卡住照常停止。"""
    from ournotes_auto.runner import NavigationError, ScreenFrozen

    runner, nav, starts, statuses = idle(tmp_path, [(0, 1000), (3, None), (3, None)])
    start = at(3, 22, 25)
    runner.wall_clock = lambda: start + runner.stop.now
    due = [start]

    def broken(now):
        due[0] = None
        raise NavigationError("60s 内没能回到主界面")

    nav.ads_next = lambda now: due[0]
    nav.retry_ads = broken
    stats = runner.run()
    assert stats.plays == 3 and stats.failures == 0

    runner, nav, starts, statuses = idle(tmp_path / "frozen", [(0, 1000), (3, None), (3, None)])
    runner.wall_clock = lambda: start + runner.stop.now

    def frozen(now):
        raise ScreenFrozen("画面卡住了")

    nav.ads_next = lambda now: start
    nav.retry_ads = frozen
    stats = runner.run()
    assert stats.failures == 1 and stats.plays < 3


def test_non_idle_tasks_never_retry_ads(tmp_path):
    """不是挂机的任务（清体力、重复刷歌等）不看广告：存档里记着没要到的也不管。"""
    runner, nav, store = make(tmp_path, mode="random")
    runner.cfg.loop.max_plays = 2
    asked = []
    nav.ads_next = lambda now: asked.append(now) or 0.0
    nav.retry_ads = lambda now: asked.append("retry") or []
    stats = runner.run()
    assert stats.plays == 2 and asked == []
