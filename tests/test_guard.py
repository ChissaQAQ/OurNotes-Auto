"""PlayGuard：认出演奏画面右上角的暂停按钮；看不到一段时间就先不发送触控，再久就结束这一局。"""

import threading
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from ournotes_auto.player import guard as guard_mod
from ournotes_auto.player.guard import PlayGuard, load_template

FIXTURES = Path(__file__).parent / "fixtures" / "play"
TEMPLATE = load_template()


def corner_frame(name: str, size=(1280, 720)) -> np.ndarray:
    """把右上角 160x100 的截图贴到黑底 1280x720 画面上，再缩放到 ``size``。"""
    corner = cv2.imdecode(np.fromfile(FIXTURES / f"{name}_corner.png", np.uint8), cv2.IMREAD_COLOR)
    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[0:100, 1120:1280] = corner
    return frame if size == (1280, 720) else cv2.resize(frame, size, interpolation=cv2.INTER_AREA)


def test_template_ships():
    assert TEMPLATE is not None and TEMPLATE.shape == (44, 44, 3)


@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080), (960, 540)])
def test_visible_only_on_play_screen(size):
    g = PlayGuard(None, TEMPLATE)
    assert g.visible(corner_frame("play", size))
    assert not g.visible(corner_frame("pause", size))  # 暂停菜单下按钮变暗模糊
    assert not g.visible(corner_frame("band", size))
    assert not g.visible(np.zeros((size[1], size[0], 3), np.uint8))


@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080), (960, 540)])
def test_visible_behind_skill_cutin(size):
    """角色技能的立绘从暂停按钮后面滑过（亮黄色背景）：按钮还在，照样认得出（#81 #87）。"""
    assert guard_mod.pause_score(corner_frame("cutin", size), TEMPLATE) > 0.95
    assert guard_mod.pause_score(corner_frame("pause", size), TEMPLATE) < 0.75


def test_pause_visible_matches_guard():
    """导航重试前用同一个函数确认还在演奏画面。"""
    assert guard_mod.pause_visible(corner_frame("play"), TEMPLATE)
    assert not guard_mod.pause_visible(corner_frame("pause"), TEMPLATE)


class Screens:
    """按顺序返回画面：前 ``play_n`` 次是演奏画面，之后是暂停菜单。"""

    def __init__(self, play_n: int):
        self.play_n = play_n
        self.grabs = 0

    def grab(self):
        self.grabs += 1
        return corner_frame("play" if self.grabs <= self.play_n else "pause"), 0.0


def test_lost_sets_abort():
    src = Screens(play_n=2)
    g = PlayGuard(src, TEMPLATE, lost_s=0.1, interval_s=0.02, abort_s=0.3)
    abort = g.start()
    assert g.hold.wait(2.0) and not abort.is_set()  # 先不发送触控
    assert abort.wait(2.0)
    g.stop()
    assert g.lost and src.grabs >= 3
    assert len(g.hidden) == 1 and g.hidden[0].end is None and g.hidden[0].score < guard_mod.MATCH_THRESHOLD


def test_hidden_then_back_resumes():
    """演出中途暂停按钮消失几秒、歌照常在放（#82）：先不发送触控，又看到了接着打。"""

    class Gap:
        def __init__(self):
            self.grabs = 0

        def grab(self):
            self.grabs += 1
            return corner_frame("band" if 3 <= self.grabs <= 12 else "play"), 0.0

    src = Gap()
    g = PlayGuard(src, TEMPLATE, lost_s=0.05, interval_s=0.02, abort_s=5.0)
    abort = g.start()
    assert g.hold.wait(2.0)
    deadline = time.monotonic() + 2.0
    while g.hold.is_set() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not g.hold.is_set() and not abort.is_set()
    g.stop()
    assert not g.lost
    assert len(g.hidden) == 1 and g.hidden[0].end is not None and g.hidden[0].frame.shape == (720, 1280, 3)
    assert g.false_alarm and g.hidden[0].held


class Frames:
    """按 ``plan`` 依次返回画面（名字见 :func:`corner_frame`），用完了一直返回最后一个。"""

    def __init__(self, plan: list[str]):
        self.plan = plan
        self.grabs = 0

    def grab(self):
        self.grabs += 1
        return corner_frame(self.plan[min(self.grabs, len(self.plan)) - 1]), 0.0


