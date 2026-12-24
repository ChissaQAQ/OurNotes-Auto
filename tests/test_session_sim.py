"""端到端模拟：虚拟游戏按主机时钟渲染第一个音符的下落画面，检查触控是否在判定时刻到达。"""

import threading
import time

import numpy as np
import pytest

from ournotes_auto.charts.model import Chart, NoteKind, PointNote, Span
from ournotes_auto.config import Config
from ournotes_auto.geometry import Geometry
from ournotes_auto.planner import Action
from ournotes_auto.player.clock import now, sleep_until
from ournotes_auto.player.session import PlaySession, TimedSource

W, H = 640, 360


class SimGame:
    """60fps 虚拟画面：乐曲在 song_start 开始，音符按指数逼近模型下落（时间常数 ``tau_s``）。"""

    def __init__(self, chart: Chart, song_start: float, fps=60, tau_s=0.835, capture_delay_s=0.004):
        self.geo = Geometry(W, H)
        self.chart = chart
        self.song_start = song_start
        self.frame_s = 1 / fps
        self.tau_s = tau_s
        self.delay = capture_delay_s
        self.next_frame = now()
        self.rng = np.random.default_rng(0)

    @property
    def size(self):
        return W, H

    def _y(self, dt_s):
        return self.geo.note_y(dt_s, self.tau_s)

    def grab(self):
        sleep_until(self.next_frame)
        t_display = self.next_frame
        self.next_frame += self.frame_s
        frame = np.full((H, W, 3), 30, np.uint8)
        song_t = t_display - self.song_start
        for n in self.chart.notes:
            dt = n.time_ms / 1000 - song_t
            if -0.05 < dt < self.tau_s * 3.5:
                y = self._y(dt)
                if y <= 0:
                    continue
                y0 = max(int(y - 0.04 * (y - self.geo.motion_horizon_y)), 0)
                for yy in range(y0, min(int(y), H)):
                    frame[yy, int(self.geo.x_at(n.span.left, yy)) : int(self.geo.x_at(n.span.right, yy))] = 245
        # 截图在显示之后 delay 秒才拿到
        sleep_until(t_display + self.delay)
        return frame, now()


class LogTouch:
    def __init__(self):
        self.downs = []
        self.released = False

    def down(self, finger, x, y):
        self.downs.append(now())

    def move(self, finger, x, y):
        pass

    def up(self, finger):
        pass

    def flush(self):
        pass

    def release_all(self):
        self.released = True


@pytest.mark.parametrize("tau_s", [0.5, 0.835])
def test_session_hits_first_notes_on_time(tau_s):
    notes = [PointNote(i, 3500 + i * 250, NoteKind.TAP, Span(4 * (i % 6), 4 * (i % 6) + 4)) for i in range(8)]
    chart = Chart(1, "expert", notes=notes)
    cfg = Config()
    cfg.play.sync.stable_frames = 10
    cfg.play.guard_lost_s = 0  # 虚拟画面上没有暂停按钮
    cfg.play.sync.min_start_delay_s = 0  # 虚拟画面上没有暂停按钮、歌曲马上开始
    song_start = now() + 0.3
    game = SimGame(chart, song_start, tau_s=tau_s)
    touch = LogTouch()
    outcome = PlaySession(cfg, game, touch).play(chart, stop=threading.Event())
    assert outcome.sync.ok, outcome.sync
    errs = [(t - (song_start + n.time_ms / 1000)) * 1000 for t, n in zip(touch.downs, notes)]
    # 误差 = 截图延迟（4ms，同步把显示时刻估计晚了）+ 前沿偏差（前沿比中心早到，估计提前）
    # 都是常量，由 offset_ms 吸收；这里只检查量级和一致性
    assert all(abs(e) < 15 for e in errs), errs
    assert max(errs) - min(errs) < 2.0, errs
    assert outcome.stalls == []


