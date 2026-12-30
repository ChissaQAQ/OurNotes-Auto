"""GameNavigator：用画面 OCR 夹具模拟游戏的状态机测试 + 真实 OCR 读取结算页截图。"""

import dataclasses
import json
import math
import re
import threading
from concurrent.futures import Future
from pathlib import Path

import cv2
import numpy as np
import pytest

from ournotes_auto import sources
from ournotes_auto.config import Config
from ournotes_auto.nav import navigator
from ournotes_auto.nav.arena import ARENA_OPTIONS_TAP_S, ARENA_OPTIONS_WAIT_S
from ournotes_auto.nav.jacket import JacketMatcher
from ournotes_auto.nav.lang import localize
from ournotes_auto.nav.navigator import GameNavigator
from ournotes_auto.nav.screens import (
    ARENA_AP_ROI,
    ARENA_JACKET_ROI,
    ARENA_TIER_ROI,
    CLEAR_MARK_ROI,
    CP_RADIO,
    LB_ALL_CHECK,
    RESULT_ROW_Y,
    SKIP_ALL_CHECK,
    SELECT_TITLE_ROI,
    LbDrink,
    Screen,
    arena_rank_change,
    classify,
    in_roi,
)
from ournotes_auto.nav.song_select import BTN_DIFFICULTY
from ournotes_auto.records import RecordStore, game_day
from ournotes_auto.result_reader import OcrItem
from ournotes_auto.runner import (
    ArenaMaintenance,
    ArenaMissed,
    ArenaNoMatch,
    CpExhausted,
    GameDateChanged,
    GameUpdateRequired,
    LbExhausted,
    LiveNotStarted,
    NavigationError,
    ScreenFrozen,
    ServerMaintenance,
    UnexpectedSkip,
)
from test_jacket import jacket

FIXTURES = Path(__file__).parent / "fixtures"
MODEL_DIR = Path("resource") / "model" / "ocr"


def load_items(name: str) -> list[OcrItem]:
    data = json.loads((FIXTURES / "screens" / f"{name}.json").read_text(encoding="utf-8"))
    return [OcrItem(x, y, w, h, localize(text)) for x, y, w, h, text in data]


def make_nav(source, touch, ocr, arena: bool = False) -> GameNavigator:
    cfg = Config()
    cfg.game.difficulty = "expert"
    cfg.loop.arena = arena
    nav = GameNavigator(cfg, source, touch, ocr, settle_s=0)
    nav._sleep = lambda s: None
    return nav


# ---------------------------------------------------------------- 状态机（假 OCR）

# 画面 -> [(点击位置, 下一个画面)]，点击落在 40px 内即触发
TRANSITIONS = {
    "song_select": [((1198, 555), "song_select"), ((1164, 660), "band_confirm"), ((966, 660), "song_select")],
    "band_confirm": [((1140, 648), "live_options"), ((56, 38), "song_select"), ((920, 665), "lb_setting")],
    "lb_setting": [((640, 658), "band_confirm")],
    "lb_recover": [((498, 663), "band_confirm")],
    "pause": [((356, 579), "abort_confirm")],
    "abort_confirm": [((781, 572), "band_confirm")],
    "live_options": [((782, 611), "loading"), ((499, 611), "band_confirm")],
    "live_clear": [((640, 650), "achievement")],
    "achievement": [((640, 652), "result")],
    "grade_up": [((641, 660), "reward_claimed")],
    "reward_claimed": [((641, 660), "result")],
    "result": [((1212, 396), "result_timing"), ((1090, 660), "result_reward")],
    "result_timing": [((1212, 396), "result"), ((1090, 660), "result_reward")],
    "result_reward": [((1090, 660), "result_exp")],
    "bond_up": [((640, 660), "bond_story_unlock")],
    "bond_story_unlock": [((640, 570), "result_exp")],
    "result_exp": [((1104, 660), "song_select")],
    # 活动期间：羁绊页只有「下一步」→ 活动故事解锁 → 活动pt达成奖励 → 活动结算页
    "result_exp_next": [((1105, 660), "event_story_unlock")],
    "event_story_unlock": [((640, 569), "event_pt_reward")],
    "event_pt_reward": [((640, 658), "result_event")],
    "result_event": [((1074, 658), "song_select")],
    # 日期变更 → 重新登录
    "date_change": [((640, 572), "title")],
    "title": [((950, 585), "login_bonus")],
    "login_bonus": [((640, 650), "reward")],
    "reward": [((641, 658), "notice")],
    "notice": [((640, 654), "home")],
    "home": [((1081, 650), "live_top")],
    "live_top": [((872, 350), "song_select")],
    "new_song": [((640, 627), "home")],
    "band_rank_up": [((640, 660), "result_exp")],
    "daily_pass_pt": [((640, 546), "home")],  # 当作没见过、只有 OK 的弹窗
    "birthday": [((1213, 36), "home")],  # 右上角「跳过」
    "arena_result": [((640, 660), "result")],  # 激奏舞台结果弹窗（后面的排名页略过）
    "arena_maintenance": [((640, 651), "home")],
    "arena_tier_up": [((640, 600), "arena_tier_reward")],  # 升到新段位：点上面的乐队标志没反应
    "arena_tier_reward": [((640, 658), "home")],
}

TOTALS = {"perfect": 340, "great": 2, "good": 0, "bad": 0, "miss": 0}
TIMING = {"perfect": (300, 38), "great": (1, 1), "good": (0, 0), "bad": (0, 0), "miss": (0, 0)}


class FakeGame:
    """同时充当截图源、触控和 OCR：截图就是画面名。"""

    size = (1920, 1080)

    def __init__(self, state: str):
        self.state = state
        self.taps: list[tuple[str, tuple[int, int]]] = []

    def grab(self):
        return self.state, 0.0

    def tap(self, x, y):
        p = (x * 1280 / self.size[0], y * 720 / self.size[1])
        self.taps.append((self.state, p))
        for target, nxt in TRANSITIONS.get(self.state, []):
            if math.dist(p, target) < 40:
                self.state = nxt
                return

    def read(self, frame, roi=None):
        return load_items(frame)

    def read_text(self, frame, roi):
        x, y, w, h = roi
        if frame == "band_confirm":
            return "24"  # 难度等级
        if y < 300:
            return "1234567"  # 分数
        if x > 1100:
            return "342"  # 最大连击
        row = min(RESULT_ROW_Y, key=lambda j: abs(RESULT_ROW_Y[j] - (y + h / 2)))
        if frame == "result":
            return str(TOTALS[row])
        assert frame == "result_timing"
        return str(TIMING[row][0 if x < 912 else 1])


def test_band_confirm_and_start_live():
    game = FakeGame("song_select")
    nav = make_nav(game, game, game)
    nav.ensure_band_confirm()
    assert game.state == "band_confirm"
    # 先选难度再确定
    assert [s for s, _ in game.taps] == ["song_select", "song_select"]
    assert math.dist(game.taps[0][1], (1198, 555)) < 5
    assert nav.selected_song()[:3] == ("迷星叫", "expert", 24)
    nav.start_live()
    assert game.state == "loading"


@pytest.mark.parametrize("origin", ["band_confirm", "live_options"])
def test_start_live_closes_unexpected_skip_before_sync(monkeypatch, origin):
    game = FakeGame("band_confirm")
    nav = make_nav(game, game, game)
    target = (1140, 648) if origin == "band_confirm" else (782, 611)
    monkeypatch.setitem(TRANSITIONS, origin, [(target, "skip_confirm")])
    monkeypatch.setitem(TRANSITIONS, "skip_confirm", [((497, 657), "band_confirm")])
    started = []
    nav._lb_started = lambda: started.append(True)
    with pytest.raises(UnexpectedSkip):
        nav.start_live()
    assert game.state == "band_confirm" and not started
    assert tapped(game, (497, 657)) == ["skip_confirm"]
    assert not tapped(game, (781, 657), radius=15)


@pytest.mark.parametrize("method", ["retry_live", "read_result", "ensure_band_confirm"])
def test_skip_popup_outside_skip_live_only_closes(monkeypatch, method):
    game = FakeGame("skip_confirm")
    nav = make_nav(game, game, game)
    nav.cfg.loop.use_skip = True  # 旧弹窗也不能绕过 skip_live 的次数和 LB 检查
    now = fake_clock(monkeypatch, nav)
    monkeypatch.setitem(TRANSITIONS, "skip_confirm", [((497, 657), "band_confirm")])
    if method == "ensure_band_confirm":
        nav.ensure_band_confirm()
    else:
        with pytest.raises(UnexpectedSkip):
            getattr(nav, method)()
    assert game.state == "band_confirm" and len(game.taps) == 1
    assert now[0] < 1003


@pytest.mark.parametrize("state", ["home", "live_top", "live_options", "lb_setting", "lb_recover"])
def test_no_result_wait_in_pre_play_menus(monkeypatch, state):
    game = FakeGame(state)
    nav = make_nav(game, game, game)
    now = fake_clock(monkeypatch, nav)
    with pytest.raises(LiveNotStarted):
        nav.read_result()
    assert now[0] == 1000 and not game.taps


def test_slow_live_start_waits_for_options_without_double_tap(monkeypatch):
    game = FakeGame("band_confirm")
    nav = make_nav(game, game, game)
    now = fake_clock(monkeypatch, nav)
    monkeypatch.setitem(TRANSITIONS, "band_confirm", [])
    monkeypatch.setitem(TRANSITIONS, "live_options", [])

    def grab():
        game.state = "band_confirm" if now[0] < 1005 else "live_options" if now[0] < 1008 else "loading"
        return game.state, 0.0

    game.grab = grab
    nav.start_live()
    assert [s for s, _ in game.taps] == ["band_confirm", "live_options"]
    assert game.state == "loading"


@pytest.mark.parametrize("after", ["loading", "band_confirm", "skip_confirm"])
def test_live_options_fade_reveals_band_before_loading(monkeypatch, after):
    """点演出后短暂露出乐队确认页，不能立刻当成开局失败，也不能重复点击。"""
    game = FakeGame("band_confirm")
    nav = make_nav(game, game, game)
    now = fake_clock(monkeypatch, nav)
    monkeypatch.setitem(TRANSITIONS, "live_options", [((782, 611), "band_confirm")])
    monkeypatch.setitem(TRANSITIONS, "skip_confirm", [((497, 657), "band_confirm")])

    def grab():
        if len(game.taps) == 2 and now[0] >= 1002:
            game.state = after
        return game.state, 0.0

    game.grab = grab
    if after == "loading":
        nav.start_live()
        assert game.state == "loading" and now[0] < 1004
    elif after == "skip_confirm":
        with pytest.raises(UnexpectedSkip):
            nav.start_live()
        assert tapped(game, (497, 657)) == ["skip_confirm"]
    else:
        with pytest.raises(LiveNotStarted):
            nav.start_live()
        assert 1006 <= now[0] < 1010
    assert [s for s, _ in game.taps if s != "skip_confirm"] == ["band_confirm", "live_options"]


def test_skip_dialog_fades_in_after_unreadable_frame(monkeypatch):
    game = FakeGame("band_confirm")
    nav = make_nav(game, game, game)
    fake_clock(monkeypatch, nav)
    monkeypatch.setitem(TRANSITIONS, "live_options", [((782, 611), "fading")])
    monkeypatch.setitem(TRANSITIONS, "skip_confirm", [((497, 657), "band_confirm")])

    def read(frame, roi=None):
        if frame == "fading":
            game.state = "skip_confirm"
            return []
        return load_items(frame)

    game.read = read
    with pytest.raises(UnexpectedSkip):
        nav.start_live()
    assert game.state == "band_confirm" and game.taps[-1][0] == "skip_confirm"


def test_live_options_still_present_does_not_start_sync(monkeypatch):
    game = FakeGame("band_confirm")
    nav = make_nav(game, game, game)
    now = fake_clock(monkeypatch, nav)
    monkeypatch.setitem(TRANSITIONS, "live_options", [])
    with pytest.raises(LiveNotStarted):
        nav.start_live()
    assert [s for s, _ in game.taps] == ["band_confirm", "live_options"]
    assert now[0] < 1010


def test_slow_entry_taps_throttled_per_screen(monkeypatch):
    game = FakeGame("home")
    nav = make_nav(game, game, game)
    now = fake_clock(monkeypatch, nav)
    for state in ("home", "live_top", "skip_confirm"):
        game.state = state
        monkeypatch.setitem(TRANSITIONS, state, [])
        for dt in (0, 1, 1, 1.5):
            now[0] += dt
            nav._common_step(*nav.look())
        assert sum(name == state for name, _ in game.taps) == 2


def test_natural_menu_offsets_stay_inside_recognized_target():
    from ournotes_auto.nav.screens import Screen, center

    game = FakeGame("song_select")
    nav = make_nav(game, game, game)
    nav.cfg.play.humanize.enabled = True
    nav.look()
    target = nav._items[0]
    point = center(target)
    waits = []
    nav._sleep = waits.append
    for _ in range(20):
        nav.tap(point)
    points = [p for _, p in game.taps]
    assert len(set(points)) > 5
    assert all(target.x <= x <= target.x + target.w and target.y <= y <= target.y + target.h for x, y in points)
    assert all(0.12 <= s <= 0.4 for s in waits)
    assert len(waits) == 20
    nav.last_screen = Screen.LIVE_OPTIONS
    waits.clear()
    nav.tap((0, 0))
    assert not waits and game.taps[-1][1] == (0, 0)


def test_natural_result_dwell_and_stopping():
    game = FakeGame("result_timing")
    nav = make_nav(game, game, game)
    nav.cfg.play.humanize.enabled = True
    waits = []
    nav._sleep = waits.append
    nav.leave_result()
    assert 1 <= waits[0] <= 2.5
    assert game.state == "song_select"
    nav.stop.set()
    nav._sleep = GameNavigator._sleep.__get__(nav)
    with pytest.raises(NavigationError, match="已停止"):
        nav.leave_result()


def test_stop_during_arena_ranking_ocr_no_next_tap():
    game = FakeGame("arena_ranking")
    nav = make_nav(game, game, game, arena=True)
    read = game.read

    def request_stop(*args):
        items = read(*args)
        nav.stop.set()
        return items

    game.read = request_stop
    with pytest.raises(NavigationError, match="已停止"):
        nav.read_arena_result()
    assert not game.taps


def test_stop_during_result_cell_no_remaining_ocr_or_taps():
    game = FakeGame("result")
    nav = make_nav(game, game, game)
    reads = []

    def stop_on_read(frame, roi):
        reads.append(roi)
        nav.stop.set()
        return "1"

    game.read_text = stop_on_read
    with pytest.raises(NavigationError, match="已停止"):
        nav.read_result()
    assert len(reads) == 1 and not game.taps


def test_stop_during_result_batch_no_fallback_or_taps():
    game = FakeGame("result")
    nav = make_nav(game, game, game)

    def stop_on_batch(*args, **kwargs):
        nav.stop.set()
        return None

    game.read_regions = stop_on_batch
    game.read_text = lambda *args: pytest.fail("停止后不应逐格重试")
    with pytest.raises(NavigationError, match="已停止"):
        nav.read_result(expected_total=342)
    assert not game.taps


@pytest.mark.parametrize("problem", ["none", "missing", "wrong_total", "perfect", "great", "miss", "unknown_total"])
def test_result_batch_verifies_both_tables_and_falls_back_on_same_frame(problem):
    game = FakeGame("result")
    nav = make_nav(game, game, game)
    singles = []
    batches = []
    single = game.read_text

    def read_one(frame, roi):
        if roi[1] > 300 and roi[0] < 1100:
            singles.append(frame)
        return single(frame, roi)

    def batch(frame, rois, digit_columns):
        batches.append((frame, digit_columns))
        if problem == "missing":
            return None
        values = [single(frame, roi) for roi in rois]
        if problem == "wrong_total" and frame == "result":
            values[0] = "34"
        if frame == "result_timing" and problem in TIMING:
            values[2 * list(TIMING).index(problem)] = "999"
        return [OcrItem(*roi, v) for roi, v in zip(rois, values)]

    game.read_regions = batch
    game.read_text = read_one
    rc = nav.read_result(expected_total=None if problem == "unknown_total" else 342)
    assert rc.counts == TOTALS
    assert rc.fast == {j: v[0] for j, v in TIMING.items()}
    assert rc.slow == {j: v[1] for j, v in TIMING.items()}
    assert singles.count("result") == (10 if problem in ("wrong_total", "missing", "unknown_total") else 0)
    assert singles.count("result_timing") == (20 if problem in ("missing", "perfect", "great", "miss") else 0)
    assert batches.count(("result", 1)) == (0 if problem == "unknown_total" else 2)
    assert batches.count(("result_timing", 2)) == 2
    assert len(game.taps) == 1


def test_result_batch_still_waits_for_two_equal_frames():
    game = FakeGame("result")
    nav = make_nav(game, game, game)
    totals = iter(([342, 0, 0, 0, 0], [340, 2, 0, 0, 0], [340, 2, 0, 0, 0]))
    frames = []

    def batch(frame, rois, digit_columns):
        frames.append(frame)
        values = next(totals) if digit_columns == 1 else [game.read_text(frame, roi) for roi in rois]
        return [OcrItem(*roi, str(v)) for roi, v in zip(rois, values)]

    game.read_regions = batch
    assert nav.read_result(expected_total=342).counts == TOTALS
    assert frames == ["result"] * 3 + ["result_timing"] * 2
    assert len(game.taps) == 1


def test_read_result_and_leave():
    game = FakeGame("live_clear")
    nav = make_nav(game, game, game)
    rc = nav.read_result()
    assert rc.counts == TOTALS
    assert rc.fast == {j: v[0] for j, v in TIMING.items()}
    assert rc.slow == {j: v[1] for j, v in TIMING.items()}
    assert rc.combo == 342
    assert rc.score == 1234567
    assert game.state == "result_timing"  # ⇄ 只点了一次
    nav.leave_result()
    assert game.state == "song_select"


@pytest.mark.parametrize("delay", [0, 0.8])
def test_timing_toggle_waits_for_fast_without_toggling_back(monkeypatch, delay):
    """快设备提前读，慢设备第二次确认表头；两种情况都只点一次，取两帧一致的数字。"""
    now = [0.0]
    monkeypatch.setattr(navigator.time, "monotonic", lambda: now[0])

    def sleep(s):
        now[0] += s

    class DelayedTiming(FakeGame):
        switched = None
        reads = 0

        def tap(self, x, y):
            super().tap(x, y)
            self.switched = now[0]

        def grab(self):
            if self.switched is not None:
                if now[0] - self.switched < delay:
                    return "result", 0.0
                self.reads += 1
            return super().grab()

    game = DelayedTiming("result")
    nav = make_nav(game, game, game)
    nav._sleep = sleep
    rc = nav.read_result()
    assert len(game.taps) == 1 and game.reads >= 2
    assert rc.fast == {j: v[0] for j, v in TIMING.items()}
    assert now[0] - game.switched == pytest.approx((1.2 if delay else 0.35) + 0.4)


class ArenaResultGame(FakeGame):
    """激奏舞台结果弹窗；``drop_total`` 时检测漏掉了加减后的段位分（一位数），只有直接识别那一块读得出。"""

    def __init__(self, drop_total: bool):
        super().__init__("arena_result")
        self.drop_total = drop_total

    def read(self, frame, roi=None):
        items = load_items(frame)
        return [it for it in items if it.text != "72"] if frame == "arena_result" and self.drop_total else items

    def read_text(self, frame, roi):
        if frame == "arena_result":
            assert roi == ARENA_AP_ROI
            return "8"
        return super().read_text(frame, roi)


@pytest.mark.parametrize("drop_total, total", [(True, 8), (False, 72)])
def test_read_arena_result_one_digit_total(drop_total, total):
    """刚开始打的乐队段位分只有一位数，检测不到：直接识别结果弹窗上那一块；检测得到时用检测的。"""
    game = ArenaResultGame(drop_total)
    nav = make_nav(game, game, game)
    out = nav.read_arena_result()
    assert (out.placement, out.ap_gain, out.ap_total) == (2, 25, total)
    assert out.counts.counts == TOTALS


class ForeignArenaGame(ArenaResultGame):
    """还没适配激奏舞台的语言（#105）：激奏舞台各页的标题、说明都认不出（汉字换成假名），
    「取消」这类各处都有的按钮和结算页认得出（日服都已适配）。"""

    def __init__(self, state: str):
        super().__init__(drop_total=False)
        self.state = state

    def read(self, frame, roi=None):
        items = super().read(frame, roi)
        if not frame.startswith("arena_"):
            return items
        han = re.compile(f"[{chr(0x4E00)}-{chr(0x9FFF)}]+")
        return [it if it.text == "取消" else OcrItem(it.x, it.y, it.w, it.h, han.sub("ア", it.text)) for it in items]


def test_start_arena_foreign_language(monkeypatch):
    """#105：激奏舞台各页的字认不出时按位置猜（只在激奏舞台任务里）：认得出首页，LIVE START 后匹配确认点 OK，
    到难度选择页读出 EXPERT 等级（原来一直认不出，等到超时）。"""
    monkeypatch.setitem(TRANSITIONS, "arena_top", [((1140, 640), "arena_match_confirm")])
    monkeypatch.setitem(TRANSITIONS, "arena_match_confirm", [((782, 660), "arena_difficulty")])
    game = ForeignArenaGame("arena_top")
    nav = make_nav(game, game, game, arena=True)
    fake_clock(monkeypatch, nav)
    for name in ("arena_top", "arena_match_confirm", "arena_difficulty"):
        assert navigator.classify(game.read(name)) is navigator.Screen.UNKNOWN, name
    nav.ensure_band_confirm()
    assert game.state == "arena_top" and not game.taps
    song = nav.start_arena()
    assert (song.difficulty, song.level) == ("expert", 24)
    assert [s for s, _ in game.taps] == ["arena_top", "arena_match_confirm"]


@pytest.mark.parametrize("played", ["playing", "live_clear"])
def test_start_arena_missed_difficulty_stops(monkeypatch, played):
    """#111：难度选择页没认出来、对局就开始了（看到演奏画面或 LIVE CLEAR）：第一次照常报错重试，
    连着第二局还这样时抛 ArenaMissed 让任务停下（不一局接一局白打、白白消耗 LB）；中间认出过难度选择页就重新数。"""
    monkeypatch.setitem(TRANSITIONS, "arena_top", [((1140, 640), "arena_match_confirm")])
    monkeypatch.setitem(TRANSITIONS, "arena_match_confirm", [((782, 660), played)])
    game = ForeignArenaGame("arena_top")
    nav = make_nav(game, game, game, arena=True)
    nav.save_debug = lambda *a: None
    fake_clock(monkeypatch, nav)
    with pytest.raises(NavigationError) as e:
        nav.start_arena()
    assert not isinstance(e.value, ScreenFrozen)
    # 认出了难度选择页：重新数
    game.state = "arena_top"
    monkeypatch.setitem(TRANSITIONS, "arena_match_confirm", [((782, 660), "arena_difficulty")])
    nav.start_arena()
    game.state = "arena_top"
    monkeypatch.setitem(TRANSITIONS, "arena_match_confirm", [((782, 660), played)])
    with pytest.raises(NavigationError) as e:
        nav.start_arena()
    assert not isinstance(e.value, ScreenFrozen)
    game.state = "arena_top"
    with pytest.raises(ArenaMissed):
        nav.start_arena()


class FlickerArenaGame(FakeGame):
    """进难度选择页之前依次看到 ``frames``，其中有被认成了对局开始后才有的画面的单帧，然后是难度选择页。"""

    def __init__(self, *frames: str):
        super().__init__("arena_top")
        self.frames = list(frames)

    def grab(self):
        if self.state == "flash":
            if self.frames:
                return self.frames.pop(0), 0.0
            self.state = "arena_difficulty"
        return super().grab()


@pytest.mark.parametrize("frames", [("playing",), ("live_clear",), ("live_clear", "arena_matching", "playing")])
def test_start_arena_one_frame_misread(monkeypatch, frames):
    """#111 的保底：只有一帧像演奏画面或 LIVE CLEAR 不算漏认，照常认歌演奏（原来这局直接不打）；
    中间隔着别的画面的两次单帧也不算连着。"""
    monkeypatch.setitem(TRANSITIONS, "arena_top", [((1140, 640), "arena_match_confirm")])
    monkeypatch.setitem(TRANSITIONS, "arena_match_confirm", [((782, 660), "flash")])
    game = FlickerArenaGame(*frames)
    nav = make_nav(game, game, game, arena=True)
    nav.save_debug = lambda *a: None
    fake_clock(monkeypatch, nav)
    song = nav.start_arena()
    assert (song.difficulty, song.level) == ("expert", 24)
    assert nav._arena_missed == 0