def run_until_done(g: PlayGuard, timeout=2.0) -> list[bool]:
    """跑到守卫自己结束或超时，返回期间每次看到的 hold 状态。"""
    abort = g.start()
    holds = []
    deadline = time.monotonic() + timeout
    while not abort.is_set() and time.monotonic() < deadline:
        holds.append(g.hold.is_set())
        time.sleep(0.005)
    g.stop()
    return holds


def test_never_seen_does_not_stop():
    """保底：这一局一直认不出暂停按钮（游戏改了按钮样子等），不暂停触控、不结束，等于不检查。"""
    g = PlayGuard(Frames(["band"]), TEMPLATE, lost_s=0.05, interval_s=0.02, abort_s=0.2)
    holds = run_until_done(g, timeout=0.6)
    assert not any(holds) and not g.lost and not g.abort.is_set() and not g.hidden and not g.armed


def test_after_false_alarm_keeps_touching():
    """保底：看不到又自己回来了（演出挡住了），这一局之后再看不到也照常触控；太久看不到照样结束。"""
    plan = ["play"] * 2 + ["band"] * 8 + ["play"] * 3 + ["pause"]
    g = PlayGuard(Frames(plan), TEMPLATE, lost_s=0.05, interval_s=0.02, abort_s=0.3)
    holds = run_until_done(g)
    assert g.lost and g.false_alarm
    assert [h.held for h in g.hidden] == [True, False]
    assert not holds[-1]  # 第二次看不到时没暂停触控


def test_hold_off_for_covered_chart():
    """``hold=False``（这首歌之前误报过）：看不到时照常触控，太久看不到照样结束。"""
    g = PlayGuard(Frames(["play", "pause"]), TEMPLATE, lost_s=0.05, interval_s=0.02, abort_s=0.2, hold=False)
    holds = run_until_done(g)
    assert g.lost and not any(holds) and [h.held for h in g.hidden] == [False]


def test_play_screen_keeps_going_and_forwards_stop():
    src = Screens(play_n=10**6)
    stop = threading.Event()
    g = PlayGuard(src, TEMPLATE, lost_s=0.1, interval_s=0.02)
    abort = g.start(stop)
    time.sleep(0.3)
    assert not abort.is_set()
    stop.set()
    assert abort.wait(1.0)
    g.stop()
    assert not g.lost


@pytest.mark.parametrize("manual", [True, False])
def test_capture_stall_does_not_block_stop(manual):
    entered, release, stop = threading.Event(), threading.Event(), threading.Event()

    class Blocked:
        def grab(self):
            entered.set()
            release.wait(3)
            return None, 0

    g = PlayGuard(Blocked(), TEMPLATE, lost_s=0.05, interval_s=0.01, abort_s=0.25)
    abort = g.start(stop)
    try:
        assert entered.wait(1)
        if manual:
            stop.set()
            assert abort.is_set()
        else:
            assert abort.wait(1) and g.lost and g.hold.is_set() and not stop.is_set()
        g.stop()
        assert g._thread.is_alive()
    finally:
        release.set()
        g.stop()


def test_grab_error_holds_and_forwards_stop():
    class Broken:
        def grab(self):
            raise OSError("capture failed")

    stop = threading.Event()
    g = PlayGuard(Broken(), TEMPLATE, lost_s=0.05, interval_s=0.02)
    abort = g.start(stop)
    time.sleep(0.2)
    assert not abort.is_set() and g.hold.is_set()
    stop.set()
    assert abort.wait(1.0)
    g.stop()
    assert not g.lost


def test_missing_template(tmp_path):
    assert load_template(tmp_path / "none.png") is None
    assert guard_mod.TEMPLATE_PATH.is_file()


def life_frame(life: int, size=(1280, 720)) -> np.ndarray:
    """把右上角 280x64 的演奏画面截图（生命值 ``life``）贴到黑底 1280x720 画面上，再缩放到 ``size``。"""
    crop = cv2.imdecode(np.fromfile(FIXTURES / f"life_{life}.png", np.uint8), cv2.IMREAD_COLOR)
    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[0:64, 1000:1280] = crop
    return frame if size == (1280, 720) else cv2.resize(frame, size, interpolation=cv2.INTER_AREA)