def test_covered_chart_keeps_touching_next_time(monkeypatch):
    """保底：这首歌演出挡住过暂停按钮（守卫误报过），之后再打这首时看不到也照常触控（#87）。"""
    from ournotes_auto.player import session as session_mod

    holds = []

    class FakeGuard:
        def __init__(self, *args, hold=True, **kwargs):
            holds.append(hold)
            self.hold, self.abort = threading.Event(), threading.Event()
            self.hidden, self.lost, self.life_zero, self.false_alarm = [], False, False, True

        def start(self, stop):
            return self.abort

        def stop(self):
            pass

    monkeypatch.setattr(session_mod, "PlayGuard", FakeGuard)
    notes = [PointNote(i, 3500 + i * 250, NoteKind.TAP, Span(4 * (i % 6), 4 * (i % 6) + 4)) for i in range(4)]
    chart = Chart(1, "expert", notes=notes)
    cfg = Config()
    cfg.play.sync.stable_frames = 10
    cfg.play.sync.min_start_delay_s = 0  # 虚拟画面上没有暂停按钮、歌曲马上开始
    session = PlaySession(cfg, SimGame(chart, now() + 0.3), LogTouch())
    assert session.guard_template is not None
    for _ in range(2):
        session.source = SimGame(chart, now() + 0.3)
        assert session.play(chart, stop=threading.Event()).sync.ok
    assert holds == [True, False]

    cfg.loop.arena = True  # 激奏舞台的演奏画面没有暂停按钮：不检查是否离开了演奏画面
    session = PlaySession(cfg, SimGame(chart, now() + 0.3), LogTouch())
    assert session.guard_template is None
    assert session.play(chart, stop=threading.Event()).sync.ok
    assert holds == [True, False]


def test_intro_check_only_on_first_start():
    """分辨开场演出（#102，见 player/sync.py）只在进歌时：重试后歌曲立即开始，激奏舞台的演奏画面没有暂停按钮；
    和演奏中检查是否离开演奏画面（guard_lost_s）无关。"""
    chart = Chart(1, "expert", notes=[PointNote(0, 3500, NoteKind.TAP, Span(4, 8))])
    cfg = Config()
    cfg.play.guard_lost_s = 0
    session = PlaySession(cfg, SimGame(chart, now()), LogTouch())
    assert session.guard_template is None
    assert session.prepare(chart)[1]._pause is not None
    assert session.prepare(chart, retry=True)[1]._pause is None
    cfg.loop.arena = True
    assert PlaySession(cfg, SimGame(chart, now()), LogTouch()).prepare(chart)[1]._pause is None


def test_timed_source_merges_queued_stalls():
    class Stalling:
        size = (4, 3)

        def __init__(self):
            self.lock = threading.Lock()
            self.delays = [0.0, 0.15, 0.0]

        def grab(self):
            with self.lock:  # 两个线程共用截图源，和 MuMuFrameSource 一样排队
                time.sleep(self.delays.pop(0))
                return np.zeros((3, 4, 3), np.uint8), now()

    src = TimedSource(Stalling())
    src.grab()
    threads = [threading.Thread(target=src.grab) for _ in range(2)]
    for t in threads:
        t.start()
        time.sleep(0.02)
    for t in threads:
        t.join()
    (stall,) = src.stalls()  # 第二个线程排队等的是同一次卡顿
    assert 0.15 <= stall[1] - stall[0] < 0.3