class JacketArenaGame(FakeGame):
    """#107：难度选择页截的是真图，右边大封面依次是 ``covers``（看完了停在最后一张）；``scroll`` 时封面下的长曲名
    在框里滚动，每次读到的都是不同的一截；``levels`` 是前几次读到的 EXPERT 等级（之后是 24）。"""

    def __init__(self, *covers: np.ndarray, scroll: bool = True, levels: tuple[int, ...] = ()):
        super().__init__("arena_top")
        x, y, w, h = ARENA_JACKET_ROI
        self.images = []
        for cover in covers:
            image = np.full((720, 1280, 3), 30, np.uint8)
            image[y : y + h, x : x + w] = cv2.resize(cover, (w, h), interpolation=cv2.INTER_AREA)
            self.images.append(image)
        self.scroll = scroll
        self.levels = levels
        self.reads = 0

    def grab(self):
        if self.state != "arena_difficulty":
            return self.state, 0.0
        return self.images[min(self.reads, len(self.images) - 1)], 0.0

    def read(self, frame, roi=None):
        if not isinstance(frame, np.ndarray):
            return super().read(frame, roi)
        self.reads += 1
        level = str(self.levels[self.reads - 1]) if self.reads <= len(self.levels) else "24"
        items = []
        for it in load_items("arena_difficulty"):
            if self.scroll and it.text == "端程山":
                it = OcrItem(it.x, it.y, it.w, it.h, f"长曲名的第{self.reads}截")
            elif it.text == "24":
                it = OcrItem(it.x, it.y, it.w, it.h, level)
            items.append(it)
        return items


def jacket_arena_nav(monkeypatch, game, jackets) -> GameNavigator:
    monkeypatch.setitem(TRANSITIONS, "arena_top", [((1140, 640), "arena_match_confirm")])
    monkeypatch.setitem(TRANSITIONS, "arena_match_confirm", [((782, 660), "arena_difficulty")])
    nav = make_nav(game, game, game, arena=True)
    nav._jackets = jackets
    nav.saved = []
    nav.save_debug = lambda name, frame=None: nav.saved.append(name)
    fake_clock(monkeypatch, nav)
    return nav


def test_start_arena_song_by_jacket(monkeypatch):
    """#107：激奏舞台的难度选择页先认右边的大封面（长曲名在框里滚动，每次读到的都不一样，原来一直等不到两次一致，
    只能拿最后读到的一截去匹配曲名，经常认不出）；连续两次认出同一首就采用，不用等曲名。"""
    game = JacketArenaGame(jacket(5))
    nav = jacket_arena_nav(monkeypatch, game, JacketMatcher({100000 + i: jacket(i) for i in range(10)}))
    song = nav.start_arena()
    assert song.jacket is not None and song.jacket[0] == 100005
    assert (song.difficulty, song.level) == ("expert", 24)
    assert game.reads == 2 and not nav.saved