@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080), (960, 540)])
def test_life_fill(size):
    """生命值条亮着的长度和生命值成正比（1000 为满，超过 1000 叠青色，300 以下变红）。"""
    fills = {life: guard_mod.life_fill(life_frame(life, size)) for life in (1400, 1000, 700, 442, 300, 0)}
    assert fills[1400] > 0.97 and fills[1000] > 0.97
    for life in (700, 442, 300):
        assert fills[life] == pytest.approx(life / 1000, abs=0.08)
    assert fills[0] < guard_mod.LIFE_EMPTY
    assert guard_mod.pause_visible(life_frame(0, size), TEMPLATE)  # 生命值归零也还在演奏画面上


class Lives:
    """按顺序返回演奏画面：前 ``alive_n`` 次生命值依次是 ``lives``（不够的用最后一个），之后归零。"""

    def __init__(self, alive_n: int, lives=(700, 300)):
        self.alive_n = alive_n
        self.lives = lives
        self.grabs = 0

    def grab(self):
        self.grabs += 1
        life = self.lives[min(self.grabs, len(self.lives)) - 1] if self.grabs <= self.alive_n else 0
        return life_frame(life), 0.0


def test_life_zero_sets_abort():
    src = Lives(alive_n=2)
    g = PlayGuard(src, TEMPLATE, lost_s=0.1, interval_s=0.02, life_zero_s=0.1)
    abort = g.start()
    assert abort.wait(2.0)
    g.stop()
    assert g.life_zero and not g.lost and src.grabs >= 4


def test_life_sudden_empty_is_not_zero():
    """生命值条从满的一下子变成「空的」不是归零（演出效果把右上角压暗了，#60）。"""

    class Dimmed(Lives):
        def grab(self):
            if self.grabs < self.alive_n:
                return super().grab()
            self.grabs += 1
            return (life_frame(1000) * 0.3).astype(np.uint8), 0.0

    assert guard_mod.pause_visible((life_frame(1000) * 0.3).astype(np.uint8), TEMPLATE)
    assert guard_mod.life_fill((life_frame(1000) * 0.3).astype(np.uint8)) < guard_mod.LIFE_EMPTY
    for src in (Dimmed(alive_n=2, lives=(1000,)), Lives(alive_n=2, lives=(1000, 700))):
        g = PlayGuard(src, TEMPLATE, lost_s=0.1, interval_s=0.02, life_zero_s=0.05)
        abort = g.start()
        time.sleep(0.3)
        assert not abort.is_set()
        g.stop()
        assert not g.life_zero and not g.lost


def test_life_zero_check_off_by_default():
    g = PlayGuard(Lives(alive_n=0), TEMPLATE, lost_s=0.1, interval_s=0.02)
    abort = g.start()
    time.sleep(0.3)
    assert not abort.is_set()
    g.stop()
    assert not g.life_zero


def test_life_already_zero_after_retry():
    """生命值归零后重试，游戏不恢复生命值，一开始就是 0：这一局不看生命值，照常打。"""
    g = PlayGuard(Lives(alive_n=0), TEMPLATE, lost_s=0.1, interval_s=0.02, life_zero_s=0.05)
    abort = g.start()
    time.sleep(0.3)
    assert not abort.is_set()
    g.stop()
    assert not g.life_zero and not g.lost


def test_life_not_checked_off_play_screen():
    """看不到演奏画面时不看生命值（那个位置可能是别的东西），按看不到演奏画面处理。"""

    class Paused(Lives):
        def grab(self):
            frame, t = super().grab()
            return (frame if self.grabs <= self.alive_n else corner_frame("pause")), t

    g = PlayGuard(Paused(alive_n=2), TEMPLATE, lost_s=0.1, interval_s=0.02, life_zero_s=0.01, abort_s=0.2)
    abort = g.start()
    assert abort.wait(2.0)
    g.stop()
    assert g.lost and not g.life_zero