def test_life_zero_hints_bar_lines_once_when_unchecked(monkeypatch, caplog):
    """首音符占满轨道两侧、检查不了小节线的谱面生命值归零时，提示关掉游戏的「小节线显示」，每首只提示一次（#123）。"""
    from ournotes_auto.player import session as session_mod
    from ournotes_auto.player.guard import LifeDepleted

    class LifeZeroGuard:
        def __init__(self, *args, **kwargs):
            self.hold, self.abort = threading.Event(), threading.Event()
            self.hidden, self.lost, self.life_zero, self.false_alarm, self.zero_frame = [], False, True, False, None

        def start(self, stop):
            return self.abort

        def stop(self):
            pass

    monkeypatch.setattr(session_mod, "PlayGuard", LifeZeroGuard)
    wide = Chart(1, "expert", "潜在表明", notes=[PointNote(0, 3500, NoteKind.TAP, Span(0, 24))])
    narrow = Chart(2, "expert", notes=[PointNote(0, 3500, NoteKind.TAP, Span(4, 8))])
    cfg = Config()
    cfg.play.sync.stable_frames = 10
    cfg.play.sync.min_start_delay_s = 0  # 虚拟画面上没有暂停按钮、歌曲马上开始
    session = PlaySession(cfg, SimGame(wide, now() + 0.3), LogTouch())
    assert session.prepare(wide)[1].bar_unchecked
    assert not session.prepare(narrow)[1].bar_unchecked
    hints = []
    for _ in range(2):
        session.source = SimGame(wide, now() + 0.3)
        caplog.clear()
        with pytest.raises(LifeDepleted):
            session.play(wide, stop=threading.Event())
        hints.append([r.getMessage() for r in caplog.records if "小节线显示" in r.getMessage()])
    assert len(hints[0]) == 1 and hints[0][0].startswith("潜在表明 EXPERT 开头的音符占满轨道两侧"), hints
    assert hints[1] == []  # 同一首只提示一次

    cfg.play.sync.bar_line_ratio = 0  # 自己关掉了小节线检查：不算「检查不了」
    assert not PlaySession(cfg, SimGame(wide, now()), LogTouch()).prepare(wide)[1].bar_unchecked


@pytest.mark.parametrize("rough, rough_ok, plays", [(True, True, True), (False, True, False), (True, False, False)])
def test_rough_sync_plays_only_when_allowed(monkeypatch, rough, rough_ok, plays):
    """同步不可信只是因为残差偏大（rough）：激奏舞台（rough_ok）照常演奏，不放弃这一局（#130）；
    别的原因不可信（开始时刻不对、流速对不上），或者能重试的自由演出，照旧报同步失败。"""
    from ournotes_auto.player.session import SyncFailed
    from ournotes_auto.player.sync import NoteTracker, SyncResult

    notes = [PointNote(i, 1000 + i * 250, NoteKind.TAP, Span(4, 8)) for i in range(4)]
    chart = Chart(1, "expert", notes=notes)
    cfg = Config()
    cfg.play.guard_lost_s = 0
    t0 = now() + 0.1
    sync = SyncResult(t0 + 1.0, t0, [], -40.0, 0.835, 11.0, 1.0, 190.0, False, rough=rough)
    monkeypatch.setattr(NoteTracker, "wait", lambda self, source, stop=None: sync)
    touch = LogTouch()
    session = PlaySession(cfg, SimGame(chart, t0), touch)
    if plays:
        outcome = session.play(chart, stop=threading.Event(), rough_ok=rough_ok)
        assert outcome.sync is sync and len(touch.downs) == len(notes)
    else:
        with pytest.raises(SyncFailed):
            session.play(chart, stop=threading.Event(), rough_ok=rough_ok)
        assert touch.downs == []


def test_song_gate_only_covers_real_touch_batches(monkeypatch):
    from ournotes_auto.player.sync import NoteTracker, SyncResult
    from ournotes_auto.songgate import SongGate

    stop = threading.Event()
    gate = SongGate(stop)
    notes = [PointNote(i, 1000 + i * 120, NoteKind.TAP, Span(4, 8)) for i in range(3)]
    chart = Chart(1, "expert", notes=notes)
    cfg = Config()
    cfg.play.guard_lost_s = 0
    t0 = now() - 0.9

    def sync(*args):
        assert not gate.in_song
        return SyncResult(t0 + 1.0, t0, [], -40.0, 0.835, 1.0, 1.0, 100.0, True)

    class Touch(LogTouch):
        def down(self, finger, x, y):
            assert gate.in_song
            if not self.downs:
                assert gate.request()
            assert not stop.is_set()
            super().down(finger, x, y)

    monkeypatch.setattr(NoteTracker, "wait", sync)
    touch = Touch()
    session = PlaySession(cfg, SimGame(chart, t0), touch)
    session.gate = gate
    session.play(chart, stop=stop)
    assert len(touch.downs) == len(notes)
    assert not gate.in_song and stop.is_set()