def test_start_arena_song_when_emote_covers_left_side(monkeypatch):
    """#157：表情遮住封面左侧时，未遮挡的右侧仍能确认整图的第一候选。"""
    matcher = JacketMatcher({100000 + i: jacket(i) for i in range(10)})
    occluded = jacket(5).copy()
    h, w = occluded.shape[:2]
    occluded[: h // 2, : w // 3] = (30, 170, 240)
    assert matcher.identify(occluded) is None
    nav = jacket_arena_nav(monkeypatch, JacketArenaGame(occluded), matcher)
    song = nav.start_arena()
    assert song.jacket is not None and song.jacket[0] == 100005
    assert not nav.saved


@pytest.mark.parametrize("suffix", ["", "_ja"])
def test_arena_recognizes_both_mewtype_logos(suffix):
    """#156：国际服与日服的队标都应识别为梦限大。"""
    template = cv2.imread(f"resource/image/arena_band_mewtype{suffix}.png")
    assert template is not None
    h, w = template.shape[:2]
    img = np.full((720, 1280, 3), 30, np.uint8)
    img[293 : 293 + h, 870 : 870 + w] = template
    game = FakeGame("arena_top")
    nav = make_nav(game, game, game, arena=True)
    assert nav._match_band(img) == "mewtype"


@pytest.mark.parametrize(
    "covers, levels, reads",
    [((jacket(3), jacket(5)), (), 3), ((jacket(5),), (24, 2), 4)],
    ids=["cover_changing", "level_misread"],
)
def test_start_arena_song_jacket_stable(monkeypatch, covers, levels, reads):
    """#107：转盘刚停时封面可能还在变，要连续两次是同一首；某一次等级读错了也不采用那一次（等级对不上封面就不打了）。"""
    game = JacketArenaGame(*covers, levels=levels)
    nav = jacket_arena_nav(monkeypatch, game, JacketMatcher({100000 + i: jacket(i) for i in range(10)}))
    song = nav.start_arena()
    assert song.jacket is not None and song.jacket[0] == 100005
    assert song.level == 24
    assert game.reads == reads


@pytest.mark.parametrize("jackets", ["unknown", "empty", "broken"])
def test_start_arena_song_title_fallback(monkeypatch, jackets):
    """#107 的兜底：封面认不出（不在曲库里，留一张截图；一张封面都没有时截图没用，不留）
    或者封面加载失败（记警告，不报错）时照旧按曲名认歌。"""
    game = JacketArenaGame(jacket(99), scroll=False)
    if jackets == "broken":
        matcher = Future()
        matcher.set_exception(OSError("network down"))
    else:
        matcher = JacketMatcher({100000 + i: jacket(i) for i in range(10 if jackets == "unknown" else 0)})
    nav = jacket_arena_nav(monkeypatch, game, matcher)
    song = nav.start_arena()
    assert song.jacket is None
    assert (song.title, song.level) == ("端程山", 24)
    assert nav.saved == (["arena_song"] if jackets == "unknown" else [])
    assert nav._jackets is None if jackets == "broken" else nav._jackets is matcher


class GekisoGame(FakeGame):
    """国际服自由对战实测的按钮位置。匹配转场时可能短暂只剩乐队确认标题。"""

    def read(self, frame, roi=None):
        if frame == "gekiso_select":
            return [OcrItem(225, 23, 93, 28, "乐曲选择"), OcrItem(769, 648, 75, 23, "直接开始")]
        if frame == "gekiso_band":
            return [
                OcrItem(225, 23, 92, 28, "乐队确认"), OcrItem(136, 603, 84, 24, "直接开始"),
                OcrItem(656, 645, 98, 28, "寻找房间"), OcrItem(902, 645, 98, 28, "创建房间"),
                OcrItem(1132, 645, 96, 28, "自由对战"),
            ]
        if frame == "gekiso_fade":
            self.state = "arena_difficulty"
            return [OcrItem(228, 26, 88, 24, "乐队确认")]
        return super().read(frame, roi)


def gekiso_nav(monkeypatch, game):
    cfg = Config()
    cfg.loop.gekiso = True
    cfg.game.lb_cost = 0
    nav = GameNavigator(cfg, game, game, game, settle_s=0)
    nav.save_debug = lambda *args: None
    fake_clock(monkeypatch, nav)
    return nav


def test_gekiso_match_and_prepare_lb(monkeypatch):
    game = GekisoGame("live_top")
    nav = gekiso_nav(monkeypatch, game)
    monkeypatch.setitem(TRANSITIONS, "live_top", [((1141, 490), "gekiso_select")])
    monkeypatch.setitem(TRANSITIONS, "gekiso_select", [((806, 659), "gekiso_band")])
    monkeypatch.setitem(TRANSITIONS, "gekiso_band", [((1180, 659), "gekiso_fade")])
    calls = []
    nav.set_lb_cost = lambda cost, **kw: calls.append((game.state, cost))
    nav.ensure_band_confirm()
    assert nav.start_arena().title
    assert calls == [("arena_difficulty", 0)]
    assert [state for state, _ in game.taps] == ["live_top", "gekiso_select", "gekiso_band"]
    assert nav._lb_screen is Screen.ARENA_DIFFICULTY
    game.state = "gekiso_select"
    nav.leave_result()
    assert len(game.taps) == 3


def test_gekiso_does_not_match_from_free_or_ranked(monkeypatch):
    for state in ("arena_top", "band_confirm"):
        game = GekisoGame(state)
        nav = gekiso_nav(monkeypatch, game)
        with pytest.raises(NavigationError, match="自由对战"):
            nav.start_arena()
        assert not game.taps


@pytest.mark.parametrize("arena", [True, False])
def test_other_tasks_leave_gekiso(monkeypatch, arena):
    game = GekisoGame("gekiso_band")
    nav = make_nav(game, game, game, arena=arena)
    fake_clock(monkeypatch, nav)
    monkeypatch.setitem(TRANSITIONS, "gekiso_band", [((56, 40), "gekiso_select")])
    monkeypatch.setitem(TRANSITIONS, "gekiso_select", [((56, 40), "live_top")])
    monkeypatch.setitem(TRANSITIONS, "live_top", [((1141, 349), "arena_top"), ((870, 349), "band_confirm")])
    nav.ensure_band_confirm()
    assert game.state == ("arena_top" if arena else "band_confirm")
    assert [state for state, _ in game.taps] == ["gekiso_band", "gekiso_select", "live_top"]


def test_gekiso_failed_lb_stops_next_match(monkeypatch):
    game = GekisoGame("arena_difficulty")
    nav = gekiso_nav(monkeypatch, game)

    def fail(*args, **kwargs):
        raise NavigationError("没有读到 LB")

    nav.set_lb_cost = fail
    nav.look()
    nav._gekiso_lb()
    game.state = "gekiso_band"
    with pytest.raises(ArenaMissed, match="停止匹配"):
        nav.start_arena()
    assert not game.taps


FAIL_POPUPS = ("arena_match_failed", "arena_match_error")


class MatchFailGame(FakeGame):
    """#113、#116：匹配确认点 OK 后依次弹出 ``fails`` 里的匹配失败弹窗（点关闭回到首页），用完了才进难度选择页。
    ``foreign`` 时激奏舞台各页的字认不出（只认得「取消」「关闭」）；``fade`` 是点了关闭后弹窗还看得到的次数（淡出）。"""

    def __init__(self, *fails: str, foreign: bool = False, fade: int = 0):
        super().__init__("arena_top")
        self.fails = list(fails)
        self.foreign = foreign
        self.fade = fade
        self.fading: list[str] = []
        self.grabs: list[str] = []

    def grab(self):
        frame = self.fading.pop() if self.fading else self.state
        self.grabs.append(frame)
        return frame, 0.0

    def tap(self, x, y):
        before = self.state
        super().tap(x, y)
        if before == "arena_match_confirm" and self.state == "arena_difficulty" and self.fails:
            self.state = self.fails.pop(0)
        elif before in FAIL_POPUPS and self.state == "arena_top":
            self.fading = [before] * self.fade

    def read(self, frame, roi=None):
        items = super().read(frame, roi)
        if not (self.foreign and frame.startswith("arena_")):
            return items
        han = re.compile(f"[{chr(0x4E00)}-{chr(0x9FFF)}]+")
        keep = ("取消", "关闭")
        return [it if it.text in keep else OcrItem(it.x, it.y, it.w, it.h, han.sub("ア", it.text)) for it in items]


def match_fail_nav(monkeypatch, game) -> GameNavigator:
    monkeypatch.setitem(TRANSITIONS, "arena_top", [((1140, 640), "arena_match_confirm")])
    monkeypatch.setitem(TRANSITIONS, "arena_match_confirm", [((782, 660), "arena_difficulty")])
    for popup in FAIL_POPUPS:
        monkeypatch.setitem(TRANSITIONS, popup, [((640, 568), "arena_top")])
    nav = make_nav(game, game, game, arena=True)
    nav.save_debug = lambda *a: None
    fake_clock(monkeypatch, nav)
    return nav


@pytest.mark.parametrize("foreign", [False, True])
def test_start_arena_match_failed_retries(monkeypatch, foreign):
    """#113、#116：没找到对手、匹配出错时点关闭回到首页重新匹配（原来认不出弹窗，当成意外画面报错）。
    字认不出的语言里，只有「关闭」的弹窗停了几秒没过去才当成匹配失败。"""
    game = MatchFailGame(*FAIL_POPUPS, foreign=foreign)
    nav = match_fail_nav(monkeypatch, game)
    song = nav.start_arena()
    assert (song.difficulty, song.level) == ("expert", 24)
    top, confirm, failed, error = "arena_top", "arena_match_confirm", *FAIL_POPUPS
    assert [s for s, _ in game.taps] == [top, confirm, failed, top, confirm, error, top, confirm]
    assert all(math.dist(p, (640, 568)) < 30 for s, p in game.taps if s in FAIL_POPUPS)
    for popup in FAIL_POPUPS:
        assert game.grabs.count(popup) >= 4 if foreign else game.grabs.count(popup) == 1


def test_start_arena_match_failed_fading(monkeypatch):
    """点了关闭后弹窗还在淡出：不重复点。"""
    game = MatchFailGame(*FAIL_POPUPS, fade=2)
    nav = match_fail_nav(monkeypatch, game)
    nav.start_arena()
    assert len([p for _, p in game.taps if math.dist(p, (640, 568)) < 30]) == 2


def test_start_arena_match_failed_until_timeout(monkeypatch):
    """一直匹配失败（这个时段没人）：到了 timeout_s 抛 ArenaNoMatch（不算失败，另外计时），说明失败了几次
    （不是「点了 4 次 LIVE START」）。"""
    game = MatchFailGame(*["arena_match_failed"] * 100)
    nav = match_fail_nav(monkeypatch, game)
    with pytest.raises(ArenaNoMatch, match=r"匹配失败 \d+ 次"):
        nav.start_arena(timeout_s=60)
    assert game.state in ("arena_top", "arena_match_confirm", "arena_match_failed")


class StayArenaGame(FakeGame):
    """匹配确认点 OK 后先停在 ``stay`` 画面看 ``looks`` 次，再进 ``after``（默认难度选择页）。"""

    def __init__(self, stay: str, looks: int, after: str = "arena_difficulty"):
        super().__init__("arena_top")
        self.stay, self.looks, self.after = stay, looks, after

    def grab(self):
        if self.state == "stay":
            if self.looks:
                self.looks -= 1
                return self.stay, 0.0
            self.state = self.after
        return super().grab()


def stay_arena_nav(monkeypatch, game) -> GameNavigator:
    monkeypatch.setitem(TRANSITIONS, "arena_top", [((1140, 640), "arena_match_confirm")])
    monkeypatch.setitem(TRANSITIONS, "arena_match_confirm", [((782, 660), "stay")])
    nav = make_nav(game, game, game, arena=True)
    nav.save_debug = lambda *a: None
    fake_clock(monkeypatch, nav)
    return nav


def test_start_arena_room_waits_past_timeout(monkeypatch):
    """进了匹配房间（成员到齐、不能取消）时到了 timeout_s 也多等一会儿：不然对局开始后没人操作，白白消耗 LB；
    但不会一直等下去。"""
    game = StayArenaGame("arena_members", 60)
    nav = stay_arena_nav(monkeypatch, game)
    song = nav.start_arena(timeout_s=30)
    assert song.level == 24
    game = StayArenaGame("arena_members", 200)
    nav = stay_arena_nav(monkeypatch, game)
    with pytest.raises(NavigationError, match="30s 内没有匹配到对局；还在匹配房间里，对局可能还会开始") as e:
        nav.start_arena(timeout_s=30)
    assert not isinstance(e.value, ArenaNoMatch)  # 对局可能还会开始：照常算失败


class BlankArenaGame(StayArenaGame):
    """匹配确认点 OK 后停在什么字都没有的画面（卡住等）。"""

    def __init__(self):
        super().__init__("blank", 1000)

    def read(self, frame, roi=None):
        return [] if frame == "blank" else super().read(frame, roi)


def test_start_arena_stuck_not_no_match(monkeypatch):
    """到了 timeout_s 停在匹配以外的画面（卡住等）：照常算失败，不当成没匹配到对局。"""
    nav = stay_arena_nav(monkeypatch, game := BlankArenaGame())
    with pytest.raises(NavigationError, match="30s 内没有匹配到对局") as e:
        nav.start_arena(timeout_s=30)
    assert not isinstance(e.value, ArenaNoMatch) and game.state == "stay"


@pytest.mark.parametrize("after", ["arena_match_failed", "arena_matching"])
def test_start_arena_no_new_match_after_timeout(monkeypatch, after):
    """过了 timeout_s 房间才匹配失败（或者散了又回到正在匹配）：不再开始新的匹配，不然新房间到多等的时限又得丢下。"""
    monkeypatch.setitem(TRANSITIONS, "arena_match_failed", [((640, 568), "arena_top")])
    monkeypatch.setitem(TRANSITIONS, "arena_matching", [((639, 570), "arena_top")])
    game = StayArenaGame("arena_members", 45, after=after)
    nav = stay_arena_nav(monkeypatch, game)
    start = navigator.time.monotonic()
    with pytest.raises(ArenaNoMatch, match="30s 内没有匹配到对局"):
        nav.start_arena(timeout_s=30)
    assert [s for s, _ in game.taps] == ["arena_top", "arena_match_confirm", after]
    assert navigator.time.monotonic() - start < 60  # 房间散了就不等了（不用等到多等的时限）


def test_start_arena_live_options_not_cancelled(monkeypatch):
    """#111：对局开始前弹出的演出前选项设置不点取消（点了会撤回准备，日服直接退出了对局），等它自己过去。"""
    game = StayArenaGame("live_options", 5)
    nav = stay_arena_nav(monkeypatch, game)
    song = nav.start_arena()
    assert song.level == 24
    assert [s for s, _ in game.taps] == ["arena_top", "arena_match_confirm"]


@pytest.mark.parametrize("arena", [True, False])
def test_live_options_cancel_in_arena_waits(monkeypatch, arena):
    """#111：激奏舞台任务里看到演出前选项设置先不点取消，停了 ARENA_OPTIONS_WAIT_S 还在（上次自由演出留下的等）才点；
    自由演出照旧马上点取消。"""
    game = FakeGame("live_options")
    nav = make_nav(game, game, game, arena=arena)
    now = fake_clock(monkeypatch, nav)
    start = now[0]
    for _ in range(100):
        if game.state != "live_options":
            break
        nav._common_step(*nav.look())
        now[0] += 1
    assert game.state == "band_confirm"
    assert len(game.taps) == 1 and math.dist(game.taps[0][1], (499, 611)) < 5
    waited = now[0] - start
    assert waited > ARENA_OPTIONS_WAIT_S if arena else waited == 1


@pytest.mark.parametrize("difficulty, button, level", [("expert", (1200, 545), 24), ("hard", (1068, 545), 19)])
def test_arena_plays_set_difficulty(monkeypatch, difficulty, button, level):
    """激奏舞台按设定的难度（#134）：难度选择页读这个难度的等级，准备完毕前点这个难度的按钮。"""
    monkeypatch.setitem(TRANSITIONS, "arena_top", [((1140, 640), "arena_match_confirm")])
    monkeypatch.setitem(TRANSITIONS, "arena_match_confirm", [((782, 660), "arena_difficulty")])
    monkeypatch.setitem(TRANSITIONS, "arena_difficulty", [((1140, 640), "playing")])
    game = FakeGame("arena_top")
    nav = make_nav(game, game, game, arena=True)
    nav.cfg.game.difficulty = difficulty
    fake_clock(monkeypatch, nav)
    song = nav.start_arena()
    assert (song.title, song.difficulty, song.level) == ("端程山", difficulty, level)
    game.taps.clear()
    nav.arena_ready()
    assert len(game.taps) == 2 and math.dist(game.taps[0][1], button) < 2 and math.dist(game.taps[1][1], (1140, 640)) < 2


@pytest.mark.parametrize("lang", ["", "zh_hant_", "en_", "ja_", "ko_"])
def test_arena_ready_live_options_start(monkeypatch, lang):
    """#111：点了准备完毕后弹出演出前选项设置（日服见到过），和自由演出一样点右边的「演出」（ライブ、LIVE……），
    不点取消（会撤回准备），也不干等它（原来一直等到超时）。"""
    options = f"{lang}live_options"
    monkeypatch.setitem(TRANSITIONS, "arena_difficulty", [((1140, 640), options)])
    monkeypatch.setitem(TRANSITIONS, options, [((782, 611), "playing"), ((499, 611), "arena_difficulty")])
    game = FakeGame("arena_difficulty")
    nav = make_nav(game, game, game, arena=True)
    nav.save_debug = lambda *a: None
    fake_clock(monkeypatch, nav)
    nav.arena_ready()
    assert game.state == "playing"
    assert [s for s, _ in game.taps] == ["arena_difficulty", "arena_difficulty", options]
    assert math.dist(game.taps[-1][1], (782, 611)) < 10


def test_live_options_after_ready_in_arena(monkeypatch):
    """激奏舞台里刚点了准备完毕（ARENA_OPTIONS_TAP_S 内）弹出的演出前选项设置点「演出」，只点一次（弹窗淡出时
    不再点）；过了这个时间才出现的照旧先等着。"""
    monkeypatch.setitem(TRANSITIONS, "live_options", [])  # 点了也还在（淡出中）
    game = FakeGame("live_options")
    nav = make_nav(game, game, game, arena=True)
    now = fake_clock(monkeypatch, nav)
    nav._ready_at = now[0] - 1
    for _ in range(3):
        assert nav._common_step(*nav.look())
    assert len(game.taps) == 1 and math.dist(game.taps[0][1], (782, 611)) < 10
    game.taps.clear()
    nav._ready_at = now[0] - ARENA_OPTIONS_TAP_S
    assert nav._common_step(*nav.look()) and not game.taps


def test_read_arena_result_foreign_language(monkeypatch):
    """#105：结果弹窗的「结果」认不出时按「2nd AP+25」读名次、段位分。"""
    game = ForeignArenaGame("arena_result")
    nav = make_nav(game, game, game, arena=True)
    fake_clock(monkeypatch, nav)
    out = nav.read_arena_result()
    assert (out.placement, out.ap_gain, out.ap_total) == (2, 25, 72)
    assert out.counts.counts == TOTALS


def test_foreign_guess_only_in_arena():
    """不打激奏舞台时认不出的画面不猜（自由演出、简中照旧）。"""
    game = ForeignArenaGame("arena_top")
    nav = make_nav(game, game, game)
    assert nav.look()[0] is navigator.Screen.UNKNOWN
    nav = make_nav(game, game, game, arena=True)
    assert nav.look()[0] is navigator.Screen.ARENA_TOP

@pytest.mark.parametrize("works, taps", [((640, 600), 1), ((640, 300), 2)])
def test_arena_rank_up_taps_both_spots(monkeypatch, works, taps):
    """激奏舞台段位提升没有按钮：升到新段位时点上面的乐队标志没反应、点下面空白处才行，两处轮流点，不一直点同一处；
    之后点掉首次段位达成奖励。"""
    monkeypatch.setitem(TRANSITIONS, "arena_tier_up", [(works, "arena_tier_reward")])
    game = FakeGame("arena_tier_up")
    nav = make_nav(game, game, game)
    fake_clock(monkeypatch, nav)
    assert nav.ensure_in_game() == navigator.Screen.HOME
    assert [s for s, _ in game.taps] == ["arena_tier_up"] * taps + ["arena_tier_reward"]


class UnreadTierGame(FakeGame):
    """黄金以上的段位提升（#101）：下面的段位名读不出来，认不出是段位提升。"""

    def read(self, frame, roi=None):
        items = load_items(frame)
        return [it for it in items if not in_roi(it, ARENA_TIER_ROI)] if frame == "arena_rank_up" else items


def test_arena_rank_up_unread_tier(monkeypatch):
    """#101：认不出的画面上有 RANK UP、没有 OK，停了一会儿也当成段位提升点掉，接着读结果（原来干等到超时）。"""
    monkeypatch.setitem(TRANSITIONS, "arena_rank_up", [((640, 600), "arena_result")])
    game = UnreadTierGame("arena_rank_up")
    nav = make_nav(game, game, game)
    saved = []
    nav.save_debug = lambda name, *a: saved.append(name)
    fake_clock(monkeypatch, nav)
    assert navigator.classify(game.read("arena_rank_up")) is navigator.Screen.UNKNOWN
    out = nav.read_arena_result()
    assert (out.placement, out.counts.counts) == (2, TOTALS)
    assert [s for s, _ in game.taps][:2] == ["arena_rank_up", "arena_result"]
    assert saved == ["arena_rank_up_guess"]


@pytest.mark.parametrize("down", [True, False])
@pytest.mark.parametrize("badge", [True, False])
def test_arena_rank_change_one_or_no_badge(monkeypatch, down, badge):
    # 实机白金降黄金、黄金升白金时只认到 GOLD。完全读不出徽章时走延迟兜底。
    title = OcrItem(293, 111, 688, 110, "RANK DOWN") if down else OcrItem(381, 103, 516, 124, "RANK UP")
    items = [title, OcrItem(624, 471, 25, 26, "V")]
    if badge:
        items.append(OcrItem(758 if down else 464, 508, 47, 18, "GOLD"))
    rank = Screen.ARENA_RANK_DOWN if down else Screen.ARENA_RANK_UP
    assert classify(items) is (rank if badge else Screen.UNKNOWN)
    monkeypatch.setitem(TRANSITIONS, "rank_change", [((640, 600), "arena_result")])
    game = FakeGame("rank_change")
    game.read = lambda frame, roi=None: items if frame == "rank_change" else load_items(frame)
    nav = make_nav(game, game, game)
    fake_clock(monkeypatch, nav)
    saved = []
    nav.save_debug = lambda name, *a: saved.append(name)
    out = nav.read_arena_result()
    assert (out.placement, out.counts.counts) == (2, TOTALS)
    assert [s for s, _ in game.taps][:2] == ["rank_change", "arena_result"]
    assert saved == ([] if badge else [f"{rank.name.lower()}_guess"])


@pytest.mark.parametrize("text", ["OK", "购买", "星钻", "SCORE"])
def test_rank_down_rejects_other_overlays(text):
    items = [
        OcrItem(293, 111, 688, 110, "RANK DOWN"),
        OcrItem(758, 508, 47, 18, "GOLD"),
        OcrItem(10, 20, 60, 30, text),
    ]
    assert arena_rank_change(items) is None
    assert classify(items) is not Screen.ARENA_RANK_DOWN


def test_arena_rank_change():
    """当成段位提升的条件：上半部有 RANK UP、没有 OK；羁绊等级的 RANK UP（有 OK）、结算页、T.G.W CARD 页
    （下面有「RANK UP까지」的进度文字）不算。"""
    rank_up = load_items("arena_rank_up")
    assert arena_rank_change(rank_up)
    assert not arena_rank_change(load_items("band_rank_up"))
    assert not arena_rank_change(load_items("rank_up"))
    assert not arena_rank_change(load_items("result"))
    assert not arena_rank_change(load_items("ko_tgw_card"))
    assert not arena_rank_change([*rank_up, OcrItem(600, 400, 80, 30, "星钻")])


def test_bond_up_after_result():
    """结算奖励页之后弹出羁绊等级的 RANK UP、羁绊故事解锁：点 OK、关闭继续，不当成玩家升级（LB 不回满）。"""
    game = FakeGame("bond_up")
    nav = make_nav(game, game, game)
    nav._lb_empty_at = 1.0
    nav.leave_result()
    assert game.state == "song_select"
    assert nav._lb_empty_at == 1.0
    assert [s for s, _ in game.taps][:2] == ["bond_up", "bond_story_unlock"]


def test_band_rank_up_after_result():
    """结算羁绊页之后弹出乐队RANK 的 RANK UP：点 OK 继续，不当成玩家升级。"""
    game = FakeGame("band_rank_up")
    nav = make_nav(game, game, game)
    nav._lb_empty_at = 1.0
    nav.leave_result()
    assert game.state == "song_select"
    assert nav._lb_empty_at == 1.0
    assert [s for s, _ in game.taps][:2] == ["band_rank_up", "result_exp"]


def test_unknown_debug_is_bounded_and_preserves_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    game = FakeGame("band_confirm")
    nav = make_nav(game, game, game)
    for n in range(12):
        frame = np.full((32, 64, 3), 16 * n, dtype=np.uint8)
        assert nav.save_debug("unknown", frame) == nav.save_debug("unknown", frame)
    assert len(list((tmp_path / "debug/nav").glob("*unknown*.png"))) == 8

    def full(*args):
        raise OSError

    nav.save_debug = full
    assert "原始错误" in str(nav._fail("原始错误"))


def test_unknown_ok_popup_is_dismissed():
    """认不出、只有 OK 的弹窗：正常点掉时只记文字。"""
    game = FakeGame("daily_pass_pt")
    nav = make_nav(game, game, game)
    saved = []
    nav.save_debug = lambda name, *a: saved.append(name)
    nav.ensure_band_confirm()
    assert game.state == "band_confirm"
    assert [s for s, _ in game.taps][:2] == ["daily_pass_pt", "home"]
    assert saved == []


def test_birthday_is_skipped():
    """重新登录后的生日演出（一直循环播放）：点右上角「跳过」。"""
    game = FakeGame("birthday")
    nav = make_nav(game, game, game)
    assert nav.ensure_in_game() == navigator.Screen.HOME
    assert tapped(game, (1213, 36), radius=2) == ["birthday"]  # 按 OCR 到的按钮位置点


VIDEO_OK, VIDEO_CANCEL = (783, 570), (497, 570)  # 「要跳过这段视频吗？」的 OK、取消


def test_video_skip_is_confirmed(monkeypatch):
    """全屏视频（乐队周年纪念）点「跳过」后弹出「要跳过这段视频吗？」：点 OK 才真的跳过。
    以前认不出这个确认框，保底只会点「取消」，回到视频又点「跳过」，一直绕到视频自己放完。"""
    monkeypatch.setitem(TRANSITIONS, "birthday", [((1213, 36), "video_skip_confirm")])
    monkeypatch.setitem(TRANSITIONS, "video_skip_confirm", [(VIDEO_OK, "home"), (VIDEO_CANCEL, "birthday")])
    game = FakeGame("birthday")
    nav = make_nav(game, game, game)
    assert nav.ensure_in_game() == navigator.Screen.HOME
    assert [s for s, _ in game.taps] == ["birthday", "video_skip_confirm"]
    assert tapped(game, VIDEO_OK, radius=2) == ["video_skip_confirm"]  # 按 OCR 到的 OK 的位置点


def test_pass_daily_bonus_is_dismissed(monkeypatch, caplog):
    """#148：通行证的每日特典「已领取以下道具。星钻 x60」，标题不带「奖励」。和别的「领取奖励」弹窗一样点 OK；
    以前因为列表里有「星钻」不点，150 秒后重启游戏。"""
    monkeypatch.setitem(TRANSITIONS, "pass_daily_bonus", [((638, 657), "home")])
    game = FakeGame("pass_daily_bonus")
    nav = make_nav(game, game, game)
    with caplog.at_level("WARNING"):
        assert nav.ensure_in_game() == navigator.Screen.HOME
    assert [s for s, _ in game.taps] == ["pass_daily_bonus"]
    assert tapped(game, (638, 657), radius=4) == ["pass_daily_bonus"]  # 按 OCR 到的 OK 的位置点
    assert "没见过的弹窗" not in caplog.text and "认不出" not in caplog.text


def test_reward_claimed_text_only_counts_under_the_title():
    """「已领取以下道具」只在弹窗标题下面、底部中间又只有 OK 时才算「获得奖励」：在别处、或者没有 OK 的不算。"""
    items = load_items("pass_daily_bonus")
    assert classify(items) is Screen.REWARD
    assert classify([it for it in items if it.text != "OK"]) is Screen.UNKNOWN
    moved = [dataclasses.replace(it, y=it.y + 300) if "已领取" in it.text else it for it in items]
    assert classify(moved) is Screen.UNKNOWN  # 还有「星钻」：不当成只有 OK 的弹窗去点


def test_video_skip_ok_unreadable_taps_its_usual_place(monkeypatch):
    """确认框认出来了但「OK」两个字没读出来：点它平时的位置，不去点「取消」。"""
    monkeypatch.setitem(TRANSITIONS, "video_skip_confirm", [(VIDEO_OK, "home"), (VIDEO_CANCEL, "birthday")])
    game = FakeGame("video_skip_confirm")
    game.read = lambda frame, roi=None: [it for it in load_items(frame) if it.text != "OK"]
    nav = make_nav(game, game, game)
    assert nav.ensure_in_game() == navigator.Screen.HOME
    assert game.taps[0] == ("video_skip_confirm", navigator.BTN_VIDEO_SKIP_OK)


class BirthdayGame(FakeGame):
    """截图是真图像：故事播放画面（OCR 什么也认不出）右上角画出菜单按钮。"""

    def grab(self):
        img = np.full((720, 1280, 3), 40, np.uint8)
        if self.state == "story_player":
            cv2.circle(img, (1201, 101), 30, (151, 89, 73), -1)
            for y in (91, 101, 111):
                img[y - 1 : y + 2, 1188:1215] = 255
        return img, 0.0

    def read(self, frame, roi=None):
        return [] if self.state == "story_player" else load_items(self.state)


def test_birthday_story_is_skipped(monkeypatch):
    """生日演出跳过后接着放生日故事：打开右上角菜单 → SKIP → 确认跳过。"""
    monkeypatch.setitem(TRANSITIONS, "birthday", [((1213, 36), "story_player")])
    monkeypatch.setitem(TRANSITIONS, "story_player", [((1201, 101), "story_player_menu")])
    monkeypatch.setitem(TRANSITIONS, "story_player_menu", [((1201, 168), "story_skip")])
    monkeypatch.setitem(TRANSITIONS, "story_skip", [((756, 532), "home")])
    game = BirthdayGame("birthday")
    nav = make_nav(game, game, game)
    assert nav.ensure_in_game() == navigator.Screen.HOME
    assert [s for s, _ in game.taps] == ["birthday", "story_player", "story_player_menu", "story_skip"]
    assert tapped(game, (756, 532), radius=2) == ["story_skip"]  # 按 OCR 到的「跳过」点，不点「取消」


def test_event_result_pages():
    """活动期间羁绊页只有「下一步」，后面是活动故事解锁、活动pt达成奖励、活动结算页（再次演出）。"""
    game = FakeGame("result_exp_next")
    nav = make_nav(game, game, game)
    nav.leave_result()
    assert game.state == "song_select"
    assert [s for s, _ in game.taps] == ["result_exp_next", "event_story_unlock", "event_pt_reward", "result_event"]


@pytest.mark.parametrize("title", [OcrItem(590, 23, 99, 28, "试炼目标"), OcrItem(576, 26, 128, 24, "EX试炼目标")])
def test_leave_result_closes_trial_targets(monkeypatch, title):
    """羁绊结算后盖着普通或 EX 试炼目标，关掉才看得见「再次演出」。"""
    items = [title, OcrItem(578, 649, 122, 37, "点击关闭")]

    class TrialGame(FakeGame):
        def read(self, frame, roi=None):
            if frame == "trial_targets":
                return items
            return super().read(frame, roi)

    monkeypatch.setitem(TRANSITIONS, "result_exp_next", [((1118, 659), "trial_targets")])
    monkeypatch.setitem(TRANSITIONS, "trial_targets", [((640, 668), "result_exp")])
    game = TrialGame("result_exp_next")
    nav = make_nav(game, game, game)
    fake_clock(monkeypatch, nav)
    assert classify(items[1:]) is Screen.UNKNOWN
    assert classify([title]) is Screen.UNKNOWN
    assert classify([dataclasses.replace(title, text="试炼目标奖励"), items[1]]) is Screen.UNKNOWN
    assert classify(items) is Screen.POPUP
    nav.leave_result()
    assert game.state == "song_select"
    assert [s for s, _ in game.taps] == ["result_exp_next", "trial_targets", "result_exp"]
    assert tapped(game, (640, 668), radius=2) == ["trial_targets"]


def test_unknown_result_page_taps_next():
    """没见过的结算页（认不出，右下角有「下一步」）：离开结算页时照样点「下一步」。"""

    class UnknownPage(FakeGame):
        def read(self, frame, roi=None):
            items = super().read(frame, roi)
            if frame == "result_exp_next":
                items = [it for it in items if it.text != "详情" and "绊EXP" not in it.text]
            return items

    game = UnknownPage("result_exp_next")
    nav = make_nav(game, game, game)
    assert navigator.classify(game.read("result_exp_next")) is navigator.Screen.RESULT_OTHER
    nav.leave_result()
    assert game.state == "song_select" and game.taps[0][0] == "result_exp_next"


def test_popup_over_result():
    """达成奖励列表 / GRADE UP（之后还有领取奖励）在结算页出现后才弹出、盖住判定数时，关掉后继续读。"""

    class PopupGame(FakeGame):
        grabs = 0

        def grab(self):
            if self.state == "result":
                self.grabs += 1
                if self.grabs == 2:
                    self.state = popups[0]
            return super().grab()

    for popups in (["achievement"], ["grade_up", "reward_claimed"]):
        game = PopupGame("result")
        nav = make_nav(game, game, game)
        rc = nav.read_result()
        assert rc.counts == TOTALS
        assert rc.fast == {j: v[0] for j, v in TIMING.items()}
        assert [s for s, _ in game.taps] == [*popups, "result"]


def test_read_result_closes_trial_total_score_popup():
    """累计分数弹窗可能在首次读取结算时盖住判定数。"""

    class TrialScoreGame(FakeGame):
        size = (1280, 720)

        def grab(self):
            if not self.taps and self.state == "result":
                return "trial_score_popup", 0.0
            return super().grab()

        def tap(self, x, y):
            if not self.taps and self.state == "result":
                assert math.dist((x, y), (639, 626)) < 3
                self.taps.append(("trial_score_popup", (x, y)))
            else:
                super().tap(x, y)

    game = TrialScoreGame("result")
    assert classify(load_items("trial_score_popup")) is Screen.POPUP
    assert classify(load_items("trial_song_select")) is Screen.TRIAL_SONG_SELECT
    assert make_nav(game, game, game).read_result().counts == TOTALS
    assert [screen for screen, _ in game.taps] == ["trial_score_popup", "result"]


def test_trial_labels_on_japanese_song_selection_and_results():
    song_select = [
        dataclasses.replace(item, text=localize("トライ楽曲")) if item.text == "试炼乐曲" else item
        for item in load_items("trial_song_select")
    ]
    assert classify(song_select) is Screen.TRIAL_SONG_SELECT
    words = {"试炼乐曲": "トライ楽曲", "点击关闭": "タップで閉じる"}
    result = [
        dataclasses.replace(item, text=localize(words.get(item.text, item.text)))
        for item in load_items("trial_score_popup")
    ]
    assert classify(result) is Screen.POPUP
    for title in ("トライ目標", "EXトライ目標"):
        targets = [OcrItem(590, 23, 100, 28, localize(title)), OcrItem(578, 649, 123, 37, localize("タップして閉じる"))]
        assert classify(targets) is Screen.POPUP


def test_checkin_popups_over_result():
    """每周第 5 天的第一局（#132）：达成奖励列表（点了两下才关掉）、「已完成演出打卡！」、「演出打卡奖励」（选 1 个）、
    又一次「已完成演出打卡！」接连盖在结算页上：都点掉后照常读到结果，不当成关不掉；奖励只点 OK（拿默认选中的）。"""
    chain = ["achievement", "achievement", "checkin", "checkin_reward", "checkin_done", "result"]

    class CheckinGame(FakeGame):
        grabs = 0
        at = None

        def grab(self):
            if self.at is None and self.state == "result":
                self.grabs += 1
                if self.grabs == 2:
                    self.at, self.state = 0, chain[0]
            return super().grab()

        def tap(self, x, y):
            if self.at is None or self.at >= len(chain) - 1:
                return super().tap(x, y)
            self.taps.append((self.state, (x * 1280 / self.size[0], y * 720 / self.size[1])))
            self.at += 1
            self.state = chain[self.at]

    assert [classify(load_items(n)) for n in chain[2:5]] == [Screen.POPUP, Screen.REWARD, Screen.POPUP]
    game = CheckinGame("result")
    nav = make_nav(game, game, game)
    rc = nav.read_result()
    assert rc.counts == TOTALS
    assert [s for s, _ in game.taps] == [*chain[:5], "result"]
    buttons = {s: p for s, p in game.taps}
    assert math.dist(buttons["checkin"], (640, 660)) < 25 and math.dist(buttons["checkin_done"], (640, 660)) < 25
    assert math.dist(buttons["checkin_reward"], (640, 658)) < 25  # 只点 OK，不碰上面的单选项


class RewardGame:
    """「演出打卡奖励」：画面是真的图（选中的那一行单选按钮是亮的），点某一行的单选按钮就选中它，点 OK 关掉。
    ``stuck``：点单选按钮没反应；``hidden``：这些行的名字读不出来；``blank_selected``：选中的那一行名字读不出来。"""

    size = (1280, 720)
    ROWS = {"星钻": 185, "奇迹水晶": 278, "SP技能强化券": 372, "希望棱晶": 464}
    OK = (640, 658)

    def __init__(self, stuck=False, hidden=(), blank_selected=False, selected="星钻"):
        self.selected = selected
        self.open = True
        self.stuck, self.hidden, self.blank_selected = stuck, set(hidden), blank_selected
        self.taps: list[tuple[int, int]] = []

    def grab(self):
        img = np.full((720, 1280, 3), 49, np.uint8)
        if self.open:
            img[653:668, 620:660] = 127
            if self.selected is not None:
                y = self.ROWS[self.selected]
                img[y - 8 : y + 9, 911:928] = 255
                img[653:668, 620:660] = 255
        return img, 0.0

    def read(self, frame, roi=None):
        if not self.open:
            return load_items("checkin_done")
        gone = self.hidden | ({self.selected} if self.blank_selected else set())
        return [it for it in load_items("checkin_reward") if it.text not in gone]

    def tap(self, x, y):
        self.taps.append((x, y))
        if not self.open:
            return
        if math.dist((x, y), self.OK) < 40:
            self.open = self.selected is None
        elif not self.stuck and abs(x - 919) < 45:
            self.selected = next((name for name, row in self.ROWS.items() if abs(y - row) < 35), self.selected)

    def flush(self):
        pass


def pick_reward(game, choice, monkeypatch=None):
    """把「演出打卡奖励」处理到关掉为止，返回导航器和存下的截图名。"""
    cfg = Config()
    cfg.game.checkin_reward = choice
    nav = GameNavigator(cfg, game, game, game, settle_s=0)
    nav._sleep = lambda s: None
    saved = []
    nav.save_debug = lambda name, *a: saved.append(name)
    for _ in range(10):
        screen, items = nav.look()
        if screen is not Screen.REWARD:
            break
        assert nav._common_step(screen, items)
    assert not game.open
    return nav, saved


@pytest.mark.parametrize(
    "choice, row", [("gems", "星钻"), ("crystal", "奇迹水晶"), ("sp_ticket", "SP技能强化券"), ("prism", "希望棱晶")]
)
def test_checkin_reward_is_picked(choice, row, caplog):
    """演出打卡奖励（#139）：点选想要的那一行、核对选中了再点 OK；已经选中的（星钻）不用点。"""
    game = RewardGame()
    with caplog.at_level("INFO", logger="ournotes_auto.nav.navigator"):
        _, saved = pick_reward(game, choice)
    assert game.selected == row
    radio = [] if choice == "gems" else [(919, RewardGame.ROWS[row])]
    assert [p for p in game.taps if math.dist(p, RewardGame.OK) >= 40] == radio
    assert len(game.taps) == len(radio) + 1 and math.dist(game.taps[-1], RewardGame.OK) < 25
    assert f"演出打卡奖励：选「{row}」" in caplog.text and saved == ["checkin_reward"]


def test_checkin_reward_default_only_taps_ok(caplog):
    """默认不改：只点 OK，拿游戏里选中的那个，不记日志、不存截图。"""
    game = RewardGame(selected="希望棱晶")
    with caplog.at_level("INFO", logger="ournotes_auto.nav.navigator"):
        _, saved = pick_reward(game, "default")
    assert game.selected == "希望棱晶" and len(game.taps) == 1 and math.dist(game.taps[0], RewardGame.OK) < 25
    assert "演出打卡奖励" not in caplog.text and saved == []


@pytest.mark.parametrize(
    "choice, row, hidden", [("default", "星钻", ("OK",)), ("default", "星钻", ()), ("crystal", "奇迹水晶", ())]
)
def test_checkin_reward_ok_disabled_until_a_row_is_selected(choice, row, hidden):
    """没有预选项时，先选默认的星钻或配置的奖励，再点亮起的 OK。"""
    game = RewardGame(selected=None, hidden=hidden)
    pick_reward(game, choice)
    assert game.selected == row
    assert game.taps[0] == (919, RewardGame.ROWS[row])
    assert len(game.taps) == 2 and math.dist(game.taps[1], RewardGame.OK) < 25


def test_checkin_reward_does_not_tap_disabled_ok_after_failed_selection():
    game = RewardGame(selected=None, stuck=True)
    with pytest.raises(NavigationError, match="无法确认演出打卡奖励"):
        pick_reward(game, "default")
    assert game.taps == [(919, RewardGame.ROWS["星钻"])] * navigator.CHECKIN_TAPS


def test_checkin_reward_falls_back_when_it_cannot_be_picked(caplog):
    """选不中（点了没反应）、列表里没有这一行：照旧点 OK 拿游戏里选中的，记一条警告，不卡住。"""
    game = RewardGame(stuck=True)
    with caplog.at_level("INFO", logger="ournotes_auto.nav.navigator"):
        _, saved = pick_reward(game, "crystal")
    assert game.selected == "星钻"
    assert game.taps[:-1] == [(919, 278)] * navigator.CHECKIN_TAPS and math.dist(game.taps[-1], RewardGame.OK) < 25
    assert caplog.text.count("没能选「奇迹水晶」（点了 3 次还没选中）") == 1 and saved == ["checkin_reward"]

    caplog.clear()
    game = RewardGame(hidden={"希望棱晶"})
    with caplog.at_level("INFO", logger="ournotes_auto.nav.navigator"):
        pick_reward(game, "prism")
    assert game.selected == "星钻" and len(game.taps) == 1
    assert "没能选「希望棱晶」（列表里没找到这一项）" in caplog.text


def test_checkin_reward_checked_by_position_when_selected_row_unreadable(caplog):
    """选中之后那一行换了底色、名字读不出来：按刚才点的位置核对，照常点 OK，不当成没选上。"""
    game = RewardGame(blank_selected=True)
    game.selected = "SP技能强化券"  # 一开始选中的不是想要的，想要的那一行读得出来
    with caplog.at_level("INFO", logger="ournotes_auto.nav.navigator"):
        pick_reward(game, "crystal")
    assert game.selected == "奇迹水晶" and game.taps[0] == (919, 278) and len(game.taps) == 2
    assert "演出打卡奖励：选「奇迹水晶」" in caplog.text and "没能选" not in caplog.text


def test_checkin_reward_counts_anew_next_week(monkeypatch):
    """上一次点够了次数没选中；隔了很久（下一周）再弹出时重新数。"""
    game = RewardGame(stuck=True)
    nav, _ = pick_reward(game, "crystal")
    assert nav._reward_pick_taps == navigator.CHECKIN_TAPS
    later = navigator.time.monotonic() + navigator.CHECKIN_FORGET_S + 1
    monkeypatch.setattr(navigator.time, "monotonic", lambda: later)
    game.open, game.stuck, game.taps = True, False, []
    for _ in range(5):
        screen, items = nav.look()
        if screen is not Screen.REWARD:
            break
        nav._common_step(screen, items)
    assert game.selected == "奇迹水晶" and game.taps[0] == (919, 278) and len(game.taps) == 2


def test_checkin_reward_without_a_real_frame_falls_back():
    """截不到真的画面（没法看单选按钮亮不亮）：不点单选按钮，照旧点 OK；别的「获得奖励」弹窗不受影响。"""
    game = FakeGame("checkin_reward")
    cfg = Config()
    cfg.game.checkin_reward = "crystal"
    nav = GameNavigator(cfg, game, game, game, settle_s=0)
    nav.save_debug = lambda *a: None
    screen, items = nav.look()
    assert nav._common_step(screen, items)
    assert len(game.taps) == 1 and math.dist(game.taps[0][1], (640, 658)) < 25
    game = FakeGame("reward")
    nav = GameNavigator(cfg, game, game, game, settle_s=0)
    screen, items = nav.look()
    assert nav._common_step(screen, items) and game.state == "notice"


def test_checkin_reward_config_is_checked():
    cfg = Config()
    cfg.game.checkin_reward = "gold"
    game = FakeGame("home")
    with pytest.raises(ValueError, match="game.checkin_reward"):
        GameNavigator(cfg, game, game, game)


def test_result_popups_that_never_close_still_fail():
    """弹窗怎么点都关不掉：点够 RESULT_POPUP_TAPS 次后照旧报错，不会一直点下去。"""

    class StuckGame(FakeGame):
        def tap(self, x, y):
            self.taps.append((self.state, (x, y)))

    game = StuckGame("checkin")
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *a: None
    with pytest.raises(NavigationError, match="关不掉结算页上的弹窗"):
        nav._result_items()
    assert len(game.taps) == navigator.RESULT_POPUP_TAPS


def test_choose_random_goes_back_to_song_select():
    game = FakeGame("band_confirm")
    nav = make_nav(game, game, game)
    nav.choose_next_song("current")
    assert game.taps == []
    nav.choose_next_song("random")
    assert [s for s, _ in game.taps] == ["band_confirm", "song_select"]
    assert math.dist(game.taps[-1][1], (966, 660)) < 5


def test_selected_locked_on_band_confirm():
    """在乐队确认页：进得去的歌都解锁了，不用回乐曲选择页看。"""
    game = FakeGame("band_confirm")
    nav = make_nav(game, game, game)
    assert not nav.selected_locked()
    assert game.taps == []

def test_abort_needs_second_confirm():
    """暂停 → 终止 → 二次确认里点按钮行的「终止」（不是同名的标题）。"""
    game = FakeGame("pause")
    nav = make_nav(game, game, game)
    nav.leave_result()
    assert game.state == "band_confirm"
    assert [s for s, _ in game.taps] == ["pause", "abort_confirm"]


class PlayGame(FakeGame):
    """演奏画面（``playing``）：OCR 什么也认不出，右上角有暂停按钮；开场（``intro``，曲名卡片）也认不出，没有暂停按钮。"""

    def read(self, frame, roi=None):
        return [] if frame in ("playing", "intro") else super().read(frame, roi)


def play_nav(monkeypatch, state="playing"):
    monkeypatch.setitem(TRANSITIONS, "playing", [((1240, 38), "pause")])
    monkeypatch.setitem(
        TRANSITIONS, "pause", [*TRANSITIONS["pause"], ((640, 579), "retry_confirm"), ((923, 579), "playing")]
    )
    monkeypatch.setitem(TRANSITIONS, "retry_confirm", [((781, 572), "loading"), ((497, 572), "pause")])
    game = PlayGame(state)
    nav = make_nav(game, game, game)
    nav._in_play = lambda frame: frame == "playing"
    nav.save_debug = lambda *a: None
    return game, nav


def test_retry_live(monkeypatch):
    """首音符同步失败后：暂停 → 重试 → 确认重试，确认弹窗关掉（开始加载）就返回，好尽早开始同步。"""
    game, nav = play_nav(monkeypatch)
    nav.retry_live()
    assert game.state == "loading"
    assert [s for s, _ in game.taps] == ["playing", "pause", "retry_confirm"]
    assert tapped(game, (640, 579), radius=2) == ["pause"]
    assert tapped(game, (781, 572), radius=5) == ["retry_confirm"]  # 按钮行的「重试」，不是同名的标题


def test_retry_live_returns_when_play_screen_back(monkeypatch):
    """确认重试后歌曲立即开始：不做 OCR，一看到暂停按钮就返回（首音符马上就到）。"""
    game, nav = play_nav(monkeypatch)
    monkeypatch.setitem(TRANSITIONS, "retry_confirm", [((781, 572), "playing")])
    looks = []
    look = nav.look
    nav.look = lambda *a, **k: looks.append(game.state) or look(*a, **k)
    nav.retry_live()
    assert game.state == "playing"
    assert [s for s, _ in game.taps] == ["playing", "pause", "retry_confirm"]
    assert looks[-1] == "retry_confirm"  # 点完确认后没有再 OCR


def test_retry_live_without_confirm(monkeypatch):
    """点「重试」后没有弹出确认就直接重新开始：认不出的画面持续 3s 后返回。"""
    game, nav = play_nav(monkeypatch)
    monkeypatch.setitem(TRANSITIONS, "pause", [((640, 579), "loading")])
    fake_clock(monkeypatch, nav)
    nav.retry_live()
    assert game.state == "loading"
    assert [s for s, _ in game.taps] == ["playing", "pause"]


def test_retry_live_options(monkeypatch):
    """重试后又弹出演出前选项设置：和开始时一样点「演出」。"""
    game, nav = play_nav(monkeypatch)
    monkeypatch.setitem(TRANSITIONS, "retry_confirm", [((781, 572), "live_options")])
    nav.retry_live()
    assert game.state == "loading"
    assert [s for s, _ in game.taps] == ["playing", "pause", "retry_confirm", "live_options"]


def test_retry_live_from_pause(monkeypatch):
    """演奏中已经被暂停了（#80）：不点暂停，直接重试。"""
    game, nav = play_nav(monkeypatch, "pause")
    nav.retry_live()
    assert game.state == "loading"
    assert [s for s, _ in game.taps] == ["pause", "retry_confirm"]


def test_retry_live_not_in_play(monkeypatch):
    """不在演奏画面（看不到暂停按钮，如歌已经放完）：什么都不点。"""
    game, nav = play_nav(monkeypatch, "live_clear")
    with pytest.raises(NavigationError, match="不重试"):
        nav.retry_live()
    assert game.taps == []


def test_retry_live_waits_out_intro(monkeypatch):
    """首音符同步被开场的灯光骗了、要重试时还在开场（曲名卡片，看不到暂停按钮）：等演奏画面出来再暂停重试，
    不是这局直接放弃、一个音符都不打。"""
    game, nav = play_nav(monkeypatch, "intro")
    grab, grabs = game.grab, []

    def later():
        grabs.append(game.state)
        if len(grabs) > 5 and game.state == "intro":
            game.state = "playing"
        return grab()

    game.grab = later
    nav.retry_live()
    assert game.state == "loading"
    assert [s for s, _ in game.taps] == ["playing", "pause", "retry_confirm"]


def test_retry_live_intro_never_ends(monkeypatch):
    """一直等不到演奏画面：照旧报错，什么都不点。"""
    game, nav = play_nav(monkeypatch, "intro")
    with pytest.raises(NavigationError, match="不重试"):
        nav.retry_live()
    assert game.taps == []


def test_retry_live_waits_out_slow_loading(monkeypatch):
    """网络慢、进歌加载了很久（#98）：要重试时还在「NOW LOADING」，等完开场的时间还在加载就接着等，
    加载完、开场过去后照常暂停重试，不是这局直接放弃。"""
    game, nav = play_nav(monkeypatch, "loading_tip_lb")
    polls = round(navigator.INTRO_WAIT_S / navigator.INTRO_POLL_S)
    grab, grabs = game.grab, []

    def later():
        grabs.append(game.state)
        if len(grabs) > polls * 1.5 and game.state == "loading_tip_lb":  # 比开场等的还久
            game.state = "intro"
        elif len(grabs) > polls * 2 + 5 and game.state == "intro":  # 加载完时这次快等完了，开场还没过去
            game.state = "playing"
        return grab()

    game.grab = later
    nav.retry_live()
    assert game.state == "loading"
    assert [s for s, _ in game.taps] == ["playing", "pause", "retry_confirm"]


def test_retry_live_loading_never_ends(monkeypatch):
    """一直在加载：等够 LOADING_WAIT_ROUNDS 次后照旧报错，什么都不点。"""
    game, nav = play_nav(monkeypatch, "loading_tip_lb")
    grab, grabs = game.grab, []
    game.grab = lambda: grabs.append(1) or grab()
    with pytest.raises(NavigationError, match="不重试"):
        nav.retry_live()
    assert game.taps == []
    polls = round(navigator.INTRO_WAIT_S / navigator.INTRO_POLL_S)
    assert len(grabs) <= (polls + 1) * navigator.LOADING_WAIT_ROUNDS + 2


def test_retry_live_resumes_when_retry_does_nothing(monkeypatch):
    """点「重试」一直没反应：点「继续」接着放完这首歌（「终止」拿不到演出奖励），再报错。"""
    game, nav = play_nav(monkeypatch)
    monkeypatch.setitem(TRANSITIONS, "pause", [((923, 579), "playing")])
    fake_clock(monkeypatch, nav)
    with pytest.raises(NavigationError, match="重试没有生效"):
        nav.retry_live()
    assert game.state == "playing"
    assert len(tapped(game, (640, 579), radius=2)) >= 2
    assert tapped(game, (356, 579)) == []  # 没点「终止」


def test_retry_live_resumes_when_confirm_does_nothing(monkeypatch):
    """确认重试一直没反应：取消确认弹窗，回到暂停菜单点「继续」，再报错（不点「终止」）。"""
    game, nav = play_nav(monkeypatch)
    monkeypatch.setitem(TRANSITIONS, "retry_confirm", [((497, 572), "pause")])
    fake_clock(monkeypatch, nav)
    with pytest.raises(NavigationError, match="重试没有生效"):
        nav.retry_live()
    assert game.state == "playing"
    assert len(tapped(game, (781, 572), radius=5)) >= 2
    assert tapped(game, (497, 572), radius=5) == ["retry_confirm"]
    assert tapped(game, (356, 579)) == []


def test_stray_retry_confirm_is_cancelled(monkeypatch):
    """别处看到重试确认（演奏已经不管了）：取消，回到暂停菜单按终止走。"""
    game, nav = play_nav(monkeypatch, "retry_confirm")
    nav.leave_result()
    assert game.state == "band_confirm"
    assert [s for s, _ in game.taps] == ["retry_confirm", "pause", "abort_confirm"]
    assert tapped(game, (781, 572), radius=5) == ["abort_confirm"]


class LbGame(FakeGame):
    """乐队确认页 + LB 消耗设置弹窗 / 跳过确认弹窗：消耗数列表只露出 4 行（``top`` 为最大能选几个，超过 3 时上下拖
    才看得全，``scroll`` 为露出的最小一行），按当前选中项画出白色单选按钮，勾上「全部消耗」（``all_on``，今天的次数 ``all_left``
    用完了或持有不到 4 个时勾不上，``all_lock`` 时怎么点都勾不上）也画白色，复选框上面写着「今日剩余N次」、用完了时右边写着「今日次数已用完」
    （``count_text`` 为 False 时都不写，像别的语言那样认不出）。``held`` 为 0 且消耗不为 0 时 LIVE START 弹出恢复 LIVE BOOST
    （``popup``，实机大多直接开始、不消耗），开始的局记在 ``starts``（消耗, 全部消耗）。顶栏和弹窗上的持有数按 ``held``
    改写，``bar`` 指定顶栏的识别结果（模拟读错），``timer`` 为顶栏下一行的恢复倒计时（LB 没满时才有），
    ``setting`` 为弹窗用的截图（活动期间每行还写着「活动pt」「挑战pt」）。``skips`` 为还能跳过几次，跳过消耗的 LB
    记在 ``skipped``。"""

    DIALOGS = {"lb_setting": LB_ALL_CHECK, "skip_confirm": SKIP_ALL_CHECK}  # 弹窗 → 「全部消耗」复选框
    RADIO_X = 315

    def __init__(
        self,
        cost: int,
        held: int = 24,
        popup: bool = True,
        bar: str | None = None,
        timer: str | None = None,
        setting: str = "lb_setting",
        top: int = 3,
        skips: int = 0,
        all_left: int = 1,
        count_text: bool = True,
        all_lock: bool = False,
    ):
        super().__init__("band_confirm")
        self.cost = cost
        self.held = held
        self.popup = popup
        self.bar = bar
        self.timer = timer
        self.setting = setting
        self.top = top
        self.scroll = 0
        self.skips = skips
        self.all_left = all_left
        self.count_text = count_text
        self.all_lock = all_lock
        self.all_on = False
        self.starts: list[tuple[int, bool]] = []
        self.skipped: list[int] = []
        self.drags = 0
        self._drag_y = [0.0, 0.0]

    def rows(self) -> dict[int, int]:
        """露出的各行：消耗 → 单选按钮中心 y（大的在上面）。"""
        return {c: 292 - 56 * (c - self.scroll) for c in range(self.scroll, min(self.scroll + 3, self.top) + 1)}

    def grab(self):
        if self.state not in self.DIALOGS:
            return super().grab()
        w, h = self.size
        img = np.full((h, w, 3), (71, 38, 38), np.uint8)
        lit = [(self.RADIO_X, y) for c, y in self.rows().items() if c == self.cost]
        if self.all_on:
            lit.append(self.DIALOGS[self.state])
        for x, y in lit:
            cv2.circle(img, (x * w // 1280, y * h // 720), 12, (255, 255, 255), -1)
        return img, 0.0

    def read(self, frame, roi=None):
        name = self.state if isinstance(frame, np.ndarray) else frame
        items = load_items(self.setting if name == "lb_setting" else name)
        if name not in ("band_confirm", *self.DIALOGS):
            return items
        bar = f"{self.held}/10" if self.bar is None else self.bar
        texts = {"10": bar, "99": f"{self.held}/99"}
        items = [
            OcrItem(it.x, it.y, it.w, it.h, re.sub(r"还剩\d+次", f"还剩{self.skips}次", texts.get(it.text.rpartition("/")[2], it.text)))
            for it in items
        ]
        if name == "band_confirm":
            if self.timer is not None:
                items.append(OcrItem(1037, 46, 73, 28, self.timer))
            return items
        # 弹窗：消耗数按露出的行重写，「今日剩余N次」「今日次数已用完」按 all_left
        items = [
            it
            for it in items
            if not re.search("已用完|今日剩余", it.text)
            and not (re.fullmatch(r"\d", it.text) and 400 < it.x + it.w / 2 < 470 and 95 < it.cy < 320)
        ]
        items += [OcrItem(424, y - 17, 28, 34, str(c)) for c, y in self.rows().items()]
        if self.count_text and self.all_left:
            items.append(OcrItem(326, 391, 103, 24, f"今日剩余{self.all_left}次"))
        elif self.count_text:
            items.append(OcrItem(572, 419, 130, 17, "今日次数已用完"))
        return items

    def tap(self, x, y):
        p = (x * 1280 / self.size[0], y * 720 / self.size[1])
        here = self.state

        def near(q, r=40):
            return math.dist(p, q) < r

        nxt = None
        if here in self.DIALOGS:
            if near(self.DIALOGS[here], 20) and self.all_left and self.held >= 4 and not self.all_lock:
                self.all_on = not self.all_on
            self.cost = next((c for c, y in self.rows().items() if near((self.RADIO_X, y), 20)), self.cost)
        if here == "band_confirm":
            if near((920, 665)):
                self.scroll = 0
            elif near((780, 664)) and self.skips:
                self.scroll, nxt = 0, "skip_confirm"
            elif near((1140, 648)):
                if self.cost and not self.held and self.popup:
                    nxt = "lb_recover"
                else:
                    self.starts.append((self.cost, self.all_on))
                    if self.all_on:
                        self.all_left, self.all_on = self.all_left - 1, False
        elif here == "skip_confirm":
            if near((497, 657)):
                nxt = "band_confirm"
            elif near((781, 657)):
                spent = min(self.held, 10 if self.all_on else self.cost)
                self.held -= spent
                self.skips -= 1
                self.skipped.append(spent)
                if self.all_on:
                    self.all_left, self.all_on = self.all_left - 1, False
                nxt = "skip_result"
        elif here == "skip_result" and near((1126, 659)):
            nxt = "band_confirm"
        if nxt:
            self.taps.append((here, p))
            self.state = nxt
            return
        super().tap(x, y)

    # 拖消耗数列表：往下拖露出上面更大的，往上拖回到 0
    def down(self, finger, x, y):
        self._drag_y = [y * 720 / self.size[1]] * 2

    def move(self, finger, x, y):
        self._drag_y[1] = y * 720 / self.size[1]

    def up(self, finger):
        dy = self._drag_y[1] - self._drag_y[0]
        if self.state in self.DIALOGS and abs(dy) > 50:
            self.scroll = max(self.top - 3, 0) if dy > 0 else 0
            self.drags += 1

    def flush(self):
        pass


def tapped(game, point, radius=20):
    return [s for s, p in game.taps if math.dist(p, point) < radius]


class RefillGame(LbGame):
    """在 LbGame 上加消耗设置弹窗的「恢复」→ 恢复LIVE BOOST（左边按 ``tab`` 画出选中的分页）→ 确认 → 已恢复。
    ``owned`` 为小型（+1）和普通（+10）LIVE BOOST饮料的持有数（为 0 的那行不显示），每点一次「+」多选一瓶；
    确认弹窗上的恢复数按 ``amount``（默认就是选中的）改写，``preview`` 改写恢复预览，确认后持有数加上选中的。
    ``drop`` 里的 before / after 模拟预览左边 / 右边的数字漏读（实机持有 1 时白色的「1」读不出来）。"""

    DRINK_Y = {1: 212, 10: 354}
    TABS = {"道具": (85, 146), "星钻": (72, 217), "观看广告": (72, 285)}

    def __init__(self, cost: int, held: int, owned=(24, 5), tab="道具", amount=None, preview=None, drop=(), **kw):
        super().__init__(cost, held, popup=False, **kw)
        self.owned = dict(zip((1, 10), owned))
        self.chosen = {1: 0, 10: 0}
        self.tab = tab
        self.amount = amount
        self.preview = preview
        self.drop = drop

    def gain(self) -> int:
        return sum(lb * n for lb, n in self.chosen.items())

    def grab(self):
        if self.state != "lb_recover_drinks":
            return super().grab()
        w, h = self.size
        img = np.full((h, w, 3), (71, 38, 38), np.uint8)
        for name, (x, y) in self.TABS.items():
            color = (176, 162, 84) if name == self.tab else (139, 84, 70)
            cv2.rectangle(img, ((x - 40) * w // 1280, (y - 25) * h // 720), ((x + 40) * w // 1280, (y + 25) * h // 720), color, -1)
        return img, 0.0

    def read(self, frame, roi=None):
        if isinstance(frame, np.ndarray):
            frame = self.state
        if frame == "lb_recover_drinks":
            items = []
            for it in load_items(frame):
                lb = 1 if it.y < 250 else 10
                if it.text.endswith("饮料") or "/" in it.text or it.text == "X":
                    if not self.owned[lb] and not self.chosen[lb]:
                        continue  # 没有的饮料不显示
                    if "/" in it.text:
                        it = OcrItem(it.x, it.y, it.w, it.h, f"{self.chosen[lb]}/{self.owned[lb]}")
                elif it.text == "3":
                    side = "before" if it.x < 760 else "after"
                    if side in self.drop:
                        continue
                    after = self.held + self.gain() if self.preview is None else self.preview
                    it = OcrItem(it.x, it.y, it.w, it.h, str(self.held if side == "before" else after))
                items.append(it)
            return items
        if frame == "lb_recover_confirm":
            n = self.gain() if self.amount is None else self.amount
            return [OcrItem(it.x, it.y, it.w, it.h, it.text.replace("恢复1点", f"恢复{n}点")) for it in load_items(frame)]
        return super().read(frame, roi)

    def tap(self, x, y):
        p = (x * 1280 / self.size[0], y * 720 / self.size[1])
        here = self.state

        def near(q, r=20):
            return math.dist(p, q) < r

        nxt = None
        if here == "lb_setting" and near((940, 575)):
            nxt = "lb_recover_drinks"
        elif here == "lb_recover_drinks":
            for lb, y0 in self.DRINK_Y.items():
                if near((910, y0)) and self.chosen[lb] < self.owned[lb]:
                    self.chosen[lb] += 1
            self.tab = next((t for t, q in self.TABS.items() if near(q, 40)), self.tab)
            if near((782, 663), 40) and self.gain():
                nxt = "lb_recover_confirm"
            elif near((498, 663), 40):
                self.chosen = {1: 0, 10: 0}
                nxt = "lb_setting"
        elif here == "lb_recover_confirm":
            if near((782, 572), 40):
                self.held += self.gain()
                self.owned = {lb: self.owned[lb] - n for lb, n in self.chosen.items()}
                self.chosen = {1: 0, 10: 0}
                nxt = "lb_recovered"
            elif near((497, 572), 40):
                nxt = "lb_recover_drinks"
        elif here == "lb_recovered" and near((640, 570), 40):
            nxt = "lb_setting"
        if here in ("lb_recover_drinks", "lb_recover_confirm", "lb_recovered") or nxt:
            self.taps.append((here, p))
            self.state = nxt or here
            return
        super().tap(x, y)


@pytest.mark.parametrize("held", [0, 2, 3, 5])
@pytest.mark.parametrize("small", [24, 0])
def test_refill_uses_unlocked_cost(monkeypatch, held, small):
    game = RefillGame(cost=3, held=held, top=3, owned=(small, 5))
    nav = refill_nav(game, cost=5, trial=True)
    fake_clock(monkeypatch, nav)
    nav.start_live("stop")
    assert nav._refilled == (0 if held >= 3 else 3 - held if small else 10)


def test_refill_timeout_keeps_reservation(monkeypatch):
    game = RefillGame(cost=3, held=0)
    nav = refill_nav(game, limit=5, trial=True)
    fake_clock(monkeypatch, nav)
    grab = game.grab

    def interrupt():
        if game.state == "lb_recovered":
            raise TimeoutError
        return grab()

    game.grab = interrupt
    with pytest.raises(TimeoutError):
        nav.start_live()
    assert nav._refill_left == 2 and not nav._can_refill()
    assert nav.refill_remaining == 0


def refill_nav(game, limit=0, cost=3, trial=False):
    cfg = Config()
    cfg.game.difficulty = "expert"
    cfg.game.lb_cost = cost
    cfg.game.lb_refill = True
    cfg.game.lb_refill_limit = limit
    cfg.loop.trial = trial
    nav = GameNavigator(cfg, game, game, game, settle_s=0)
    nav._in_trial = trial  # 已从试炼选曲页进入共用的乐队确认页
    nav._sleep = lambda s: None
    return nav


def never_paid(game):
    """星钻、观看广告分页一次都没点过。"""
    return not tapped(game, RefillGame.TABS["星钻"], 40) and not tapped(game, RefillGame.TABS["观看广告"], 40)


def test_plan_refill():
    def drinks(*owned):
        return [LbDrink("", lb, 0, n, y) for (lb, n), y in zip(owned, (212, 354))]

    assert navigator.plan_refill(drinks((1, 24), (10, 5)), 3, None) == [3, 0]  # 先用小的
    assert navigator.plan_refill(drinks((1, 2), (10, 5)), 3, None) == [2, 1]  # 小的不够再用大的
    assert navigator.plan_refill(drinks((10, 5)), 3, None) == [1]
    assert navigator.plan_refill(drinks((10, 5)), 3, 9) == [0]  # 额度不够一瓶大的
    assert navigator.plan_refill(drinks((1, 24), (10, 5)), 3, 2) == [2, 0]  # 只补到额度
    assert navigator.plan_refill(drinks((1, 0), (10, 0)), 3, None) == [0, 0]
    assert navigator.plan_refill([LbDrink("", 1, 2, 3, 212)], 3, None) == [1]  # 已经选了 2 瓶


@pytest.mark.parametrize("trial", [False, True])
def test_refill_when_short(trial):
    """持有少于每局消耗时从消耗设置进去，在「道具」页用小型饮料补够，再按配置的消耗开始。"""
    game = RefillGame(cost=3, held=1)
    nav = refill_nav(game, trial=trial)
    nav.start_live()
    assert game.state == "loading" and game.cost == 3
    assert game.held == 3 and game.owned == {1: 22, 10: 5}
    assert tapped(game, (910, 212)) == ["lb_recover_drinks"] * 2
    assert tapped(game, (782, 572)) == ["lb_recover_confirm"]  # 确认恢复
    assert tapped(game, (640, 570)) == ["lb_recovered"]
    assert never_paid(game)
    assert nav._refilled == 2 and not nav._refill_out
    # 持有够了不再打开弹窗
    game.state = "band_confirm"
    game.taps.clear()
    nav.start_live()
    assert [s for s, _ in game.taps] == ["band_confirm", "live_options"]


def test_refill_keeps_going_until_limit():
    game = RefillGame(cost=3, held=0)
    nav = refill_nav(game, limit=5)
    nav.start_live()
    assert game.held == 3 and nav._refill_left == 2
    game.state, game.held = "band_confirm", 0  # 打完一局用掉了
    nav.start_live()
    assert game.held == 2 and nav._refilled == 5 and nav._refill_out  # 只补到上限
    assert game.owned == {1: 19, 10: 5}
    game.state, game.held = "band_confirm", 0
    game.taps.clear()
    nav.start_live()
    assert game.state == "loading" and not tapped(game, (920, 665))  # 到上限后不再打开消耗设置
    assert never_paid(game)


def test_refill_unlimited_uses_big_drinks_after_small():
    game = RefillGame(cost=3, held=0, owned=(1, 2))
    nav = refill_nav(game)
    nav.start_live()
    assert game.held == 11 and game.owned == {1: 0, 10: 1}
    for _ in range(3):  # 11 → 8 → 5 → 2，持有 2 时再补一瓶大的
        game.state, game.held = "band_confirm", game.held - 3
        nav.start_live()
    assert game.held == 12 and game.owned == {1: 0, 10: 0}
    game.state, game.held = "band_confirm", 0
    nav.start_live()
    assert nav._refill_out and game.state == "loading"  # 道具用完，照原来的方式继续
    assert tapped(game, (498, 663)) == ["lb_recover_drinks"]  # 没有饮料时点取消
    assert never_paid(game)


def test_refill_out_then_stop():
    """清体力：道具里没有饮料时点取消，持有 0 就停下（LbExhausted），之后不再打开恢复。"""
    game = RefillGame(cost=3, held=0, owned=(0, 0))
    nav = refill_nav(game)
    with pytest.raises(LbExhausted):
        nav.start_live("stop")
    assert nav._refill_out and game.state == "band_confirm"
    assert tapped(game, (498, 663)) == ["lb_recover_drinks"]
    assert not tapped(game, (782, 663), 100)  # 没点 OK


@pytest.mark.parametrize("tab", ["星钻", "观看广告"])
def test_refill_never_on_other_tabs(tab):
    game = RefillGame(cost=3, held=0, tab=tab)
    nav = refill_nav(game)
    with pytest.raises(LbExhausted):
        nav.start_live("stop")
    assert game.held == 0 and nav._refill_out
    assert not [s for s, p in game.taps if s == "lb_recover_drinks" and not math.dist(p, (498, 663)) < 20]  # 只点了取消
    assert never_paid(game)


def test_refill_cancels_on_preview_mismatch():
    game = RefillGame(cost=3, held=0, preview=13)
    nav = refill_nav(game)
    nav.start_live()
    assert game.held == 0 and nav._refill_out and game.state == "loading"
    assert not tapped(game, (782, 663), 40)  # 预览对不上不点 OK
    assert game.chosen == {1: 0, 10: 0}  # 取消后选的都作废了


def test_refill_preview_missing_held_digit():
    """实机：持有 1 时预览「1 ▶ 3」只读到 3，用消耗设置弹窗上的持有数核对。"""
    game = RefillGame(cost=3, held=1, drop=("before",))
    nav = refill_nav(game)
    nav.start_live()
    assert game.held == 3 and nav._refilled == 2 and not nav._refill_out
    assert never_paid(game)


@pytest.mark.parametrize("drop, preview", [(("before",), 4), (("after",), None)])
def test_refill_cancels_on_unreadable_preview(drop, preview):
    game = RefillGame(cost=3, held=1, drop=drop, preview=preview)
    nav = refill_nav(game)
    nav.start_live()
    assert game.held == 1 and nav._refill_out and game.state == "loading"
    assert not tapped(game, (782, 663), 40)


def test_refill_cancels_on_confirm_mismatch():
    game = RefillGame(cost=3, held=0, amount=30)
    nav = refill_nav(game)
    nav.start_live()
    assert game.held == 0 and nav._refill_out and game.state == "loading"
    assert tapped(game, (497, 572)) == ["lb_recover_confirm"]  # 确认弹窗点取消
    assert not tapped(game, (782, 572))
    assert never_paid(game)


def test_refill_after_live_start_popup():
    """点 LIVE START 弹出恢复窗口（顶栏读多了）：取消后从消耗设置进去用道具补充，再开始。"""
    game = RefillGame(cost=3, held=0, bar="5/10")
    game.popup = True
    nav = refill_nav(game)
    nav.start_live()
    assert game.state == "loading" and game.held == 3 and game.cost == 3
    assert tapped(game, (498, 663))[0] == "lb_recover"
    assert never_paid(game)


def test_refill_off_never_recovers():
    game = RefillGame(cost=3, held=0)
    nav = make_nav(game, game, game)
    nav.cfg.game.lb_cost = 3
    with pytest.raises(LbExhausted):
        nav.start_live("stop")
    assert not tapped(game, (940, 575), 60) and game.held == 0


def test_slow_lb_confirm_only_taps_ok_once(monkeypatch):
    game = LbGame(cost=3, held=3)
    nav = make_nav(game, game, game)
    now = fake_clock(monkeypatch, nav)
    grab, tap = game.grab, game.tap
    pending = []

    def delayed_tap(x, y):
        tap(x, y)
        if game.state == "band_confirm":
            pending.append(now[0])
            game.state = "lb_setting"

    def delayed_grab():
        if pending and now[0] - pending[0] >= 5:
            game.state = "band_confirm"
        return grab()

    game.tap, game.grab = delayed_tap, delayed_grab
    assert nav.set_lb_cost(3) == 3
    assert len(pending) == 1


def test_set_lb_cost_once():
    game = LbGame(cost=0)
    nav = make_nav(game, game, game)
    nav.cfg.game.lb_cost = 3
    nav.start_live()
    assert game.cost == 3 and game.state == "loading"
    assert [s for s, _ in game.taps] == ["band_confirm", "lb_setting", "lb_setting", "band_confirm", "live_options"]
    # 设置过一次后不再打开弹窗
    game.state = "band_confirm"
    game.taps.clear()
    nav.start_live()
    assert [s for s, _ in game.taps] == ["band_confirm", "live_options"]


def test_set_lb_cost_during_event():
    """活动期间 LB 消耗设置弹窗上也有「挑战pt」，不能当成挑战pt消耗设置。"""
    game = LbGame(cost=0, held=8, setting="lb_setting_event")
    nav = make_nav(game, game, game)
    nav.cfg.game.lb_cost = 3
    nav.start_live()
    assert game.cost == 3 and game.state == "loading"
    assert [s for s, _ in game.taps] == ["band_confirm", "lb_setting", "lb_setting", "band_confirm", "live_options"]


def test_lb_recover_is_cancelled_and_falls_back_to_zero():
    game = LbGame(cost=3, held=0)
    nav = make_nav(game, game, game)
    nav.cfg.game.lb_cost = 3
    nav.start_live()
    assert game.cost == 0 and game.state == "loading"
    assert tapped(game, (498, 663)) == ["lb_recover"]  # 取消
    assert not any(math.dist(p, (782, 663)) < 100 for s, p in game.taps if s == "lb_recover")  # 绝不点 OK
    # 之后一段时间内直接消耗 0，不再反复弹恢复窗口
    game.state = "band_confirm"
    game.taps.clear()
    nav.start_live()
    assert game.cost == 0 and game.state == "loading" and "lb_recover" not in [s for s, _ in game.taps]


def test_lb_retries_configured_cost_later(monkeypatch):
    game = LbGame(cost=3, held=0)
    nav = make_nav(game, game, game)
    nav.cfg.game.lb_cost = 3
    now = fake_clock(monkeypatch, nav)
    nav.start_live()
    assert game.cost == 0
    # 30 分钟后（LB 已自然恢复）再按配置改回 3
    now[0] += navigator.LB_EMPTY_RETRY_S
    game.state = "band_confirm"
    game.held = 1
    nav.start_live()
    assert game.cost == 3 and game.state == "loading"


def test_rank_up_retries_configured_cost():
    game = LbGame(cost=3, held=0)
    nav = make_nav(game, game, game)
    nav.cfg.game.lb_cost = 3
    nav.start_live()
    assert game.cost == 0
    # 玩家升级时 LB 回满
    game.state = "rank_up"
    game.held = 24
    nav._common_step(*nav.look())
    game.state = "band_confirm"
    nav.start_live()
    assert game.cost == 3 and game.state == "loading"


def test_lb_recover_stops_when_asked():
    game = LbGame(cost=3, held=0, bar="")  # 顶栏没读出来，靠恢复窗口兜底
    nav = make_nav(game, game, game)
    nav.cfg.game.lb_cost = 3
    with pytest.raises(LbExhausted):
        nav.start_live("stop")
    assert game.state == "band_confirm" and game.cost == 3
    assert tapped(game, (498, 663)) == ["lb_recover"]


def test_lb_stop_checks_held_before_start():
    """实机持有 0 时点 LIVE START 不弹恢复窗口、直接开始（不消耗），所以清体力要先看顶栏的持有数。"""
    game = LbGame(cost=3, held=0, popup=False)
    nav = make_nav(game, game, game)
    nav.cfg.game.lb_cost = 3
    with pytest.raises(LbExhausted):
        nav.start_live("stop")
    assert game.state == "band_confirm" and game.cost == 3
    assert not tapped(game, (1140, 648))  # 没点 LIVE START
    assert tapped(game, (920, 665)) == ["band_confirm"]  # 打开消耗设置弹窗核对过
    # 不清体力时照常开始
    game.taps.clear()
    nav.start_live()
    assert game.state == "loading"


def test_lb_stop_rechecks_misread_bar():
    game = LbGame(cost=3, held=4, bar="0/10")  # 顶栏把 10/10 漏读成 0/10 之类
    nav = make_nav(game, game, game)
    nav.cfg.game.lb_cost = 3
    nav.start_live("stop")
    assert game.state == "loading"
    assert tapped(game, (920, 665)) == ["band_confirm"]  # 核对时已设好消耗，不再打开第二次


def test_lb_status_reads_bar_and_timer():
    """挂机等 LB 恢复：读顶栏的持有数和恢复倒计时，不点任何东西；``check`` 时打开消耗设置弹窗核对（顺便设好消耗）。"""
    game = LbGame(cost=0, held=2, timer="©15:24")
    nav = make_nav(game, game, game)
    nav.cfg.game.lb_cost = 3
    assert nav.lb_status() == (2, 924)
    assert not game.taps
    game.bar = "3/10"  # 顶栏读多了
    assert nav.lb_status() == (3, 924)
    assert nav.lb_status(check=True) == (2, 924)
    assert game.cost == 3 and game.state == "band_confirm"
    assert tapped(game, (920, 665)) == ["band_confirm"]
    assert not tapped(game, (1140, 648))  # 没点 LIVE START
    assert not tapped(game, (920, 575), radius=60)  # 弹窗里的「恢复」绝不点


def test_lb_status_falls_back_to_popup():
    game = LbGame(cost=3, held=5, bar="")  # 顶栏漏读
    nav = make_nav(game, game, game)
    nav.cfg.game.lb_cost = 3
    assert nav.lb_status() == (5, None)
    assert tapped(game, (920, 665)) == ["band_confirm"] and game.state == "band_confirm"
    game.state = "song_select"
    nav.save_debug = lambda *a: None
    with pytest.raises(NavigationError, match="不在乐队确认页"):
        nav.lb_status()


def test_lb_auto_follows_held(monkeypatch):
    """挂机消耗 0（auto）：持有 LB 时每局消耗 1，没有时消耗 0；顶栏的持有数和当前设置对得上就不开弹窗。"""
    game = LbGame(cost=3, held=5)
    nav = make_nav(game, game, game)
    nav.cfg.game.lb_cost = 0
    now = fake_clock(monkeypatch, nav)

    def start(held, bar=None):
        game.state, game.held, game.bar = "band_confirm", held, bar
        game.taps.clear()
        nav.start_live("auto")
        assert game.state == "loading"
        return tapped(game, (920, 665))  # 打开消耗设置弹窗的次数

    assert start(5) == ["band_confirm"] and game.cost == 1
    assert start(4) == [] and game.cost == 1
    assert start(0) == ["band_confirm"] and game.cost == 0  # 用完了改为 0，不弹恢复窗口
    assert "lb_recover" not in [s for s, _ in game.taps]
    assert start(0) == [] and game.cost == 0
    assert start(1) == ["band_confirm"] and game.cost == 1  # 恢复了一个
    # 顶栏读错（实际 4 个却读成 0）：弹窗上看到有 LB，照样消耗 1
    assert start(4, bar="0/10") == ["band_confirm"] and game.cost == 1
    # 顶栏读多了（实际 0 个）：弹窗核对后改为 0
    game.cost = 0
    nav._lb_cost = 0
    assert start(0, bar="2/10") == ["band_confirm"] and game.cost == 0
    # 顶栏没读出来、已经按 0 打着：过了 LB_EMPTY_RETRY_S 才开弹窗看一次
    nav._lb_empty_at = now[0]
    assert start(3, bar="") == [] and game.cost == 0
    now[0] += navigator.LB_EMPTY_RETRY_S
    assert start(3, bar="") == ["band_confirm"] and game.cost == 1
    assert not tapped(game, (920, 575), radius=60)  # 弹窗里的「恢复」绝不点


def test_lb_auto_recover_popup_falls_back_to_zero():
    """auto 时顶栏没读出来、持有 0 点 LIVE START 弹出恢复窗口：点取消，改为消耗 0 接着打，不用道具。"""
    game = LbGame(cost=1, held=0, bar="")
    nav = make_nav(game, game, game)
    nav.cfg.game.lb_cost = 0
    nav.cfg.game.lb_refill = True
    nav._lb_cost = 1
    nav.start_live("auto")
    assert game.state == "loading" and game.cost == 0
    assert tapped(game, (498, 663)) == ["lb_recover"]
    assert not tapped(game, (940, 575), 60)
    assert nav._lb_empty_at is not None


def test_lb_recover_cancelled_while_navigating():
    game = FakeGame("lb_recover")
    nav = make_nav(game, game, game)
    nav.ensure_band_confirm()
    assert game.state == "band_confirm" and tapped(game, (498, 663)) == ["lb_recover"]


@pytest.mark.parametrize(
    "held, top, all_ok, want",
    [
        (0, 3, True, (0, False)),
        (2, 3, True, (2, False)),
        (6, 3, True, (3, False)),  # 一局局消耗 2 局打完，「全部消耗」只省 1 局
        (7, 3, True, (3, True)),  # 3 局 → 1 局
        (7, 3, False, (3, False)),  # 今天用过了
        (9, 5, True, (5, False)),
        (10, 5, True, (5, True)),  # 持有 10 个（「全部消耗」最多就消耗 10 个）
        (24, 4, True, (4, True)),
    ],
)
def test_lb_auto_cost(held, top, all_ok, want):
    assert navigator.lb_auto_cost(held, top, all_ok) == want


def lb_clock(monkeypatch, nav):
    """导航里的等待改为推进假时钟；拖列表结束时的停顿（不可打断的 time.sleep）跳过。"""
    now = [1000.0]
    monkeypatch.setattr(navigator.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(navigator.time, "sleep", lambda s: None)

    def sleep(s):
        now[0] += s

    nav._sleep = sleep
    return now


def lb_nav(monkeypatch, game, store=None, **game_cfg):
    nav = make_nav(game, game, game)
    for key, value in game_cfg.items():
        setattr(nav.cfg.game, key, value)
    nav.store = store
    lb_clock(monkeypatch, nav)
    return nav


def next_live(game, held=None):
    game.state = "band_confirm"
    game.taps.clear()
    if held is not None:
        game.held = held


def test_set_lb_cost_above_three_drags_list(monkeypatch):
    """每局消耗 4、5（T.G.W CARD 10、14 级解锁）：列表只露出 4 行，往下拖露出上面更大的再选。"""
    game = LbGame(cost=0, top=5)
    nav = lb_nav(monkeypatch, game, lb_cost=4)
    nav.start_live()
    assert game.starts == [(4, False)] and game.state == "loading"
    assert game.drags == 1 and nav._lb_top == 5


def test_set_lb_cost_capped_when_locked(monkeypatch):
    """设置的消耗还没解锁（拖过列表最大也只有 3）：按能选的最大值消耗。"""
    game = LbGame(cost=0, top=3)
    nav = lb_nav(monkeypatch, game, lb_cost=5)
    nav.start_live()
    assert game.starts == [(3, False)] and nav._lb_top == 3


@pytest.mark.parametrize("top", [3, 4, 5])
def test_idle_auto_waits_before_first_and_next_live(monkeypatch, top):
    game = LbGame(cost=0, held=top - 1, top=top)
    nav = lb_nav(monkeypatch, game, lb_auto=True)
    nav.cfg.loop.wait_lb = True
    with pytest.raises(LbExhausted):
        nav.start_live("stop")
    assert game.state == "band_confirm" and not game.starts
    assert nav.effective_lb_cost(5) == top
    next_live(game, held=top)
    nav.start_live("stop")
    next_live(game, held=1)
    with pytest.raises(LbExhausted):
        nav.start_live("stop")
    assert game.starts == [(top, False)] and not tapped(game, (1140, 648))
    nav.cfg.loop.wait_lb = False  # 普通清体力仍会用完余量
    nav.start_live("stop")
    assert game.starts[-1] == (1, False)


def test_idle_auto_skip_waits_for_full_round(monkeypatch):
    game = LbGame(cost=0, held=3, top=4, skips=2)
    nav = lb_nav(monkeypatch, game, lb_auto=True)
    nav.cfg.loop.wait_lb = True
    with pytest.raises(LbExhausted):
        nav.skip_live("stop")
    assert game.state == "band_confirm" and game.skips == 2 and not game.skipped
    game.held = 4
    assert nav.skip_live("stop") and game.skipped == [4]


def test_lb_auto_picks_max_and_all_until_used_up(monkeypatch, tmp_path):
    """自动选消耗：持有 10 个以上时用「全部消耗」（每次记在 state.json），弹窗上写着今天的次数用完了就记下来、
    当天不再用，按能选的最大值消耗；顶栏的持有数算出来的选择和现在的一样就不开弹窗。"""
    store = RecordStore(tmp_path)
    game = LbGame(cost=0, held=24, top=4)
    nav = lb_nav(monkeypatch, game, store, lb_auto=True)
    pkg = nav.cfg.device.package
    nav.start_live()
    assert game.starts == [(4, True)] and game.all_left == 0
    assert store.lb_all_uses(pkg, game_day()) == 1 and store.lb_all_used(pkg) is None
    next_live(game, held=14)
    nav.start_live()
    assert game.starts[-1] == (4, False) and not tapped(game, LB_ALL_CHECK)
    assert store.lb_all_used(pkg) == game_day()
    next_live(game, held=10)
    nav.start_live()
    assert game.starts[-1] == (4, False) and not tapped(game, (920, 665))  # 没打开弹窗


def test_lb_auto_follows_held_and_stops_when_empty(monkeypatch):
    game = LbGame(cost=3, held=2, top=3)
    nav = lb_nav(monkeypatch, game, lb_auto=True)
    nav.start_live("stop")
    assert game.starts == [(2, False)]  # 不够一局最大消耗：全部消耗掉
    next_live(game, held=7)  # 一局局消耗要 3 局，「全部消耗」1 局
    nav.start_live("stop")
    assert game.starts[-1] == (3, True)
    next_live(game, held=0)
    with pytest.raises(LbExhausted):
        nav.start_live("stop")
    assert game.state == "band_confirm" and not tapped(game, (1140, 648))
    nav.start_live()  # 不清体力时消耗 0 接着打
    assert game.starts[-1] == (0, False)


def test_lb_auto_all_used_elsewhere(monkeypatch, tmp_path):
    """弹窗上写着今天的「全部消耗」已用完（别处用过了）：不勾，记下来。"""
    store = RecordStore(tmp_path)
    game = LbGame(cost=0, held=10, top=3, all_left=0)
    nav = lb_nav(monkeypatch, game, store, lb_auto=True)
    nav.start_live()
    assert game.starts == [(3, False)] and not tapped(game, LB_ALL_CHECK)
    assert store.lb_all_used(nav.cfg.device.package) == game_day()


def test_lb_auto_all_several_times_a_day(monkeypatch, tmp_path):
    """「全部消耗」每天能用几次看月卡（最高档 5 次，#93）：用到弹窗上写着今天的次数用完为止。"""
    store = RecordStore(tmp_path)
    game = LbGame(cost=0, held=24, top=4, all_left=5)
    nav = lb_nav(monkeypatch, game, store, lb_auto=True)
    pkg = nav.cfg.device.package
    for n in range(1, 6):
        next_live(game, held=24)
        nav.start_live()
        assert game.starts[-1] == (4, True) and store.lb_all_uses(pkg, game_day()) == n
    assert store.lb_all_used(pkg) is None
    next_live(game, held=24)
    nav.start_live()
    assert game.starts[-1] == (4, False) and not tapped(game, LB_ALL_CHECK)
    assert store.lb_all_used(pkg) == game_day() and store.lb_all_uses(pkg, game_day()) == 5


def test_lb_auto_all_cannot_tick_after_use(monkeypatch, tmp_path):
    """认不出「今日次数已用完」（别的语言）：今天用过之后勾不上，当作次数用完了记下来，下次运行也不再试。"""
    store = RecordStore(tmp_path)
    game = LbGame(cost=0, held=24, top=4, count_text=False)
    nav = lb_nav(monkeypatch, game, store, lb_auto=True)
    nav.start_live()
    next_live(game, held=24)
    nav.start_live()
    assert game.starts == [(4, True), (4, False)] and len(tapped(game, LB_ALL_CHECK)) == 2
    assert store.lb_all_used(nav.cfg.device.package) == game_day()
    next_live(game, held=24)
    nav = lb_nav(monkeypatch, game, store, lb_auto=True)
    nav.start_live()
    assert game.starts[-1] == (4, False) and not tapped(game, LB_ALL_CHECK)


def test_lb_auto_all_cannot_tick_unused(monkeypatch, tmp_path):
    """今天没用过就勾不上（在游戏里手动用完了，又认不出那行字）：这次运行不再试，不记下来。"""
    store = RecordStore(tmp_path)
    game = LbGame(cost=0, held=24, top=4, all_left=0, count_text=False)
    nav = lb_nav(monkeypatch, game, store, lb_auto=True)
    nav.start_live()
    assert game.starts == [(4, False)] and len(tapped(game, LB_ALL_CHECK)) == 2
    assert store.lb_all_used(nav.cfg.device.package) is None
    next_live(game, held=24)
    nav.start_live()
    assert game.starts[-1] == (4, False) and not tapped(game, LB_ALL_CHECK)


def test_lb_auto_skips_check_when_used_today(monkeypatch, tmp_path):
    """记着今天用完了、弹窗上又认不出还剩几次（别的语言）：不去勾。"""
    store = RecordStore(tmp_path)
    game = LbGame(cost=0, held=7, top=3, count_text=False)
    nav = lb_nav(monkeypatch, game, store, lb_auto=True)
    store.set_lb_all_used(nav.cfg.device.package, game_day())
    nav.start_live()
    assert game.starts == [(3, False)] and not tapped(game, LB_ALL_CHECK)


def test_lb_auto_all_left_overrides_stale_used(monkeypatch, tmp_path):
    """记着今天用完了（旧版本按 23:00 换日记的），弹窗上却写着「今日剩余1次」：记录不算数，照样勾上。"""
    store = RecordStore(tmp_path)
    game = LbGame(cost=0, held=24, top=4)
    nav = lb_nav(monkeypatch, game, store, lb_auto=True)
    pkg = nav.cfg.device.package
    store.set_lb_all_used(pkg, game_day())
    nav.start_live()
    assert game.starts == [(4, True)] and game.all_left == 0
    assert store.lb_all_uses(pkg, game_day()) == 1
    next_live(game, held=14)
    nav.start_live()  # 这回真用完了：弹窗上写着「今日次数已用完」，重新记下
    assert game.starts[-1] == (4, False) and not tapped(game, LB_ALL_CHECK)
    assert store.lb_all_used(pkg) == game_day()


def test_lb_auto_all_left_but_cannot_tick(monkeypatch, tmp_path):
    """弹窗上写着还剩次数却勾不上：不当成次数用完了记下来，这次运行也不每局都去点。"""
    store = RecordStore(tmp_path)
    game = LbGame(cost=0, held=24, top=4, all_lock=True)
    nav = lb_nav(monkeypatch, game, store, lb_auto=True)
    pkg = nav.cfg.device.package
    store.set_lb_all_used(pkg, game_day())
    nav.start_live()
    assert game.starts == [(4, False)] and len(tapped(game, LB_ALL_CHECK)) == 2
    assert store.lb_all_used(pkg) is None
    for held in (20, 16):
        next_live(game, held=held)
        nav.start_live()
        assert game.starts[-1] == (4, False) and not tapped(game, LB_ALL_CHECK)


def test_skip_live_until_used_up(monkeypatch):
    """使用跳过：乐队确认页还有跳过次数时跳过（在确认弹窗里选好消耗），次数用完了才演奏。"""
    game = LbGame(cost=0, held=8, skips=2)
    nav = lb_nav(monkeypatch, game, lb_cost=3)
    assert nav.skip_live() and game.skipped == [3] and game.state == "band_confirm"
    assert nav.skip_live() and game.skipped == [3, 3] and game.skips == 0
    game.taps.clear()
    assert not nav.skip_live() and not game.taps
    nav.start_live()
    assert game.starts == [(3, False)] and game.state == "loading"


def test_skip_live_closes_when_lb_empty(monkeypatch):
    game = LbGame(cost=3, held=0, skips=2)
    nav = lb_nav(monkeypatch, game, lb_cost=3)
    assert not nav.skip_live() and not game.taps  # 顶栏持有 0：不打开确认弹窗
    game.bar = ""  # 顶栏没读出来：弹窗里看到持有 0 点「关闭」
    assert not nav.skip_live()
    assert game.state == "band_confirm" and game.skips == 2 and not game.skipped
    assert tapped(game, (497, 657)) == ["skip_confirm"]  # 关闭


@pytest.mark.parametrize("cost", [None, 0])
def test_skip_live_needs_lb_cost(monkeypatch, cost):
    """不改消耗设置、或者每局消耗 0 时不跳过（跳过不消耗 LB 就白用了次数）。"""
    game = LbGame(cost=3, held=8, skips=2)
    nav = lb_nav(monkeypatch, game, lb_cost=cost)
    assert not nav.skip_live() and not game.taps


def test_skip_live_auto_uses_all(monkeypatch, tmp_path):
    store = RecordStore(tmp_path)
    game = LbGame(cost=0, held=10, skips=2)
    nav = lb_nav(monkeypatch, game, store, lb_auto=True)
    assert nav.skip_live() and game.skipped == [10] and game.held == 0
    assert tapped(game, SKIP_ALL_CHECK) == ["skip_confirm"]
    assert store.lb_all_uses(nav.cfg.device.package, game_day()) == 1
    assert not nav.skip_live() and game.skips == 1  # LB 用完了：关闭，不跳过


def test_skip_live_idle_zero_cost(monkeypatch):
    """挂机每局消耗 0（有 LB 就每局消耗 1 个）：跳过也消耗 1 个。"""
    game = LbGame(cost=0, held=3, skips=1)
    nav = lb_nav(monkeypatch, game, lb_cost=0)
    assert nav.skip_live("auto") and game.skipped == [1]


def test_skip_live_not_in_challenge(monkeypatch):
    game = LbGame(cost=3, held=8, skips=2)
    nav = lb_nav(monkeypatch, game, lb_cost=3)
    nav.challenge = True
    assert not nav.skip_live() and not game.taps


def test_invalid_lb_cost():
    cfg = Config()
    cfg.game.lb_cost = 6
    with pytest.raises(ValueError):
        GameNavigator(cfg, None, None, None)


def test_jackets_loaded_in_background():
    """封面在后台加载时，第一次用到才等它；等的时候可以停止，加载出错在用到的地方抛出。"""
    future = Future()
    nav = GameNavigator(Config(), None, None, None, jackets=future)
    threading.Timer(0.05, future.set_result, ["matcher"]).start()
    assert nav.jackets == "matcher" and nav.jackets == "matcher"
    stop = threading.Event()
    nav = GameNavigator(Config(), None, None, None, stop=stop, jackets=Future())
    stop.set()
    with pytest.raises(NavigationError, match="已停止"):
        nav.jackets
    future = Future()
    future.set_exception(OSError("disk full"))
    with pytest.raises(OSError):
        GameNavigator(Config(), None, None, None, jackets=future).jackets
    assert GameNavigator(Config(), None, None, None).jackets is None


def test_date_change_on_live_start(monkeypatch):
    game = FakeGame("band_confirm")
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *args: pytest.fail("正常换日不应留图")
    with monkeypatch.context() as m:
        m.setitem(TRANSITIONS, "band_confirm", [((1140, 648), "date_change")])
        with pytest.raises(GameDateChanged):
            nav.start_live()
    assert game.state == "title"
    nav.ensure_band_confirm()
    nav.start_live()
    assert game.state == "loading"


def test_relogin_after_date_change():
    """日期变更 → 标题 → 登录奖励 → 获得奖励 → 公告 → 主界面 → 演出首页 → 乐曲选择 → 乐队确认。"""
    game = FakeGame("date_change")
    nav = make_nav(game, game, game)
    nav.ensure_band_confirm()
    assert game.state == "band_confirm"
    assert [s for s, _ in game.taps] == [
        "date_change",
        "title",
        "login_bonus",
        "reward",
        "notice",
        "home",
        "live_top",
        "song_select",
        "song_select",
    ]


def test_new_song_then_band_confirm():
    """新增乐曲的「追加翻唱乐曲！」演出：点 TAP TO NEXT 回到主界面，再进自由演出。"""
    game = FakeGame("new_song")
    nav = make_nav(game, game, game)
    nav.ensure_band_confirm()
    assert game.state == "band_confirm"
    assert [s for s, _ in game.taps][:3] == ["new_song", "home", "live_top"]


def test_read_result_gives_up_on_date_change():
    game = FakeGame("date_change")
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *a: None
    with pytest.raises(NavigationError, match="标题画面"):
        nav.read_result()
    assert game.taps == []


def test_ensure_in_game_from_title():
    """启动游戏：标题 → 登录奖励 → 获得奖励 → 公告 → 停在主界面，不再往演出里点。"""
    game = FakeGame("title")
    nav = make_nav(game, game, game)
    assert nav.ensure_in_game() == navigator.Screen.HOME
    assert [s for s, _ in game.taps] == ["title", "login_bonus", "reward", "notice"]


class EventPromoGame(FakeGame):
    """活动宣传图的实测文字位置和关闭按钮。点宣传图本身会进入活动页面。"""

    def __init__(self, width=1280, close=(1072, 109), color=(60, 130, 200)):
        super().__init__("event_promo")
        self.size = (width, width * 9 // 16)
        self.items = [
            OcrItem(265, 540, 185, 50, "活动举办中！"),
            OcrItem(744, 533, 321, 55, "成员&留影登场！"),
            OcrItem(918, 492, 99, 36, "活动奖励"),
        ]
        x, y = close
        self.image = np.zeros((720, 1280, 3), np.uint8)
        self.image[y:720-y, 1280-x:x] = color
        cv2.circle(self.image, close, 26, (150, 88, 74), -1)
        for dy in (-11, 11):
            cv2.line(self.image, (x - 11, y - dy), (x + 11, y + dy), (255, 255, 255), 6)

    def grab(self):
        if self.state == "event_promo":
            return cv2.resize(self.image, self.size), 0.0
        return super().grab()

    def read(self, frame, roi=None):
        return self.items if self.state == "event_promo" else super().read(frame, roi)


@pytest.mark.parametrize("width", [960, 1280, 1920])
@pytest.mark.parametrize("route", ["ensure_in_game", "go_home", "ensure_band_confirm"])
def test_event_promo_only_taps_close(monkeypatch, route, width):
    game = EventPromoGame(width)
    monkeypatch.setitem(TRANSITIONS, "event_promo", [((1072, 109), "home")])
    nav = make_nav(game, game, game)
    fake_clock(monkeypatch, nav)
    getattr(nav, route)()
    assert game.state == ("band_confirm" if route == "ensure_band_confirm" else "home")
    assert tapped(game, (1072, 109), radius=2) == ["event_promo"]
    assert [s for s, _ in game.taps].count("event_promo") == 1


@pytest.mark.parametrize("width", [960, 1280, 1920])
@pytest.mark.parametrize("close,color", [
    ((1020, 145), (255, 255, 255)),
    ((1072, 109), (20, 35, 65)),
    ((1125, 84), (125, 60, 215)),
])
def test_event_promo_finds_moved_cross_without_text(width, close, color):
    game = EventPromoGame(width, close, color)
    game.items = []
    nav = make_nav(game, game, game)
    screen, items = nav.look()
    assert screen is Screen.EVENT_PROMO
    assert nav._common_step(screen, items)
    assert tapped(game, close, radius=2) == ["event_promo"]


def test_event_promo_ignores_reward_text_and_forgets_old_button(monkeypatch):
    game = EventPromoGame(close=(1020, 145))
    game.items = load_items("reward")
    monkeypatch.setitem(TRANSITIONS, "event_promo", [((1020, 145), "home")])
    nav = make_nav(game, game, game)
    fake_clock(monkeypatch, nav)
    nav.go_home()
    assert game.state == "home" and len(game.taps) == 1
    assert tapped(game, (1020, 145), radius=2) == ["event_promo"]
    assert nav._promo_close is None


@pytest.mark.parametrize("other", ["no_button", "no_cross", "no_panel", "plus", "wrong_position"])
def test_event_promo_rejects_unrelated_screens(other):
    game = EventPromoGame()
    if other == "no_button":
        game.image.fill(255)
    elif other == "no_cross":
        cv2.circle(game.image, (1072, 109), 24, (150, 88, 74), -1)
        cv2.circle(game.image, (1072, 109), 4, (255, 255, 255), -1)
    elif other == "no_panel":
        button = game.image[80:139, 1043:1102].copy()
        game.image.fill(0)
        game.image[80:139, 1043:1102] = button
    elif other == "plus":
        cv2.circle(game.image, (1072, 109), 24, (150, 88, 74), -1)
        cv2.drawMarker(game.image, (1072, 109), (255, 255, 255), cv2.MARKER_CROSS, 22, 6)
    else:
        game.image = np.roll(game.image, 380, axis=1)
    nav = make_nav(game, game, game)
    screen, items = nav.look()
    assert screen is Screen.UNKNOWN
    assert not nav._common_step(screen, items) and not game.taps


def test_ensure_in_game_closes_exchange_notice(monkeypatch):
    """公告之后弹出上期活动交换所的提醒（#131）：点左边的「关闭」，不点右边的「前往交换所」。"""
    monkeypatch.setitem(TRANSITIONS, "notice", [((640, 654), "event_exchange_notice")])
    monkeypatch.setitem(TRANSITIONS, "event_exchange_notice", [((497, 570), "home"), ((781, 571), "event_page")])
    game = FakeGame("title")
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *a: None
    fake_clock(monkeypatch, nav)
    assert nav.ensure_in_game() == navigator.Screen.HOME
    assert [s for s, _ in game.taps] == ["title", "login_bonus", "reward", "notice", "event_exchange_notice"]
    assert tapped(game, (497, 570), radius=2) == ["event_exchange_notice"]


def test_restart_game(monkeypatch):
    """游戏变卡了重启：重新登录，停在主界面；没法重启时什么都不做。"""
    game = FakeGame("song_select")
    nav = make_nav(game, game, game)
    fake_clock(monkeypatch, nav)
    assert not nav.restart_game() and game.taps == []
    restarts = []

    def restart():
        restarts.append(game.state)
        game.state = "title"

    nav.restart_app = restart
    assert nav.restart_game()
    assert restarts == ["song_select"] and game.state == "home"


def test_ensure_in_game_already_in_game():
    game = FakeGame("band_confirm")
    nav = make_nav(game, game, game)
    assert nav.ensure_in_game() == navigator.Screen.BAND_CONFIRM
    assert game.taps == []


def test_ensure_in_game_closes_notify_prompt(monkeypatch):
    """标题画面上的「开启消息通知」：点右上角的 ⓧ 关掉，不点「去开启」。"""
    monkeypatch.setitem(TRANSITIONS, "title_notify", [((822, 171), "title")])
    game = FakeGame("title_notify")
    nav = make_nav(game, game, game)
    assert nav.ensure_in_game() == navigator.Screen.HOME
    assert tapped(game, (822, 171), radius=2) == ["title_notify"]
    assert [s for s, _ in game.taps] == ["title_notify", "title", "login_bonus", "reward", "notice"]


def test_notify_permission_taps_only_recognized_deny():
    """系统问要不要允许发送通知：点认出的「不允许」；没认出时不点（「允许」就在上面）。"""
    game = FakeGame("ja_notify_permission")
    nav = make_nav(game, game, game)
    items = load_items("ja_notify_permission")
    assert nav._common_step(navigator.Screen.NOTIFY_PERMISSION, items)
    assert tapped(game, (638, 479), radius=2) == ["ja_notify_permission"]
    game.taps.clear()
    assert not nav._common_step(navigator.Screen.NOTIFY_PERMISSION, [it for it in items if it.text != "不允许"])
    assert game.taps == []


def test_title_without_tap_to_start_fails(monkeypatch):
    """标题画面一直没出现 TAP TO START（被认不出的弹窗挡住）：报错，不再一直等。"""
    game = FakeGame("title_loading")
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *a: None
    now = fake_clock(monkeypatch, nav)
    start = now[0]
    with pytest.raises(NavigationError, match="没出现 TAP TO START"):
        nav.ensure_in_game()
    assert game.taps == [] and 120 < now[0] - start < 125


def test_connect_error_returns_to_title(monkeypatch):
    """连接失败：等一会儿再点「返回标题画面」重新登录；进到主界面后重新计数。"""
    monkeypatch.setitem(TRANSITIONS, "connect_error", [((640, 572), "title")])
    game = FakeGame("connect_error")
    nav = make_nav(game, game, game)
    now = fake_clock(monkeypatch, nav)
    start = now[0]
    assert nav.ensure_in_game() == navigator.Screen.HOME
    assert [s for s, _ in game.taps] == ["connect_error", "title", "login_bonus", "reward", "notice"]
    assert now[0] - start >= navigator.CONNECT_RETRY_WAIT_S
    assert nav._connect_errors == 0


def test_connect_error_gives_up(monkeypatch):
    """一直连不上：重试几次后报错，不无限重新登录。"""
    monkeypatch.setitem(TRANSITIONS, "connect_error", [((640, 572), "title")])
    monkeypatch.setitem(TRANSITIONS, "title", [((950, 585), "connect_error")])
    game = FakeGame("connect_error")
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *a: None
    fake_clock(monkeypatch, nav)
    with pytest.raises(NavigationError, match="连接失败"):
        nav.ensure_in_game()
    assert len(tapped(game, (640, 572))) == navigator.MAX_CONNECT_RETRIES
    # 任务下一轮还是连接失败：照样等一会儿、重新登录几次再报错，不一看到就报错（#130）
    with pytest.raises(NavigationError, match="连接失败"):
        nav.ensure_in_game()
    assert len(tapped(game, (640, 572))) == 2 * navigator.MAX_CONNECT_RETRIES


@pytest.mark.parametrize("state", ["home", "song_select", "arena_top"])
def test_connect_errors_reset_in_game(state):
    """进到游戏里（激奏舞台连着打时一直不回主界面）就重新计连接失败的次数（#130）。"""
    game = FakeGame(state)
    nav = make_nav(game, game, game, arena=state == "arena_top")
    nav._connect_errors = navigator.MAX_CONNECT_RETRIES
    nav.look()
    assert nav._connect_errors == 0


def test_arena_maintenance_returns_home_without_reentering(monkeypatch):
    monkeypatch.setitem(TRANSITIONS, "live_top", [((1141, 349), "arena_maintenance")])
    game = FakeGame("live_top")
    nav = make_nav(game, game, game, arena=True)
    with pytest.raises(ArenaMaintenance, match="2026/12/28 14:00 ~ 2026/12/29 14:00"):
        nav.ensure_band_confirm()
    assert game.state == "home" and [s for s, _ in game.taps] == ["live_top", "arena_maintenance"]
    assert nav._restarts == 0


def test_arena_maintenance_during_matching(monkeypatch):
    monkeypatch.setitem(TRANSITIONS, "arena_top", [((1140, 640), "arena_maintenance")])
    game = FakeGame("arena_top")
    nav = make_nav(game, game, game, arena=True)
    with pytest.raises(ArenaMaintenance):
        nav.start_arena()
    assert game.state == "home" and [s for s, _ in game.taps] == ["arena_top", "arena_maintenance"]


def test_arena_maintenance_while_waiting_for_result():
    game = FakeGame("arena_maintenance")
    nav = make_nav(game, game, game, arena=True)
    with pytest.raises(ArenaMaintenance):
        nav.read_arena_result()
    assert game.state == "home" and len(game.taps) == 1


def test_arena_maintenance_passive_look_and_server_maintenance_do_not_tap():
    game = FakeGame("arena_maintenance")
    nav = make_nav(game, game, game, arena=True)
    assert nav.look(blocking_ok=True)[0] is Screen.ARENA_MAINTENANCE
    game.state = "maintenance"
    with pytest.raises(ServerMaintenance):
        nav.look()
    assert not game.taps


@pytest.mark.parametrize("free_battle", [False, True])
def test_other_tasks_close_leftover_arena_maintenance(free_battle):
    game = FakeGame("arena_maintenance")
    cfg = Config()
    cfg.loop.gekiso = free_battle
    nav = GameNavigator(cfg, game, game, game, settle_s=0)
    nav._sleep = lambda _: None
    nav.go_home()
    assert game.state == "home" and len(game.taps) == 1


@pytest.mark.parametrize("call", ["ensure_band_confirm", "ensure_in_game", "go_home", "read_result"])
def test_maintenance_fails_at_once(call):
    """服务器维护页：任何导航都立刻报错（什么都不点、不干等超时），错误里带上维护时间。"""
    game = FakeGame("maintenance")
    nav = make_nav(game, game, game)
    with pytest.raises(ServerMaintenance, match="2026/10/02 11:00 ~ 2026/10/02 16:00"):
        getattr(nav, call)()
    assert game.taps == []


def test_relogin_after_maintenance(monkeypatch):
    """开服后：维护页点「返回标题画面」→ 标题 → 登录奖励 → 获得奖励 → 公告 → 主界面。"""
    monkeypatch.setitem(TRANSITIONS, "maintenance", [((640, 650), "title")])
    game = FakeGame("maintenance")
    nav = make_nav(game, game, game)
    assert nav.relogin() == navigator.Screen.HOME
    assert tapped(game, (638, 650), radius=2) == ["maintenance"]  # 按 OCR 到的按钮位置点
    assert [s for s, _ in game.taps] == ["maintenance", "title", "login_bonus", "reward", "notice"]


def test_login_downloads_data(monkeypatch):
    """游戏更新后登录先弹「数据下载」：点右边的 OK（不点取消），之后照常领登录奖励进到主界面。"""
    monkeypatch.setitem(TRANSITIONS, "title", [((950, 585), "data_download")])
    monkeypatch.setitem(TRANSITIONS, "data_download", [((782, 655), "login_bonus"), ((497, 654), "title")])
    game = FakeGame("title")
    nav = make_nav(game, game, game)
    assert nav.ensure_in_game() == navigator.Screen.HOME
    assert tapped(game, (782, 655), radius=2) == ["data_download"]  # 按 OCR 到的按钮位置点
    assert [s for s, _ in game.taps] == ["title", "data_download", "login_bonus", "reward", "notice"]


@pytest.mark.parametrize("call", ["ensure_in_game", "ensure_band_confirm", "relogin"])
def test_update_required_fails_at_once(call):
    """要求更新安装包（检测到新版本）：立刻报错停下，「前往商店」不点。"""
    game = FakeGame("update_required")
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *a: None
    with pytest.raises(GameUpdateRequired, match="手动更新游戏") as e:
        getattr(nav, call)()
    assert isinstance(e.value, ScreenFrozen)  # 任务和挂机都按画面卡住处理：直接停止
    assert game.taps == []


def test_relogin_still_in_maintenance(monkeypatch):
    monkeypatch.setitem(TRANSITIONS, "maintenance", [((640, 650), "title")])
    monkeypatch.setitem(TRANSITIONS, "title", [((950, 585), "maintenance")])
    game = FakeGame("maintenance")
    nav = make_nav(game, game, game)
    with pytest.raises(ServerMaintenance):
        nav.relogin()
    assert [s for s, _ in game.taps] == ["maintenance", "title"]


def test_ensure_in_game_times_out(monkeypatch):
    game = FakeGame("loading")
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *a: None
    fake_clock(monkeypatch, nav)
    with pytest.raises(NavigationError, match="未能进入游戏"):
        nav.ensure_in_game(timeout_s=30)
    assert game.taps == []


class StuckTitle(FakeGame):
    """标题画面点击无反应，直到重启游戏；重启后先看到一帧还在加载的标题画面。"""

    def __init__(self):
        super().__init__("title")
        self.restarts = 0

    def restart(self):
        self.restarts += 1
        self.state = "title_loading"

    def grab(self):
        frame = super().grab()
        if self.state == "title_loading":
            self.state = "title"
        return frame

    def tap(self, x, y):
        if self.state == "title" and not self.restarts:
            self.taps.append((self.state, (x * 1280 / self.size[0], y * 720 / self.size[1])))
            return
        super().tap(x, y)


def fake_clock(monkeypatch, nav):
    """导航里的等待改为推进假时钟（每次再加 0.5s 模拟截图与识别）。"""
    now = [1000.0]
    monkeypatch.setattr(navigator.time, "monotonic", lambda: now[0])

    def sleep(s):
        now[0] += s + 0.5

    nav._sleep = sleep
    return now


def test_stuck_title_restarts_game(monkeypatch):
    game = StuckTitle()
    nav = make_nav(game, game, game)
    nav.restart_app = game.restart
    nav.settle_s = 1.0
    fake_clock(monkeypatch, nav)
    nav.ensure_band_confirm()
    assert game.state == "band_confirm" and game.restarts == 1
    title_taps = tapped(game, (950, 585))
    # 每 3s 点一次，点了 60s 没反应才重启；重启后第一次点击就成功
    assert all(s == "title" for s in title_taps) and 18 <= len(title_taps) <= 24


def test_stuck_title_without_restart_fails(monkeypatch):
    game = StuckTitle()
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *a: None
    nav.settle_s = 1.0
    fake_clock(monkeypatch, nav)
    with pytest.raises(NavigationError, match="点击无反应"):
        nav.ensure_band_confirm()
    assert game.restarts == 0


class CrashedGame(StuckTitle):
    """游戏闪退，停在认不出的画面（桌面），直到重新启动。"""

    def __init__(self):
        super().__init__()
        self.state = "loading"
        self.checks: list[float] = []

    def running(self):
        self.checks.append(navigator.time.monotonic())
        return self.restarts > 0


def test_crashed_game_restarts(monkeypatch):
    game = CrashedGame()
    nav = make_nav(game, game, game)
    nav.restart_app = game.restart
    nav.app_running = game.running
    now = fake_clock(monkeypatch, nav)
    start = now[0]
    nav.ensure_band_confirm()
    assert game.state == "band_confirm" and game.restarts == 1
    # 认不出画面 30s 后才检查进程（加载画面本来就会持续一阵）
    assert len(game.checks) == 1 and game.checks[0] - start >= navigator.APP_CHECK_S


def test_slow_loading_checks_process_periodically(monkeypatch):
    game = CrashedGame()
    game.restarts = 1  # 进程在，只是一直在加载
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *a: None
    nav.app_running = game.running
    fake_clock(monkeypatch, nav)
    with pytest.raises(NavigationError, match="未能进入乐队确认页"):
        nav.ensure_band_confirm(timeout_s=100)
    assert len(game.checks) == 3 and game.restarts == 1


class FakeIpc:
    """只有 display_id 和 game_display_id()，够测导航的自愈逻辑。"""

    def __init__(self, display_id, game_id):
        self.display_id = display_id
        self._game_id = game_id

    def game_display_id(self):
        return self._game_id


def test_heal_display_id_switches_to_game_display():
    """游戏在跑却认不出画面：按包名查到新的 display_id 时换过去（#58）。"""
    game = FakeGame("home")
    nav = make_nav(game, game, game)
    ipc = FakeIpc(display_id=0, game_id=4)  # 0 = 模拟器桌面，4 = 游戏
    nav.source = type("S", (), {"ipc": ipc})()
    nav._heal_display_id()
    assert ipc.display_id == 4


def test_heal_display_id_keeps_value_when_game_gone():
    """按包名查不到（游戏没起来）时不动 display_id。"""
    game = FakeGame("home")
    nav = make_nav(game, game, game)
    ipc = FakeIpc(display_id=3, game_id=-1)
    nav.source = type("S", (), {"ipc": ipc})()
    nav._heal_display_id()
    assert ipc.display_id == 3


def test_heal_display_id_without_ipc_is_noop():
    """假截图源没有 ipc（大量既有测试就是这种）时不能报错。"""
    game = FakeGame("home")
    nav = make_nav(game, game, game)
    nav._heal_display_id()  # 不抛异常即可


def test_crashed_game_without_restart_fails(monkeypatch):
    game = CrashedGame()
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *a: None
    nav.app_running = game.running
    fake_clock(monkeypatch, nav)
    with pytest.raises(NavigationError, match="没有在运行"):
        nav.ensure_band_confirm()
    assert game.restarts == 0


class FrozenGame(FakeGame):
    """一直停在 ``state`` 上（点了也没反应）。截图是真图像，``moving`` 时每帧都不一样；识别结果仍按画面名。"""

    def __init__(self, state, moving=False, running=True, drop=()):
        super().__init__(state)
        self.moving, self.running, self.drop = moving, running, drop
        self.grabs = 0

    def grab(self):
        self.grabs += 1
        return np.full((90, 160, 3), self.grabs % 2 * 100 if self.moving else 40, np.uint8), 0.0

    def tap(self, x, y):
        self.taps.append((self.state, (x, y)))

    def read(self, frame, roi=None):
        return [it for it in load_items(self.state) if it.text not in self.drop]


def frozen_nav(monkeypatch, game):
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *a: None
    nav.app_running = lambda: game.running
    return nav, fake_clock(monkeypatch, nav)


@pytest.mark.parametrize(
    "state, drop",
    [
        ("intro_card", ()),  # 认不出的画面
        ("result_exp_next", ("详情", "下一步")),  # 认不出、也没有「下一步」的结算页（当成还在播动画）
    ],
)
def test_frozen_screen_stops_early(monkeypatch, state, drop):
    """画面一直不动、游戏还在运行、不能重启游戏：FROZEN_S 后就抛 ScreenFrozen，不等到超时。"""
    game = FrozenGame(state, drop=drop)
    nav, now = frozen_nav(monkeypatch, game)
    start = now[0]
    with pytest.raises(ScreenFrozen, match="没有变化"):
        nav.ensure_in_game()
    assert navigator.FROZEN_S <= now[0] - start < navigator.FROZEN_S + 5
    assert game.taps == []


@pytest.mark.parametrize("moving, running, error", [(True, True, "未能进入游戏"), (False, False, "没有在运行")])
def test_moving_or_crashed_screen_is_not_frozen(monkeypatch, moving, running, error):
    """画面在动（加载动画）时照常等到超时；游戏不在运行时按闪退处理。"""
    game = FrozenGame("intro_card", moving=moving, running=running)
    nav, _ = frozen_nav(monkeypatch, game)
    with pytest.raises(NavigationError, match=error) as e:
        nav.ensure_in_game(timeout_s=150)
    assert not isinstance(e.value, ScreenFrozen)


@pytest.mark.parametrize("moving", [False, True])
def test_read_result_waits_through_still_screen(monkeypatch, moving):
    """等结算时歌可能还在放（同步失败），画面不动、一直认不出也不算卡住，不重启游戏。"""
    game = FrozenGame("intro_card", moving=moving)
    nav, _ = frozen_nav(monkeypatch, game)
    nav.restart_app = lambda: pytest.fail("不该重启游戏")
    with pytest.raises(NavigationError, match="没有出现结算页") as e:
        nav.read_result(timeout_s=400)
    assert not isinstance(e.value, ScreenFrozen)


class StuckGame(FrozenGame):
    """停在认不出的画面上（``moving`` 时一直在动，比如循环播放的演出），点了没反应；重启游戏后从标题画面
    照常登录，``again`` 时重启后还是停在原来的画面上。"""

    def __init__(self, state, moving=False, again=False):
        super().__init__(state, moving=moving)
        self.stuck, self.again = state, again
        self.restarts: list[float] = []

    def restart(self):
        self.restarts.append(navigator.time.monotonic())
        self.state = self.stuck if self.again else "title"

    def tap(self, x, y):
        FakeGame.tap(self, x, y)


@pytest.mark.parametrize("moving, wait", [(False, navigator.FROZEN_S), (True, navigator.UNKNOWN_STUCK_S)])
def test_stuck_screen_restarts_game(monkeypatch, moving, wait):
    """保底：画面停住 FROZEN_S、一直在动但认不出 UNKNOWN_STUCK_S，就重启游戏重新登录，不停下任务。"""
    game = StuckGame("intro_card", moving=moving)
    nav, now = frozen_nav(monkeypatch, game)
    nav.restart_app = game.restart
    start = now[0]
    assert nav.ensure_in_game() == navigator.Screen.HOME
    assert len(game.restarts) == 1 and wait <= game.restarts[0] - start < wait + 5
    assert [s for s, _ in game.taps] == ["title", "login_bonus", "reward", "notice"]


@pytest.mark.parametrize("moving, error", [(False, ScreenFrozen), (True, NavigationError)])
def test_stuck_screen_restarts_are_limited(monkeypatch, moving, error):
    """重启后还是卡住：回到主界面之前最多重启 MAX_RESTARTS 次，用完了报错停下。"""
    game = StuckGame("intro_card", moving=moving, again=True)
    nav, _ = frozen_nav(monkeypatch, game)
    nav.restart_app = game.restart
    with pytest.raises(error, match="没有变化" if error is ScreenFrozen else "认不出"):
        nav.ensure_in_game(timeout_s=1000)
    assert len(game.restarts) == navigator.MAX_RESTARTS


class DeafGame(StuckGame):
    """停在认得出的画面上，怎么点都没反应（重启游戏后照常登录，``again`` 时还是停在原来的画面上）。"""

    def tap(self, x, y):
        if self.state == self.stuck:
            self.taps.append((self.state, (x, y)))
        else:
            FakeGame.tap(self, x, y)


@pytest.mark.parametrize("again", [False, True])
def test_unresponsive_screen_restarts_game(monkeypatch, again):
    """认出了画面、点了也没反应（点的位置不对等）：画面 FROZEN_S 没变就重启游戏，不一直点到超时（后面的任务也跟着
    卡在这里）；重启后还是这样，重启 MAX_RESTARTS 次后报错停下。"""
    game = DeafGame("arena_tier_up", again=again)
    nav, now = frozen_nav(monkeypatch, game)
    nav.restart_app = game.restart
    start = now[0]
    if again:
        with pytest.raises(ScreenFrozen, match=r"点了 \d+ 次"):
            nav.ensure_in_game(timeout_s=1000)
        assert len(game.restarts) == navigator.MAX_RESTARTS
    else:
        assert nav.ensure_in_game() == navigator.Screen.HOME
        assert len(game.restarts) == 1 and navigator.FROZEN_S <= game.restarts[0] - start < navigator.FROZEN_S + 5


def test_waiting_screen_is_not_unresponsive(monkeypatch):
    """认出了画面、不用点的时候（成员已确定，等转盘）画面不动不算卡住，不重启游戏。"""
    game = FrozenGame("arena_members")
    nav, _ = frozen_nav(monkeypatch, game)
    nav.restart_app = lambda: pytest.fail("不该重启游戏")
    with pytest.raises(NavigationError, match="未能进入游戏") as e:
        nav.ensure_in_game(timeout_s=150)
    assert not isinstance(e.value, ScreenFrozen) and game.taps == []


class UnknownPopup(FrozenGame):
    """停在认不出的画面上（多出 ``extra`` 这些字），点到 ``target``（设计坐标）附近才回到主界面。记下点的设计坐标和时刻。"""

    def __init__(self, extra=(), target=navigator.TAP_RECOVER):
        super().__init__("intro_card")
        self.extra, self.target = [OcrItem(*e) for e in extra], target
        self.times: list[float] = []

    def read(self, frame, roi=None):
        return load_items(self.state) + (self.extra if self.state == "intro_card" else [])

    def tap(self, x, y):
        p = (round(x * 1280 / self.size[0]), round(y * 720 / self.size[1]))
        self.taps.append((self.state, p))
        self.times.append(navigator.time.monotonic())
        if self.state == "intro_card" and math.dist(p, self.target) < 20:
            self.state = "home"


def recover_nav(monkeypatch, game, front=True):
    nav, now = frozen_nav(monkeypatch, game)
    nav.app_in_front = lambda: front
    return nav, now


@pytest.mark.parametrize(
    "extra, target",
    [
        ((), navigator.TAP_RECOVER),  # 没有按钮：点下方空白处
        (((1150, 80, 60, 30, "关闭"),), (1180, 95)),
        (((460, 640, 80, 30, "取消"), (300, 600, 80, 30, "星钻")), (500, 655)),  # 关闭、取消什么时候都能点
        (((1060, 640, 80, 30, "下一步"),), (1100, 655)),
    ],
)
def test_unknown_still_screen_taps_to_recover(monkeypatch, extra, target):
    """关闭、取消稳定 2 秒即可点，下一步、空白处等主体稳定 6 秒。"""
    game = UnknownPopup(extra, target)
    nav, now = recover_nav(monkeypatch, game)
    nav.restart_app = lambda: pytest.fail("不该重启游戏")
    start = now[0]
    assert nav.ensure_in_game() == navigator.Screen.HOME
    assert game.taps == [("intro_card", target)]
    if extra and extra[0][-1] in ("关闭", "取消"):
        assert 2 <= game.times[0] - start <= 3
    else:
        assert 6 <= game.times[0] - start <= 8


@pytest.mark.parametrize(
    "extra, front",
    [
        (((300, 600, 80, 30, "星钻"),), True),  # 可能点到用星钻上：不点空白处
        (((1060, 640, 80, 30, "下一步"), (300, 600, 80, 30, "购买")), True),
        (((500, 650, 200, 30, "支付"),), True),
        ((), False),  # 游戏不在前台（模拟器桌面）
    ],
)
def test_unknown_still_screen_unsafe_to_tap(monkeypatch, extra, front):
    """购买、星钻、支付或游戏不在前台时，不试点也不返回。"""
    game = UnknownPopup(extra)
    nav, now = recover_nav(monkeypatch, game, front)
    nav.press_back = lambda: pytest.fail("不应返回")
    start = now[0]
    with pytest.raises(ScreenFrozen, match="没有变化"):
        nav.ensure_in_game()
    assert game.taps == [] and navigator.FROZEN_S <= now[0] - start < navigator.FROZEN_S + 5


@pytest.mark.parametrize("window", [None, "{pkg}/com.google.android.gms.ads.AdActivity", "com.android.vending/.Main"])
def test_unknown_recovery_needs_game_window(monkeypatch, window):
    """只靠包名无法排除同包广告。没有焦点、广告和商店都不试点或返回。"""
    game = UnknownPopup()
    nav, _ = recover_nav(monkeypatch, game)
    nav.front_window = lambda: window and window.format(pkg=nav.cfg.device.package)
    nav.press_back = lambda: pytest.fail("不应返回")
    with pytest.raises(ScreenFrozen, match="没有变化"):
        nav.ensure_in_game()
    assert game.taps == []


def test_unknown_recovery_resumes_with_game_focus(monkeypatch):
    game = UnknownPopup(target=navigator.TAP_RECOVER)
    nav, _ = recover_nav(monkeypatch, game)
    windows = iter([None, f"{nav.cfg.device.package}/com.google.android.gms.ads.AdActivity"])
    nav.front_window = lambda: next(windows, f"{nav.cfg.device.package}/.MainActivity")
    assert nav.ensure_in_game() == navigator.Screen.HOME
    assert list(windows) == []
    assert game.taps == [("intro_card", navigator.TAP_RECOVER)]


def test_unknown_still_screen_recover_taps_are_limited(monkeypatch):
    """点了没用：每停住 RECOVER_S 再点一次，最多 RECOVER_TAPS 次，到 FROZEN_S 照常重启游戏（这里不能重启，报错停下）。"""
    game = UnknownPopup(target=(0, 0))
    nav, now = recover_nav(monkeypatch, game)
    start = now[0]
    with pytest.raises(ScreenFrozen, match="没有变化"):
        nav.ensure_in_game()
    assert game.taps == [("intro_card", navigator.TAP_RECOVER)] * navigator.RECOVER_TAPS
    for i, t in enumerate(game.times, 1):
        assert navigator.RECOVER_S * i <= t - start < navigator.RECOVER_S * i + 3
    assert navigator.FROZEN_S <= now[0] - start < navigator.FROZEN_S + 5


@pytest.mark.parametrize("route", ["ensure_in_game", "go_home"])
@pytest.mark.parametrize("graphic", [False, True])
def test_recover_close_ignores_animated_background(monkeypatch, route, graphic):
    target = (986, 233)  # 不符合宣传图的布局
    game = UnknownPopup(() if graphic else ((956, 218, 60, 30, "关闭"),), target)
    game.moving = True
    if graphic:
        icon = EventPromoGame(close=target).image

        def grab():
            frame, _ = FrozenGame.grab(game)
            frame = cv2.resize(frame, (1280, 720))
            frame[200:266, 953:1019] = icon[200:266, 953:1019]
            return frame, 0.0

        game.grab = grab
    nav, now = recover_nav(monkeypatch, game)
    start = now[0]
    getattr(nav, route)()
    assert game.taps == [("intro_card", target)]
    assert 2 <= game.times[0] - start <= 3


def test_launch_logo_skips_recovery_until_title(monkeypatch):
    """回放启动约 5 秒后开始识图、30 秒进入标题画面的情况。"""
    game = UnknownPopup()
    nav, now = recover_nav(monkeypatch, game)
    nav.launch_started_at = now[0] - 5
    nav.save_debug = nav.press_back = lambda *args: pytest.fail("启动中不应留图或返回")
    for _ in range(25):
        nav._common_step(*nav.look())
        now[0] += 1
    assert not game.taps
    game.state = "title"
    assert nav.look()[0] is navigator.Screen.TITLE and nav.launch_started_at is None
    # 标题出现后不再等待启动保护期，正常处理随后弹出的关闭按钮。
    game.state = "intro_card"
    game.extra = [OcrItem(956, 218, 60, 30, "关闭")]
    game.target = (986, 233)
    for _ in range(3):
        nav._common_step(*nav.look())
        now[0] += 1
    assert game.state == "home" and len(game.taps) == 1


def test_restart_grace_blocks_generic_close_for_35_seconds(monkeypatch):
    game = UnknownPopup([(956, 218, 60, 30, "关闭")], (986, 233))
    nav, now = recover_nav(monkeypatch, game)
    nav.restart_app = lambda: None
    nav.save_debug = nav.press_back = lambda *args: pytest.fail("不应留图或返回")
    nav._common_step(*nav.look())
    nav._relaunch()
    start = now[0]
    for _ in range(35):
        nav._common_step(*nav.look())
        now[0] += 1
    assert game.taps == []
    for _ in range(3):
        nav._common_step(*nav.look())
        now[0] += 1
    assert game.times == [start + 37]


def test_launch_grace_keeps_stuck_watchdog_and_error_shot(monkeypatch):
    game = StuckGame("intro_card", again=True)
    nav, now = recover_nav(monkeypatch, game)
    start = nav.launch_started_at = now[0]
    nav.restart_app = game.restart
    shots = []
    nav.save_debug = lambda name: shots.append((name, now[0] - start))
    for _ in range(39):
        nav._common_step(*nav.look())
        now[0] += 1
    assert game.restarts == [start + 38]
    assert shots == [("unknown", 38)]
    assert nav.launch_started_at == start + 38
    nav._fail("任务失败")
    assert shots[-1] == ("unknown", 39)


def test_back_resolves_popup_without_saving(monkeypatch):
    game = UnknownPopup(target=(0, 0))
    nav, now = recover_nav(monkeypatch, game)
    nav.save_debug = lambda *args: pytest.fail("及时恢复不应保存截图")
    nav.press_back = lambda: setattr(game, "state", "home")
    for _ in range(13):
        nav._common_step(*nav.look())
        now[0] += 1
    assert nav.look()[0] is navigator.Screen.HOME and nav._recovery is None


def test_recover_animated_border_and_back_once(monkeypatch):
    game = UnknownPopup(target=(0, 0))

    def grab():
        frame, _ = FrozenGame.grab(game)
        frame[:15] = game.grabs % 2 * 200
        frame[30:35, 70:75] = game.grabs % 2 * 200
        return frame, 0.0

    game.grab = grab
    nav, now = recover_nav(monkeypatch, game)
    start = now[0]
    backs, shots = [], []
    nav.press_back = lambda: backs.append(now[0] - start)
    nav.save_debug = lambda name: shots.append((name, now[0] - start))
    for _ in range(36):
        nav._common_step(*nav.look())
        now[0] += 1
    assert game.times == [start + 6]
    assert backs == [12]
    assert shots == [("unknown", 25)]


@pytest.mark.parametrize("text", ["NOW LOADING", "SCORE", "正在匹配"])
def test_protected_unknown_never_recovers(monkeypatch, text):
    game = UnknownPopup(((40, 60, 120, 30, text), (1120, 80, 70, 30, "关闭")))
    nav, now = recover_nav(monkeypatch, game)
    nav.restart_app = nav.press_back = lambda: pytest.fail("保护期间不能重启或返回")
    for _ in range(24):
        nav._common_step(*nav.look())
        now[0] += 3
    assert not game.taps


def test_recover_flickering_button_and_moving_body(monkeypatch):
    game = UnknownPopup()
    game.moving = True
    nav, now = recover_nav(monkeypatch, game)
    nav.press_back = lambda: pytest.fail("页面仍在变化")
    for i in range(20):
        game.extra = [OcrItem(900 + 120 * (i % 2), 110, 60, 30, "关闭")]
        nav._common_step(*nav.look())
        now[0] += 1
    assert not game.taps


def test_recovery_remembers_payment_even_if_ocr_drops_it(monkeypatch):
    game = UnknownPopup(((480, 120, 120, 30, "确认支付"), (610, 640, 60, 30, "OK")))
    nav, now = recover_nav(monkeypatch, game)
    nav.press_back = lambda: pytest.fail("支付弹窗不能返回")
    for _ in range(20):
        nav._common_step(*nav.look())
        game.extra.clear()
        now[0] += 1
    assert not game.taps


def test_recovery_never_blind_taps_after_close_disappears(monkeypatch):
    game = UnknownPopup(((1150, 80, 60, 30, "关闭"),))
    nav, now = recover_nav(monkeypatch, game)
    for _ in range(15):
        nav._common_step(*nav.look())
        if game.taps:
            game.extra.clear()
        now[0] += 1
    assert game.taps == [("intro_card", (1180, 95))]


def test_recovery_back_and_screenshot_failures_are_bounded(monkeypatch):
    game = UnknownPopup(target=(0, 0))
    nav, now = recover_nav(monkeypatch, game)
    calls = []

    def fail(*args):
        calls.append(args)
        raise OSError("unavailable")

    nav.save_debug = nav.press_back = fail
    for _ in range(33):
        nav._common_step(*nav.look())
        now[0] += 1
    assert calls == [(), ("unknown",)]
    assert game.taps == [("intro_card", navigator.TAP_RECOVER)]


def test_restart_limit_survives_brief_home(monkeypatch):
    game = StuckGame("intro_card", again=True)
    nav, now = frozen_nav(monkeypatch, game)
    nav.restart_app = game.restart
    for _ in range(navigator.MAX_RESTARTS):
        nav.look()
        now[0] += navigator.FROZEN_S
        nav.look()
        game.state = "home"
        nav.look()
        game.state = "intro_card"
    nav.look()
    now[0] += navigator.FROZEN_S
    with pytest.raises(ScreenFrozen):
        nav.look()
    assert len(game.restarts) == navigator.MAX_RESTARTS
    game.state = "home"
    nav.look()
    now[0] += navigator.RESTART_RESET_S
    nav.look()
    assert nav._restarts == 0


@pytest.mark.parametrize("arena", [False, True])
def test_result_recovery_after_live_clear(monkeypatch, arena):
    game = UnknownPopup(((1150, 80, 60, 30, "关闭"),), (1180, 95))
    game.state = "live_clear"
    nav, now = recover_nav(monkeypatch, game)

    def tap(x, y):
        if game.state == "live_clear":
            game.state = "intro_card"
        else:
            UnknownPopup.tap(game, x, y)
            if game.state == "home":
                game.state = "result"

    game.tap = tap
    nav._read_result_page = lambda *a: TOTALS
    start = now[0]
    counts = nav.read_arena_result(timeout_s=20).counts if arena else nav.read_result(timeout_s=20)
    assert counts == TOTALS and game.taps == [("intro_card", (1180, 95))]
    assert 2 <= game.times[0] - start <= 5


def test_read_result_does_not_tap_still_screen(monkeypatch):
    """等结算时（同步失败时歌还在放）画面不动也不点。"""
    game = UnknownPopup()
    nav, _ = recover_nav(monkeypatch, game)
    with pytest.raises(NavigationError, match="没有出现结算页"):
        nav.read_result(timeout_s=100)
    assert game.taps == []


def test_loading_screen_is_not_stuck(monkeypatch):
    """下载、加载中的画面（一直在动）不算卡住，照常等到超时。"""
    game = StuckGame("intro_card", moving=True)
    game.read = lambda frame, roi=None: [*load_items("intro_card"), OcrItem(1000, 650, 200, 30, "NOW LOADING")]
    nav, _ = frozen_nav(monkeypatch, game)
    nav.restart_app = game.restart
    with pytest.raises(NavigationError, match="未能进入游戏"):
        nav.ensure_in_game(timeout_s=400)
    assert game.restarts == []


# ---------------------------------------------------------------- 挑战演出

SKIP = (780, 665)  # 挑战演出乐队确认页的「跳过 还剩n次」，绝不能点
CP_OK = (782, 570)
CP_CANCEL = (496, 570)


class ChallengeGame(FakeGame):
    """演出首页（有「挑战演出」）→ 挑战演出乐曲选择 → 乐队确认 → 挑战pt消耗设置。

    乐曲选择页左边是 ``songs``，第 ``sel`` 首选中、总在中间那一行（y=324），点哪一行就选中哪一首；点难度按钮
    改 ``diff``。右侧面板是选中的歌，(曲名, 难度) 在 ``ap`` 里时有 ALL PERFECT 标记；面板在点击后要再过 ``lag``
    次识别才跟上（模拟切换动画）。选中的歌有 AP 过的难度时，选中行的曲名左边有「ALL」标志（同实测的位置）。
    消耗设置弹窗按选中项画出白色单选按钮，点 OK 才改 ``cost``、点取消还原；选中的消耗比 ``held`` 多时 OK 点不动，
    弹出「挑战pt不足。」。顶栏和弹窗上的 CP 持有数按 ``held`` 改写，``bar`` ``popup`` 指定顶栏、弹窗的识别结果（模拟读错）。"""

    MOVES = {
        "live_top_challenge": [((870, 637), "challenge_song_select"), ((873, 348), "song_select")],
        "challenge_song_select": [((1163, 658), "challenge_band_confirm"), ((56, 38), "live_top_challenge")],
        "challenge_band_confirm": [
            ((1140, 648), "live_options"),
            ((56, 38), "challenge_song_select"),
            ((920, 665), "challenge_cp_setting"),
        ],
        "song_select": [((56, 38), "live_top_challenge")],
    }
    ROW_GAP = 115

    def __init__(
        self,
        state="live_top_challenge",
        cost=400,
        held=3708,
        bar=None,
        popup=None,
        songs=("A曲", "B曲", "C曲"),
        sel=0,
        ap=(),
        lag=0,
    ):
        super().__init__(state)
        self.cost = self.pending = cost
        self.held = held
        self.bar = bar
        self.popup = popup
        self.toast = False
        self.songs = list(songs)
        self.sel = sel
        self.diff = "expert"
        self.ap = set(ap)
        self.lag = lag
        self.stale = 0
        self.panel = (self.songs[sel], (self.songs[sel], self.diff) in self.ap)

    def rows(self):
        for j, title in enumerate(self.songs):
            cy = 324 + (j - self.sel) * self.ROW_GAP
            if 60 <= cy <= 640:
                yield j, title, cy

    def grab(self):
        if self.state != "challenge_cp_setting":
            return super().grab()
        w, h = self.size
        img = np.full((h, w, 3), (71, 38, 38), np.uint8)
        x, y = CP_RADIO[self.pending]
        cv2.circle(img, (x * w // 1280, y * h // 720), 12, (255, 255, 255), -1)
        return img, 0.0

    def read(self, frame, roi=None):
        name = "challenge_cp_setting" if isinstance(frame, np.ndarray) else frame
        items = load_items(name)
        if name == "challenge_song_select":  # 换成 songs 里的歌
            items = [it for it in items if it.y < 60 or not 250 <= it.x + it.w / 2 <= 540 or it.text.startswith("Lv")]
            items = [it for it in items if not in_roi(it, SELECT_TITLE_ROI) and not in_roi(it, CLEAR_MARK_ROI)]
            if any(s == self.songs[self.sel] for s, _ in self.ap):
                items.append(OcrItem(268, 317, 28, 15, "ALL"))
            items += [OcrItem(300, cy - 12, 160, 24, title) for _, title, cy in self.rows()]
            if self.stale:
                self.stale -= 1
            else:
                self.panel = (self.songs[self.sel], (self.songs[self.sel], self.diff) in self.ap)
            items.append(OcrItem(784, 423, 272, 32, self.panel[0]))
            if self.panel[1]:
                items.append(OcrItem(1064, 210, 120, 24, "ALLPERFECT"))
        held = {"challenge_band_confirm": str(self.held) if self.bar is None else self.bar}
        held["challenge_cp_setting"] = str(self.held) if self.popup is None else self.popup
        if name in held:
            items = [OcrItem(it.x, it.y, it.w, it.h, held[name] if it.text == "3708" else it.text) for it in items]
        if name == "challenge_cp_setting" and self.toast:
            items.append(OcrItem(557, 342, 151, 32, "挑战pt不足。"))
        return items

    def tap(self, x, y):
        p = (x * 1280 / self.size[0], y * 720 / self.size[1])
        here = self.state
        if here == "challenge_cp_setting":
            self.pending = next((c for c, q in CP_RADIO.items() if math.dist(p, q) < 20), self.pending)
            if math.dist(p, CP_OK) < 40 and self.pending > self.held:
                self.toast = True
            elif math.dist(p, CP_OK) < 40:
                self.cost = self.pending
            elif math.dist(p, CP_CANCEL) < 40:
                self.pending = self.cost
            if (math.dist(p, CP_OK) < 40 and not self.toast) or math.dist(p, CP_CANCEL) < 40:
                self.state = "challenge_band_confirm"
                self.toast = False
            self.taps.append((here, p))
            return
        if here == "challenge_song_select" and abs(p[0] - 420) < 120:
            self.sel = next((j for j, _, cy in self.rows() if abs(p[1] - cy) < 40), self.sel)
            self.stale = self.lag
        if here == "challenge_song_select":
            for d, q in BTN_DIFFICULTY.items():
                if math.dist(p, q) < 40:
                    self.diff, self.stale = d, self.lag
        for target, nxt in self.MOVES.get(here, []):
            if math.dist(p, target) < 40:
                self.taps.append((here, p))
                self.state = nxt
                return
        super().tap(x, y)


def challenge_nav(game, cost=200, auto=False):
    cfg = Config()
    cfg.game.difficulty = "expert"
    cfg.loop.challenge = True
    cfg.game.challenge_cost = cost
    cfg.game.challenge_auto = auto
    nav = GameNavigator(cfg, game, game, game, settle_s=0)
    nav._sleep = lambda s: None
    nav.save_debug = lambda *a, **k: None
    return nav


def test_challenge_enter_and_set_cost():
    """演出首页 → 挑战演出 → EXPERT、确定 → 乐队确认；第一局前把每局消耗从 400 改成 200（核对过才点 OK）。"""
    game = ChallengeGame()
    nav = challenge_nav(game)
    nav.ensure_band_confirm()
    assert game.state == "challenge_band_confirm"
    assert [s for s, _ in game.taps] == ["live_top_challenge", "challenge_song_select", "challenge_song_select"]
    nav.start_live()
    assert game.cost == 200 and game.state == "loading"
    assert tapped(game, CP_RADIO[200]) == ["challenge_cp_setting"]
    assert tapped(game, CP_OK) == ["challenge_cp_setting"] and not tapped(game, CP_CANCEL)
    # 之后顶栏的 CP 够就不再打开弹窗
    game.state = "challenge_band_confirm"
    nav.start_live()
    assert len(tapped(game, (920, 665))) == 1 and game.state == "loading"
    assert not tapped(game, SKIP, 30)


@pytest.mark.parametrize("cost,start", [(None, "trial_live_top"), (None, "ja_trial_live_top"), (0, "trial_band_confirm")])
def test_trial_live_uses_lb_and_can_resume_from_band(monkeypatch, cost, start):
    """试炼入口、选曲和乐队页用实机 OCR；从没有模式标记的乐队页开始时先返回确认。"""
    monkeypatch.setitem(TRANSITIONS, "trial_live_top", [((870, 637), "trial_song_select")])
    monkeypatch.setitem(TRANSITIONS, "ja_trial_live_top", [((872, 636), "trial_song_select")])
    monkeypatch.setitem(TRANSITIONS, "trial_song_select", [((1163, 670), "trial_band_confirm")])
    monkeypatch.setitem(TRANSITIONS, "trial_band_confirm", [((56, 38), "trial_song_select"), ((1140, 638), "live_options")])
    monkeypatch.setitem(TRANSITIONS, "result_exp", [((1104, 660), "trial_song_select")])
    class TrialGame(FakeGame):
        def read_text(self, frame, roi):
            if frame == "trial_band_confirm":
                return "19"
            return super().read_text(frame, roi)

    game = TrialGame(start)
    cfg = Config()
    cfg.loop.trial = True
    cfg.game.lb_cost = cost
    nav = GameNavigator(cfg, game, game, game, settle_s=0)
    nav.save_debug = lambda *a, **k: None
    fake_clock(monkeypatch, nav)
    costs = []

    def set_cost(amount):
        nav._lb_cost = amount
        costs.append(amount)
        return 0

    nav.set_lb_cost = set_cost
    assert classify(load_items("trial_song_select")) is Screen.TRIAL_SONG_SELECT
    nav.ensure_band_confirm()
    assert nav.last_screen is Screen.TRIAL_BAND_CONFIRM
    if start == "ja_trial_live_top":
        assert game.taps[0] == (start, (872, 636))
    assert nav.selected_song().title == "叶有灯"
    assert nav.ensure_challenge_song_select() == load_items("trial_song_select")
    rows, selected = nav._challenge_rows(timeout_s=1)
    assert [title for title, _ in rows] == ["叶有灯", "影色舞", "ホワイトノイズ"]
    assert selected == 0
    nav.ensure_band_confirm()
    if cost is None:
        with pytest.raises(LbExhausted, match="LB 已用完"):
            nav.start_live()
        assert game.state == "trial_band_confirm" and costs == [3]
    else:
        nav.start_live("auto")  # 挂机传入 auto，试炼的 0 仍固定不消耗
        assert game.state == "loading" and costs == [0]
        game.state = "result_exp"
        nav.leave_result()
        assert game.state == "trial_song_select"


@pytest.mark.parametrize("trial,top,missing", [(False, "trial_live_top", "挑战演出"), (True, "live_top_challenge", "试炼乐曲")])
def test_event_live_does_not_enter_other_mode(monkeypatch, trial, top, missing):
    game = FakeGame(top)
    cfg = Config()
    cfg.loop.trial, cfg.loop.challenge = trial, not trial
    nav = GameNavigator(cfg, game, game, game, settle_s=0)
    nav.save_debug = lambda *a, **k: None
    fake_clock(monkeypatch, nav)
    with pytest.raises(NavigationError, match=f"没有「{missing}」"):
        nav.ensure_band_confirm()
    assert game.taps == []


def test_challenge_cost_already_set():
    game = ChallengeGame("challenge_band_confirm", cost=200)
    nav = challenge_nav(game)
    nav.start_live()
    assert tapped(game, CP_OK) == ["challenge_cp_setting"] and not tapped(game, CP_RADIO[200])
    assert nav._cp_cost == 200 and game.state == "loading"


def test_challenge_keep_cost_only_cancels():
    """不改游戏里的设置时只看一眼当前消耗，点「取消」关掉，绝不点 OK。"""
    game = ChallengeGame("challenge_band_confirm", cost=800)
    nav = challenge_nav(game, cost=None)
    nav.start_live()
    assert tapped(game, CP_CANCEL) == ["challenge_cp_setting"] and not tapped(game, CP_OK)
    assert game.cost == 800 and nav._cp_cost == 800 and game.state == "loading"


@pytest.mark.parametrize("bar", [None, ""])
def test_challenge_cp_exhausted(bar):
    """CP 不够一局（顶栏没读到时用弹窗里的持有数核对）就停下，不点 LIVE START。"""
    game = ChallengeGame("challenge_band_confirm", cost=200, held=150, bar=bar)
    nav = challenge_nav(game)
    with pytest.raises(CpExhausted, match="持有 150"):
        nav.start_live()
    assert isinstance(CpExhausted("x"), LbExhausted)  # 和 LB 用完一样结束
    assert game.state == "challenge_band_confirm" and not tapped(game, (1140, 648))


def test_challenge_cp_short_for_cost():
    """每局消耗设成 1600 但只有 798 CP：OK 点不动，点「取消」后停下，不会一直点 OK 直到超时。"""
    game = ChallengeGame("challenge_band_confirm", cost=400, held=798)
    nav = challenge_nav(game, cost=1600)
    with pytest.raises(CpExhausted, match="持有 798，每局消耗 1600"):
        nav.start_live()
    assert tapped(game, CP_CANCEL) == ["challenge_cp_setting"] and not tapped(game, CP_OK)
    assert game.cost == 400 and game.state == "challenge_band_confirm" and not tapped(game, (1140, 648))


def test_challenge_cp_short_toast():
    """弹窗上的持有数没读到时点了 OK，看到「挑战pt不足。」就取消、停下。"""
    game = ChallengeGame("challenge_band_confirm", cost=400, held=798, popup="")
    nav = challenge_nav(game, cost=1600)
    with pytest.raises(CpExhausted, match=r"持有 \?，每局消耗 1600"):
        nav.start_live()
    assert len(tapped(game, CP_OK)) == 1 and tapped(game, CP_CANCEL) == ["challenge_cp_setting"]
    assert game.cost == 400 and game.state == "challenge_band_confirm"


def test_challenge_cp_rechecked_when_bar_short():
    """顶栏读成不够时打开弹窗核对，弹窗上够就照常开始。"""
    game = ChallengeGame("challenge_band_confirm", cost=200, bar="100")
    nav = challenge_nav(game)
    nav._cp_cost = 200
    nav.start_live()
    assert tapped(game, CP_OK) == ["challenge_cp_setting"] and game.state == "loading"


def test_stray_cp_setting_is_cancelled():
    game = ChallengeGame("challenge_cp_setting", cost=400)
    nav = challenge_nav(game)
    nav.ensure_band_confirm()
    assert game.state == "challenge_band_confirm" and tapped(game, CP_CANCEL) == ["challenge_cp_setting"]
    assert not tapped(game, CP_OK) and game.cost == 400


def test_challenge_mode_leaves_free_live():
    """挑战演出时停在自由演出的乐队确认页：连续两次认出后返回，退到演出首页再进挑战演出。"""
    game = ChallengeGame("band_confirm")
    nav = challenge_nav(game)
    nav.ensure_band_confirm()
    assert game.state == "challenge_band_confirm"
    assert [s for s, _ in game.taps] == [
        "band_confirm",
        "song_select",
        "live_top_challenge",
        "challenge_song_select",
        "challenge_song_select",
    ]


def test_free_live_leaves_challenge():
    game = ChallengeGame("challenge_band_confirm")
    nav = make_nav(game, game, game)
    nav.ensure_band_confirm()
    assert game.state == "band_confirm"
    assert [s for s, _ in game.taps][:3] == ["challenge_band_confirm", "challenge_song_select", "live_top_challenge"]
    assert not tapped(game, SKIP, 30) and not tapped(game, (920, 665))


def test_challenge_not_open():
    """不在活动期间（演出首页没有「挑战演出」）：多看几次还是没有就报错，不去点别的。"""
    game = ChallengeGame("live_top")
    nav = challenge_nav(game)
    with pytest.raises(NavigationError, match="挑战演出"):
        nav.ensure_band_confirm()
    assert game.taps == []


def test_invalid_challenge_cost():
    cfg = Config()
    cfg.game.challenge_cost = 300
    with pytest.raises(ValueError, match="challenge_cost"):
        GameNavigator(cfg, None, None, None)


@pytest.mark.parametrize("count, sel", [(3, 0), (3, 1), (3, 2), (6, 5), (6, 2)])
def test_next_challenge_song(count, sel):
    """选中下一首；最后一首之后回到第一首（列表长时一直往上点）。"""
    game = ChallengeGame("challenge_song_select", songs=[f"{j}曲" for j in range(count)], sel=sel)
    nav = challenge_nav(game)
    nav.next_challenge_song()
    assert game.sel == (sel + 1) % count and game.state == "challenge_song_select"


def test_next_challenge_song_from_band_confirm():
    game = ChallengeGame("challenge_band_confirm", sel=1)
    nav = challenge_nav(game)
    nav.next_challenge_song()
    assert game.sel == 2 and game.state == "challenge_song_select"
    assert not tapped(game, SKIP, 30)


def test_next_challenge_song_single():
    game = ChallengeGame("challenge_song_select", songs=["A曲"])
    nav = challenge_nav(game)
    nav.next_challenge_song()
    assert game.sel == 0 and game.taps == []


def test_next_challenge_song_ap_badge():
    """选中的歌已 AP 时曲名左边的「ALL」标志不算一行（原来把它当成下一行，点了还是这首，报「没换成下一首」）。"""
    songs = ["A曲", "B曲", "C曲"]
    game = ChallengeGame("challenge_song_select", songs=songs, ap={(s, "expert") for s in songs})
    nav = challenge_nav(game)
    for sel in (1, 2, 0):
        nav.next_challenge_song()
        assert game.sel == sel


@pytest.mark.parametrize("lag", [0, 1])
def test_challenge_song_ap(lag):
    """选上难度后读右侧面板：曲名对上选中行、连续两次读数一样才算数（实测点难度后 0.2 秒内面板就跟上了）。"""
    game = ChallengeGame("challenge_song_select", sel=1, ap={("B曲", "expert"), ("C曲", "hard")}, lag=lag)
    nav = challenge_nav(game)
    assert nav.challenge_song_ap("expert") == ("B曲", True)
    assert nav.challenge_song_ap("hard") == ("B曲", False) and game.diff == "hard"
    nav.next_challenge_song()
    assert nav.challenge_song_ap("hard") == ("C曲", True)
    assert tapped(game, BTN_DIFFICULTY["hard"]) == ["challenge_song_select"] * 2
    assert not tapped(game, SKIP, 30)


def test_challenge_song_ap_from_band_confirm():
    game = ChallengeGame("challenge_band_confirm", ap={("A曲", "expert")})
    nav = challenge_nav(game)
    assert nav.challenge_song_ap("expert") == ("A曲", True) and game.state == "challenge_song_select"
    assert not tapped(game, SKIP, 30)


def test_challenge_song_ap_panel_mismatch():
    """面板上的曲名一直对不上选中行：报错，不乱猜。"""
    game = ChallengeGame("challenge_song_select", lag=100)
    game.panel, game.stale = ("别的歌", False), 100
    nav = challenge_nav(game)
    with pytest.raises(NavigationError, match="AP"):
        nav.challenge_song_ap("expert")


def test_challenge_ap_first_run():
    """ap_first：跳过已 AP 的，打第一首没 AP 的（打完再次演出回到乐曲选择页）。"""
    game = ChallengeGame("challenge_song_select", ap={("A曲", "expert"), ("B曲", "expert")})
    nav = challenge_nav(game)
    src = sources.ChallengeApFirst(["expert"])
    assert src.advance(nav, True)
    assert game.songs[game.sel] == "C曲" and src.difficulty == "expert"
    nav.ensure_band_confirm(src.difficulty)
    assert game.state == "challenge_band_confirm" and game.diff == "expert"


# ---------------------------------------------------------------- 真实 OCR（需要模型）

needs_ocr = pytest.mark.skipif(
    not all((MODEL_DIR / f).is_file() for f in ("det.onnx", "rec.onnx", "keys.txt")),
    reason="缺少 OCR 模型 resource/model/ocr",
)


@pytest.fixture(scope="module")
def ocr():
    from ournotes_auto.nav.ocr import MaaOcr

    return MaaOcr("resource")


def shift_score(img, dx: int):
    """把大号分数整串往左挪 ``dx``（设计尺寸），空出来的地方用分数右边的背景补上。"""
    if not dx:
        return img
    y0, y1, x0, x1, d = (round(v * img.shape[1] / 1280) for v in (160, 233, 860, 1240, dx))
    out = img.copy()
    out[y0:y1, x0:x1 - d] = img[y0:y1, x0 + d:x1]
    out[y0:y1, x1 - d:x1] = img[y0:y1, x1:x1 + 1]
    return out


class ImageSource:
    """结算页截图；点击 ⇄ 时切换到 FAST/SLOW 那张（``shift`` 时那张上的分数往左挪）。"""

    def __init__(self, totals: str, timing: str, scale: float = 1.0, shift: int = 0):
        def load(name):
            img = cv2.imdecode(np.fromfile(next((FIXTURES / "results").glob(f"{name}.*")), np.uint8), cv2.IMREAD_COLOR)
            return cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale != 1 else img

        self.images = [load(totals), shift_score(load(timing), shift)]
        self.index = 0
        h, w = self.images[0].shape[:2]
        self.size = (w, h)

    def grab(self):
        return self.images[self.index], 0.0

    def tap(self, x, y):
        w, h = self.size
        if math.dist((x * 1280 / w, y * 720 / h), (1212, 396)) < 30:
            self.index ^= 1


@pytest.mark.parametrize("case", ["ok", "dim", "covered", "missing_next", "missing_row", "wrong_header", "popup", "stop"])
def test_fixed_result_checks_layout_before_trusting_regions(case):
    src = ImageSource("totals_ap", "timing_ap")
    game = FakeGame("result")
    nav = make_nav(src, src, game)
    full, local = [], []

    def read(frame):
        full.append(frame)
        return load_items("result" if len(full) == 1 else "achievement")

    def regions(frame, rois):
        local.append(frame)
        assert rois == navigator.RESULT_REGIONS
        if case == "stop":
            nav.stop.set()
            return None
        items = load_items("result")
        if case == "missing_next":
            return [it for it in items if it.text != "下一步"]
        if case == "missing_row":
            return [it for it in items if it.text != "BAD"]
        if case == "popup":
            return items + load_items("achievement")
        return items

    game.read = read
    game.read_regions = regions
    # 从其他页面过来必须先用整屏确认。
    assert nav.look(result_check=True)[0] is Screen.RESULT and not local
    if case == "dim":
        src.images[0] //= 2
    elif case == "covered":
        src.images[0][380:505, 430:860] = 220
    elif case == "wrong_header":
        src.index = 1  # 画面已有 FAST 底色，但局部 OCR 没读到表头
    if case == "stop":
        with pytest.raises(NavigationError, match="已停止"):
            nav.look(result_check=True)
        assert len(full) == 1
        return
    screen, _ = nav.look(result_check=True)
    assert screen is (Screen.RESULT if case == "ok" else Screen.ACHIEVEMENT)
    assert len(local) == (0 if case in ("dim", "covered") else 1)
    assert len(full) == (1 if case == "ok" else 2)
    if len(full) == 2:
        assert full[-1] is src.images[src.index]


@pytest.mark.parametrize("case", ["ok", "no_time", "no_button", "server", "passive", "other"])
def test_fixed_arena_maintenance_requires_complete_evidence(case):
    game = FakeGame("arena_maintenance")
    nav = make_nav(game, game, game, arena=case != "other")
    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[660:670, 550:560] = (240, 218, 215)
    frame[263:273, 1098:1108] = (114, 68, 67)
    game.grab = lambda: (frame, 0.)
    reads = []

    def regions(image, rois):
        reads.append("local")
        assert image is frame and rois == navigator.ARENA_MAINTENANCE_REGIONS
        items = load_items("arena_maintenance")
        if case == "no_time":
            return [it for it in items if "/" not in it.text]
        if case == "no_button":
            return [it for it in items if it.text != "返回主页"]
        if case == "server":
            return load_items("maintenance")
        return items

    def read(image):
        reads.append("full")
        assert image is frame
        return load_items("maintenance" if case == "server" else "arena_maintenance")

    game.read_regions = regions
    game.read = read
    if case in ("passive", "other"):
        assert nav.look(blocking_ok=case == "passive")[0] is Screen.ARENA_MAINTENANCE
        assert reads == ["full"] and not game.taps
    elif case == "server":
        with pytest.raises(ServerMaintenance):
            nav.look()
        assert reads == ["local", "full"] and not game.taps
    else:
        with pytest.raises(ArenaMaintenance, match="2026/12/29 14:00"):
            nav.look()
        assert reads == (["local"] if case == "ok" else ["local", "full"])
        assert game.state == "home" and len(game.taps) == 1


@needs_ocr
@pytest.mark.parametrize(
    "totals, timing, perfect, fast, slow, combo, score",
    [
        ("totals_ap", "timing_ap", 342, 84, 2, 342, 1111155),
        ("totals_expert", "timing_expert", 768, 333, 82, 768, 1400102),
    ],
)
def test_read_result_real_ocr(ocr, totals, timing, perfect, fast, slow, combo, score):
    src = ImageSource(totals, timing)
    nav = make_nav(src, src, ocr)
    rc = nav.read_result()
    assert rc.counts == {"perfect": perfect, "great": 0, "good": 0, "bad": 0, "miss": 0}
    assert rc.fast["perfect"] == fast and rc.slow["perfect"] == slow
    assert all(rc.fast[j] == rc.slow[j] == 0 for j in ("great", "good", "bad"))
    assert rc.combo == combo
    assert rc.score == score


@needs_ocr
def test_read_result_four_digits(ocr):
    """1188 在默认框里读成 T188（PNG 原图才复现）：知道谱面音符数时换框纠正。"""
    src = ImageSource("totals_1188", "timing_1188")
    rc = make_nav(src, src, ocr).read_result(expected_total=1188)
    assert rc.counts == {"perfect": 1188, "great": 0, "good": 0, "bad": 0, "miss": 0}
    assert (rc.fast["perfect"], rc.slow["perfect"]) == (72, 675)
    assert rc.score == 1330139  # 整屏识别会读成 330139
    assert rc.combo == 1188  # 整屏识别会读成 188


@needs_ocr
@pytest.mark.parametrize(
    "totals, timing, total, score",
    [("totals_1188", "timing_1188", 1188, 1330139), ("totals_expert", "timing_expert", 768, 1400102)],
)
def test_read_result_wide_score(ocr, totals, timing, total, score):
    """分数右对齐，7 位里没有 1 时（3438301）整串更宽，开头那位伸到原来的框外，读丢开头一到三位（438301、5463）。
    截图上把分数往左挪，模拟更宽的分数。"""
    src = ImageSource(totals, timing, shift=40)
    assert make_nav(src, src, ocr).read_result(expected_total=total).score == score


@needs_ocr
def test_read_result_real_ocr_scaled(ocr):
    """设备分辨率与 1280x720 不同时 ROI 要跟着缩放。"""
    src = ImageSource("totals_expert", "timing_expert", scale=1.5)
    rc = make_nav(src, src, ocr).read_result()
    assert rc.counts["perfect"] == 768
    assert (rc.fast["perfect"], rc.slow["perfect"]) == (333, 82)
    assert rc.score == 1400102
    assert rc.combo == 768


# ---------------------------------------------------------------- 等这首歌打完好停止时游戏不在了


def test_stop_pending_crashed_game_is_not_restarted(monkeypatch):
    """收到了停止请求、正等这首歌的结算，游戏却不在了（闪退、被手动退出）：不重启游戏、不干等 5 分钟，报错好停下。"""
    game = CrashedGame()
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *a: None
    nav.restart_app = game.restart
    nav.app_running = game.running
    nav.stop_pending = lambda: True
    now = fake_clock(monkeypatch, nav)
    start = now[0]
    with pytest.raises(NavigationError, match="游戏没有在运行"):
        nav.read_result()
    assert game.restarts == 0 and now[0] - start < navigator.APP_CHECK_S + 5


def test_stop_pending_cannot_check_app(monkeypatch):
    """模拟器没反应、查不了游戏进程（2026-11-17）：平时接着等；正等着停止时连着两次都查不了就不再等
    （只有一次查不了可能是一时的，照常接着等）。"""
    import subprocess

    def hung():
        raise subprocess.TimeoutExpired(["adb", "shell", "pidof"], 15.0)

    game = CrashedGame()
    nav = make_nav(game, game, game)
    nav.save_debug = lambda *a: None
    nav.restart_app = game.restart
    nav.app_running = hung
    now = fake_clock(monkeypatch, nav)
    with pytest.raises(NavigationError, match="300s 内没有出现结算页"):
        nav.read_result()
    assert game.restarts == 0

    nav.stop_pending = lambda: True
    start = now[0]
    nav._app_check_errors, nav._unknown_since = 0, None  # 从头算（上面那一段留下的不算）
    with pytest.raises(NavigationError, match="确认不了游戏还在运行"):
        nav.read_result()
    assert game.restarts == 0 and navigator.APP_CHECK_S * 2 <= now[0] - start < navigator.APP_CHECK_S * 2 + 5

    # 只有一次查不了、下一次查到游戏还在：接着等结算，不提前放弃
    answers = [hung, lambda: True, lambda: True]
    nav.app_running = lambda: (answers.pop(0) if answers else (lambda: True))()
    nav._app_check_errors, nav._unknown_since = 0, None
    with pytest.raises(NavigationError, match="300s 内没有出现结算页"):
        nav.read_result()
    assert game.restarts == 0


def test_retry_live_options_still_open(monkeypatch):
    """要重试时演出前选项设置还开着（开始时的「演出」没点上，演出根本没开始）：再点一次「演出」。"""
    game, nav = play_nav(monkeypatch, "live_options")
    nav.retry_live()
    assert game.state == "loading"
    assert [s for s, _ in game.taps] == ["live_options"]


# ---------------------------------------------------------------- 挑战演出：按持有的挑战pt 自动选消耗


def test_challenge_auto_picks_largest_affordable(caplog):
    """每局选持有的挑战pt 够用的最大一档；顶栏算出来和现在的设置一样就不再打开弹窗；连 200 都不够时停下。"""
    game = ChallengeGame("challenge_band_confirm", cost=400, held=3708)
    nav = challenge_nav(game, cost=200, auto=True)  # 开了自动就不看 challenge_cost
    with caplog.at_level("INFO", logger="ournotes_auto.nav.challenge"):
        nav.start_live()
    assert game.cost == 1600 and nav._cp_cost == 1600 and game.state == "loading"
    assert tapped(game, CP_RADIO[1600]) == ["challenge_cp_setting"] and tapped(game, CP_OK) == ["challenge_cp_setting"]
    assert "挑战pt 持有 3708：每局消耗 1600（奖励 ×8）" in caplog.text

    game.held, game.state = 2108, "challenge_band_confirm"  # 还够 1600：不用开弹窗
    nav.start_live()
    assert len(tapped(game, (920, 665))) == 1 and game.cost == 1600 and game.state == "loading"

    game.held, game.state = 508, "challenge_band_confirm"  # 不够 1600、800 了：改成 400
    nav.start_live()
    assert len(tapped(game, (920, 665))) == 2 and game.cost == 400 and nav._cp_cost == 400
    assert tapped(game, CP_RADIO[400]) == ["challenge_cp_setting"] and game.state == "loading"

    game.held, game.state = 108, "challenge_band_confirm"
    with pytest.raises(CpExhausted, match="持有 108，每局最少消耗 200"):
        nav.start_live()
    assert game.cost == 400 and game.state == "challenge_band_confirm"
    assert len(tapped(game, CP_CANCEL)) == 1 and len(tapped(game, CP_OK)) == 2
    assert len(tapped(game, (1140, 648))) == 3  # 最后一次没点 LIVE START


class LockedTierGame(ChallengeGame):
    """最大的一档（1600）点了也选不中（没解锁）。"""

    def tap(self, x, y):
        p = (x * 1280 / self.size[0], y * 720 / self.size[1])
        if self.state == "challenge_cp_setting" and math.dist(p, CP_RADIO[1600]) < 20:
            self.taps.append((self.state, p))
            return
        super().tap(x, y)


def test_challenge_auto_falls_back_when_tier_locked(caplog):
    """保底：够用的最大一档点了几次都选不中，就退一档照常打（不报错停下），这次运行不再选它。"""
    game = LockedTierGame("challenge_band_confirm", cost=200, held=3708)
    nav = challenge_nav(game, auto=True)
    with caplog.at_level("WARNING", logger="ournotes_auto.nav.challenge"):
        nav.start_live()
    assert game.cost == 800 and nav._cp_cost == 800 and nav._cp_top == 800 and game.state == "loading"
    assert len(tapped(game, CP_RADIO[1600])) == 3 and "选不中 1600" in caplog.text
    game.held, game.state = 2908, "challenge_band_confirm"  # 之后不再去点 1600，也不用再开弹窗
    nav.start_live()
    assert len(tapped(game, CP_RADIO[1600])) == 3 and len(tapped(game, (920, 665))) == 1 and game.state == "loading"


def test_challenge_fixed_cost_still_fails_when_unselectable():
    """没开自动时选不中照旧报错（玩家指定了这一档，不替他换）。"""
    game = LockedTierGame("challenge_band_confirm", cost=200, held=3708)
    nav = challenge_nav(game, cost=1600)
    with pytest.raises(NavigationError, match="选不中 1600"):
        nav.start_live()
    assert game.cost == 200


def test_challenge_auto_unreadable_held_keeps_setting(caplog):
    """保底：顶栏和弹窗上的持有数都读不到时不改设置（只点取消），照游戏里现在的设置打。"""
    game = ChallengeGame("challenge_band_confirm", cost=400, held=3708, bar="", popup="")
    nav = challenge_nav(game, auto=True)
    nav.start_live()
    assert game.cost == 400 and nav._cp_cost == 400 and game.state == "loading"
    assert tapped(game, CP_CANCEL) == ["challenge_cp_setting"] and not tapped(game, CP_OK)
    assert not any(tapped(game, p) for p in CP_RADIO.values())


def test_challenge_auto_rechecks_when_bar_disagrees():
    """顶栏读错（少读一位）时算出来和现在的设置不一样：打开弹窗，按弹窗上的持有数选。"""
    game = ChallengeGame("challenge_band_confirm", cost=1600, held=3708, bar="370")
    nav = challenge_nav(game, auto=True)
    nav._cp_cost = 1600
    nav.start_live()
    assert game.cost == 1600 and game.state == "loading" and len(tapped(game, (920, 665))) == 1
    assert tapped(game, CP_OK) == ["challenge_cp_setting"] and not any(tapped(game, p) for p in CP_RADIO.values())


def test_debug_shot(tmp_path, monkeypatch):
    """留底的截图：存到 debug/nav；截图失败时返回 None，不抛出。"""
    monkeypatch.chdir(tmp_path)
    game = FrozenGame("home")
    nav = make_nav(game, game, game)
    path = nav.debug_shot("no_first_note")
    assert path is not None and path.is_file() and path.name.endswith("_no_first_note.png")

    def broken():
        raise RuntimeError("模拟器没反应")

    game.grab = broken
    assert nav.debug_shot("no_first_note") is None
