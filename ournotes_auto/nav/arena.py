"""激奏舞台和激奏演出共用多人匹配、抽歌、准备、演奏和结算。

激奏演出从「乐曲选择」点「直接开始」，在「乐队确认」点「自由对战」。匹配后在难度选择页设 LB，
沿用当前编队，不点更换乐队。没有段位分，结算后回到激奏演出的乐曲选择页。

激奏舞台按名次加减段位分（AP）。

画面顺序（坐标均为 1280x720 设计尺寸）::

    演出首页 -[激奏舞台]-> 激奏舞台首页（右上角 LB，乐队标志右边 ▶▶ 换乐队，下面「消耗LB」「LIVE START」）
    -[LIVE START]-> 匹配确认 -[OK]-> 正在匹配（可取消）→ 匹配房间（等成员到齐，不能取消）→ 成员已确定 → 转盘
    → 难度选择（约 28 秒倒计时，右边封面下是曲名）-[难度 → 准备完毕]-> 等其他人准备好 → 演奏（没有暂停按钮）
    → LIVE CLEAR → 排名 -[下一步]->（每日奖励、段位变化、首次段位达成奖励）→ 结果「结果 3rd AP+15」-[下一步]->
    → 排名（判定数）-[下一步]-> 结算 → 和自由演出一样 -[再次演出]-> 激奏舞台首页

- 首页的「消耗LB」打开的是和乐队确认页一样的 LIVE BOOST消耗设置，LB 的处理同自由演出
  （:meth:`~ournotes_auto.nav.navigator.GameNavigator._prepare_lb`），在难度选择页记一次「全部消耗」。
- 难度选择页上也有「消耗LB」，不点。
- 难度选择页先认右边的大封面，认不出再按封面下的曲名认歌（#107：长曲名在框里滚动，OCR 读到的只是一截）。
- 点了准备完毕后可能弹出和自由演出一样的演出前选项设置（#111，日服见到过），点「演出」（取消会撤回准备）。
- 演奏画面左上角有 SCORE，看到它时歌还没开始（约 2 秒后第一个音符），从这时开始首音符同步；
  没有暂停按钮，所以不能从头重试。
- 结算页的判定数和自由演出的读法一样。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import cv2
import numpy as np

from ..player.guard import load_template
from ..result_reader import OcrItem
from ..runner import ArenaMissed, ArenaNoMatch, ArenaOutcome, NavigationError, ScreenFrozen, ServerMaintenance, SongLabel
from .jacket import JacketMatcher, crop_jacket
from .screens import (
    ARENA_AP_ROI,
    ARENA_BANDS,
    ARENA_FAILED_CLOSE_ROI,
    ARENA_JACKET_ROI,
    GEKISO_BATTLE_ROI,
    MATCH_OK_ROI,
    PLAY_SCORE_ROI,
    RELOGIN_SCREENS,
    Rect,
    Screen,
    arena_ap_text,
    arena_ap_total,
    arena_placement,
    arena_rank_change,
    arena_result,
    arena_song,
    center,
    find,
)

logger = logging.getLogger(__name__)

BTN_ARENA_ENTRY = (1141, 349)  # 演出首页：激奏舞台
BTN_GEKISO_ENTRY = (1141, 490)  # 演出首页：激奏演出
BTN_BAND_NEXT = (1125, 300)  # 激奏舞台首页：乐队标志右边的 ▶▶
BTN_ARENA_START = (1140, 640)  # 激奏舞台首页：LIVE START
BTN_MATCH_OK = (782, 660)  # 匹配确认：左取消右 OK（MATCH_OK_ROI 在 screens.py，猜页面时也用）
BTN_MATCH_CANCEL = (498, 660)
MATCH_CANCEL_ROI: Rect = (340, 630, 300, 60)
MATCHING_CANCEL_ROI: Rect = (440, 540, 400, 60)  # 「正在匹配」弹窗的取消（匹配房间里没有）
BTN_MATCH_FAILED_CLOSE = (640, 568)  # 匹配失败、匹配错误弹窗的「关闭」
# 认不出文字的语言里，只有「关闭」的弹窗（见 arena_failed_like）停了这么久才当成匹配失败
ARENA_FAILED_GUESS_S = 3.0
# 匹配房间（成员到齐、不能取消）里到了 timeout_s 也再等这么久：等对局开始或匹配失败（约 80 秒），
# 不然这局开始后没人操作，白白消耗 LB
ARENA_ROOM_S = 90.0
# 难度选择页的四个难度按钮（选曲页的在 y=555，这里靠上一点）
BTN_ARENA_DIFFICULTY = {"easy": (808, 545), "normal": (937, 545), "hard": (1068, 545), "expert": (1200, 545)}
BTN_ARENA_READY = (1140, 640)  # 难度选择：准备完毕
ARENA_READY_ROI: Rect = (1000, 610, 280, 60)
# 点了准备完毕后这么久内弹出的演出前选项设置（#111）是这次准备弹的：和自由演出一样点「演出」（取消会撤回准备）。
# 认出按钮上的字才点（难度选择页上这附近是「全部消耗」，不能按坐标点），只点一次
ARENA_OPTIONS_TAP_S = 10.0
ARENA_OPTIONS_START_ROI: Rect = (700, 580, 160, 60)  # 演出前选项设置右边的「演出」（English 的「LIVE」认成演出首页）
# 没点（认不出字）或不是这次准备弹的演出前选项设置也不点取消；停了这么久还在（如上次自由演出留下的）才点
ARENA_OPTIONS_WAIT_S = 45.0
BTN_ARENA_RESULT_NEXT = (640, 660)  # 结果弹窗：下一步
ARENA_RESULT_NEXT_ROI: Rect = (440, 630, 400, 60)
BTN_ARENA_RANKING_NEXT = (1140, 660)  # 排名：下一步
# 升降段没有按钮，优先点下方空白处，不响应时轮流点两处
TAP_ARENA_RANK = ((640, 600), (640, 300))
# 徽章文字未识别时，标题持续出现 3 秒才尝试继续（#101）
ARENA_RANK_GUESS_S = 3.0
ARENA_BAND_ROI: Rect = (870, 285, 200, 90)  # 首页的乐队标志（模板 arena_band_<乐队>.png 在里面找）
ARENA_BAND_MIN = 0.6
ARENA_BAND_VARIANTS = {"mewtype": ("arena_band_mewtype_ja.png",)}  # 日服的梦限大使用不同队标（#156）
# 表情可能遮住封面左侧（#157）。只在整图和右侧的第一候选一致时采用右侧的结果。
ARENA_JACKET_LEFT_CROP = 0.40
ARENA_JACKET_RIGHT_MIN = 0.95
ARENA_JACKET_FULL_BACKUP_MIN = 0.75
ARENA_RETAP_S = 3.0  # 点了 LIVE START 还停在首页这么久就再点（匹配中途会闪一下首页，点过 OK 后多等一会儿）
ARENA_CONFIRMED_RETAP_S = 8.0
ARENA_MAX_RETAPS = 3
# 难度选择页之后才有的画面：开始对局时看到（或看到演奏画面），说明难度选择页没认出来，这局没演奏就开始了。
# 连续这么多局都这样就停下（偶尔漏认一次照常重试；每次都认不出时不能一局接一局白打）
ARENA_PLAYED = frozenset(
    (Screen.LIVE_END, Screen.ARENA_RESULT, Screen.ARENA_RANKING, Screen.ARENA_RANK_UP, Screen.ARENA_RANK_DOWN)
)
ARENA_PLAYED_LOOKS = 2  # 连着看到这么多次才算（进难度选择页的转场中一帧认错不算，不能因此丢一局）
ARENA_MAX_MISSED = 2
# 匹配时的画面：到了时限停在这些画面（不在匹配房间里）就是没匹配到对局（:class:`ArenaNoMatch`，不算失败）
ARENA_MATCH_SCREENS = frozenset(
    (Screen.ARENA_TOP, Screen.GEKISO_BAND_CONFIRM, Screen.ARENA_MATCH_CONFIRM, Screen.ARENA_MATCHING, Screen.ARENA_MATCH_FAILED, Screen.LB_RECOVER)
)
ARENA_SCREENS = frozenset(
    (
        Screen.ARENA_MATCH_CONFIRM,
        Screen.ARENA_MATCHING,
        Screen.ARENA_MATCH_FAILED,
        Screen.ARENA_DIFFICULTY,
        Screen.ARENA_RESULT,
        Screen.ARENA_RANKING,
        Screen.ARENA_RANK_UP,
        Screen.ARENA_RANK_DOWN,
    )
)
# 演奏后到结算页之间会出现的其他画面（每日奖励、首次段位达成奖励、羁绊等级提升等），都点掉
ARENA_RESULT_POPUPS = frozenset(
    (
        Screen.LIVE_END,
        Screen.ACHIEVEMENT,
        Screen.POPUP,
        Screen.GRADE_UP,
        Screen.REWARD,
        Screen.OK_POPUP,
        Screen.BOND_UP,
        Screen.RANK_UP,
    )
)


class ArenaMixin:
    """:class:`~ournotes_auto.nav.navigator.GameNavigator` 的激奏舞台操作。

    用到它的 ``look`` ``tap`` ``ocr`` ``_sleep`` ``_fail`` ``_button`` ``_common_step`` ``_prepare_lb`` 等。
    """

    _lb_cost: int | None
    _lb_all: bool
    _gekiso_lb_failed: bool
    _arena_lb: int | None
    _rank_change_taps: int
    _arena_missed: int
    _match_failed_at: float
    _ready_at: float
    _band_templates: dict[str, tuple[np.ndarray, ...]] | None
    _arena_right_jackets: JacketMatcher | None

    @property
    def _multiplayer_name(self) -> str:
        return "激奏演出" if self.gekiso else "激奏舞台"

    def _enter_arena(self, items: list[OcrItem]) -> bool:
        """在演出首页区分激奏舞台和下方的激奏演出。"""
        if self.gekiso:
            self.tap(self._button(items, "激奏演出", BTN_GEKISO_ENTRY), "激奏演出")
        else:
            self.tap(self._button(items, "激奏舞台", BTN_ARENA_ENTRY), "激奏舞台")
        return True

    def _arena_step(self, screen: Screen, items: list[OcrItem]) -> bool:
        """不在对局中时遇到激奏舞台对局的画面（上次中途停下等）：匹配确认点取消、正在匹配能取消就取消，
        匹配失败点关闭，已经进了对局就跟着走完（难度选择点准备完毕，结果、排名点下一步）。做了操作返回 True。"""
        if screen is Screen.ARENA_MATCH_CONFIRM:
            self.tap(self._button(items, "取消", BTN_MATCH_CANCEL, MATCH_CANCEL_ROI), "取消（匹配）")
        elif screen is Screen.ARENA_MATCHING:
            if not (it := find(items, "取消", MATCHING_CANCEL_ROI, exact=True)):
                return False  # 匹配房间：等对局开始
            self.tap((round(it.x + it.w / 2), round(it.y + it.h / 2)), "取消匹配")
        elif screen is Screen.ARENA_MATCH_FAILED:
            now = time.monotonic()
            if now - self._match_failed_at < ARENA_RETAP_S:
                return False  # 刚点过，弹窗还在淡出
            self._match_failed_at = now
            self.tap(self._button(items, "关闭", BTN_MATCH_FAILED_CLOSE, ARENA_FAILED_CLOSE_ROI), "关闭（匹配失败）")
        elif screen is Screen.ARENA_DIFFICULTY:
            if not (it := find(items, "准备完毕", ARENA_READY_ROI, exact=True)):
                return False
            self.tap((round(it.x + it.w / 2), round(it.y + it.h / 2)), "准备完毕")
            self._ready_at = time.monotonic()
        elif screen is Screen.ARENA_RESULT:
            self.tap(self._button(items, "下一步", BTN_ARENA_RESULT_NEXT, ARENA_RESULT_NEXT_ROI), "下一步")
        elif screen is Screen.ARENA_RANKING:
            self.tap(self._button(items, "下一步", BTN_ARENA_RANKING_NEXT), "下一步")
        elif screen in (Screen.ARENA_RANK_UP, Screen.ARENA_RANK_DOWN):
            if self.prev_screen is not self.last_screen:
                self._rank_change_taps = 0
            self.tap(TAP_ARENA_RANK[self._rank_change_taps % len(TAP_ARENA_RANK)], screen.value)
            self._rank_change_taps += 1
        else:
            return False
        return True

    def _arena_options_start(self, items: list[OcrItem]) -> bool:
        """点了准备完毕后 ARENA_OPTIONS_TAP_S 内弹出的演出前选项设置（#111）：和自由演出一样点「演出」。
        认出按钮上的字才点，只点一次（弹窗淡出时再点会点到难度选择页上）；点了返回 True。"""
        if time.monotonic() - self._ready_at >= ARENA_OPTIONS_TAP_S:
            return False
        it = find(items, "演出", ARENA_OPTIONS_START_ROI, exact=True) or find(
            items, "演出首页", ARENA_OPTIONS_START_ROI, exact=True
        )
        if it is None:
            return False
        self._ready_at = -ARENA_OPTIONS_TAP_S
        self.tap(center(it), "演出")
        return True

    # ------------------------------------------------------------ 乐队

    def _match_band(self, frame: np.ndarray) -> str | None:
        if self._band_templates is None:
            self._band_templates = {}
            for band in ARENA_BANDS:
                names = (f"arena_band_{band}.png", *ARENA_BAND_VARIANTS.get(band, ()))
                templates = tuple(
                    cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY)
                    for name in names
                    if (tpl := load_template(Path("resource/image") / name)) is not None
                )
                if templates:
                    self._band_templates[band] = templates
            if not self._band_templates:
                logger.warning("没有激奏舞台的乐队模板（resource/image/arena_band_*.png），认不出选的是哪个乐队")
        region = crop_jacket(frame, ARENA_BAND_ROI)
        size = ARENA_BAND_ROI[2:]
        if region.shape[1::-1] != size:
            region = cv2.resize(region, size, interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        scores = {
            band: max(float(cv2.matchTemplate(gray, tpl, cv2.TM_CCOEFF_NORMED).max()) for tpl in templates)
            for band, templates in self._band_templates.items()
        }
        best = max(scores, key=scores.get, default=None)
        logger.debug("激奏舞台乐队匹配度：%s", {b: round(s, 2) for b, s in scores.items()})
        return best if best is not None and scores[best] >= ARENA_BAND_MIN else None

    def arena_band(self) -> str | None:
        """激奏舞台首页上现在选的乐队（:data:`ARENA_BANDS` 之一），不在首页或认不出时为 None（换乐队的动画中多看几次）。"""
        for _ in range(3):
            screen, _ = self.look()
            if screen is Screen.ARENA_TOP and isinstance(self._frame, np.ndarray):
                if (band := self._match_band(self._frame)) is not None:
                    return band
            self._sleep(0.5)
        return None

    def arena_select_band(self, band: str, timeout_s: float = 90.0) -> None:
        """回到激奏舞台首页，按 ▶▶ 换到 ``band``，每换一次核对一次；转了一圈还没换到时报错。"""
        for _ in range(len(ARENA_BANDS) + 1):
            self.ensure_band_confirm(timeout_s=timeout_s)
            now = self.arena_band()
            if now == band:
                return
            if now is None:
                raise self._fail("激奏舞台首页认不出现在选的是哪个乐队")
            self.tap(BTN_BAND_NEXT, "▶▶")
            self._sleep(self.settle_s)
        raise self._fail(f"激奏舞台首页换不到乐队 {band}")

    # ------------------------------------------------------------ 对局

    def start_arena(self, lb_short: str = "zero", timeout_s: float = 300.0) -> SongLabel:
        """激奏舞台首页：（按配置设好 LB 消耗后）LIVE START → 匹配确认 OK → 等匹配、转盘定歌，
        在难度选择页认出封面、读出曲名和设定难度（``game.difficulty``）的等级后返回（倒计时约 28 秒，要赶紧认歌、准备）。

        LB 的处理同 :meth:`start_live`（``lb_short`` 也一样）。匹配失败（没找到对手、匹配出错）时关掉弹窗重新匹配。
        ``timeout_s`` 内没匹配到：还在「正在匹配」就取消，抛 :class:`ArenaNoMatch`（在匹配房间里就多等一会儿，
        见 ARENA_ROOM_S；这时不再开始新的匹配，到时还在房间里时照常报错）。
        没认出难度选择页、对局就开始了（连着看到演奏画面或 :data:`ARENA_PLAYED`）时报错，连续 ARENA_MAX_MISSED 局
        都这样时抛 :class:`ArenaMissed` 让任务停下。
        """
        if self.gekiso:
            if self._gekiso_lb_failed:
                raise self._fail("上一局未能设置激奏演出的 LB，停止匹配", ArenaMissed)
            want, auto_pick = None, False
            screen, items = self.look()
            battle = find(items, "自由对战", GEKISO_BATTLE_ROI, exact=True)
            if screen is not Screen.GEKISO_BAND_CONFIRM or not battle:
                raise self._fail("未找到激奏演出的自由对战按钮")
            start, action = center(battle), "自由对战"
        else:
            want, auto_pick = self._prepare_lb(lb_short)
            start, action = BTN_ARENA_START, "LIVE START"
        self._jackets_or_none()  # 封面还在后台加载就在开始匹配前等它（难度选择页的倒计时里等不起）
        self.tap(start, action)
        end = deadline = time.monotonic() + timeout_s
        busy_at = time.monotonic()  # 上次点按钮、或看到对局在进行的时刻
        confirmed = False
        retaps = recovers = played = failed = 0
        items: list[OcrItem] = []
        screen = Screen.UNKNOWN
        while time.monotonic() < deadline:
            self._sleep(0.5)
            screen, items = self.look(still_ok=True)  # 匹配、转盘和等待队友由本循环管理超时
            now = time.monotonic()
            if screen is Screen.ARENA_DIFFICULTY:
                label = self._arena_song(items)
                if self.gekiso:
                    self._gekiso_lb()
                self._arena_lb = -1 if self._lb_all else self._lb_cost
                self._arena_missed = 0
                self._lb_started()
                return label
            if screen in ARENA_PLAYED or (screen is Screen.UNKNOWN and find(items, "SCORE", PLAY_SCORE_ROI)):
                played += 1
                if played < ARENA_PLAYED_LOOKS:
                    continue
                self._lb_started()  # 对局开始了，LB 照样消耗
                self._arena_missed += 1
                if self._arena_missed >= ARENA_MAX_MISSED:
                    raise self._fail(
                        f"连续 {self._arena_missed} 局没认出{self._multiplayer_name}的难度选择页，没有演奏就开始了对局"
                        "（可能是还没适配的语言或版面），再打也一样",
                        ArenaMissed,
                    )
                raise self._fail(f"没认出{self._multiplayer_name}的难度选择页，对局已经开始了，这局没有演奏")
            played = 0
            # 过了 timeout_s 只在已经进了的匹配房间里接着等，不再开始新的匹配（新房间到多等的时限又得丢下）
            late = now >= end
            if screen is Screen.ARENA_MATCH_CONFIRM:
                if late:
                    break
                self.tap(self._button(items, "OK", BTN_MATCH_OK, MATCH_OK_ROI), "OK（开始匹配）")
                confirmed = True
                busy_at = now
            elif self.gekiso and screen is Screen.BAND_CONFIRM:
                # 自由对战开始后会短暂闪回正在淡出的编队页，此时不可按返回。
                busy_at = now
            elif screen is self.band_screen:
                if late:
                    break
                if now - busy_at > (ARENA_CONFIRMED_RETAP_S if confirmed else ARENA_RETAP_S):
                    if retaps >= ARENA_MAX_RETAPS:
                        raise self._fail(f"点了 {ARENA_MAX_RETAPS + 1} 次 {action} 都没有开始匹配")
                    retaps += 1
                    self.tap(start, action)
                    busy_at = now
                    confirmed = False
            elif screen is Screen.LB_RECOVER:
                if self.gekiso:
                    self._cancel_lb_recover(items)
                    raise self._fail("激奏演出匹配时出现 LB 恢复提示，已取消")
                if late:
                    break
                recovers = self._on_lb_recover(items, want, auto_pick, lb_short, recovers)
                self.tap(start, action)
                busy_at = time.monotonic()
                confirmed = False
            elif screen is Screen.ARENA_MATCH_FAILED:
                # 没找到对手（#113）或匹配出错（#116）：关掉弹窗回到首页，过 ARENA_RETAP_S 再点 LIVE START
                if self._arena_step(screen, items):
                    failed += 1
                    logger.info("%s匹配失败（没找到对手或匹配出错），关掉弹窗重新匹配", self._multiplayer_name)
                busy_at = now
                confirmed = False
                retaps = 0
            elif screen is Screen.ARENA_MATCHING:
                busy_at = now
                if self.gekiso:
                    confirmed = True
                if not find(items, "取消", MATCHING_CANCEL_ROI, exact=True):
                    deadline = max(deadline, min(now + ARENA_ROOM_S, end + ARENA_ROOM_S))
                elif late:
                    break  # 房间散了又回到「正在匹配」：取消
            elif screen is Screen.UNKNOWN:
                busy_at = now  # 转盘
            elif screen is Screen.LIVE_OPTIONS:
                busy_at = now  # 点了准备完毕后的弹窗（#111），不点取消（会撤回准备），等对局开始
                self._arena_options_start(items)
            elif screen in RELOGIN_SCREENS:
                raise self._fail("游戏回到了标题画面，没有开始对局")
            elif not self._common_step(screen, items):
                raise self._fail(f"开始{self._multiplayer_name}匹配后出现意外画面")
        room = ""
        if screen is Screen.ARENA_MATCHING:
            if it := find(items, "取消", MATCHING_CANCEL_ROI, exact=True):
                self.tap((round(it.x + it.w / 2), round(it.y + it.h / 2)), "取消匹配")
                self._sleep(self.settle_s)
            else:
                room = "；还在匹配房间里，对局可能还会开始"
        raise self._fail(
            f"{timeout_s:.0f}s 内没有匹配到对局{f'（匹配失败 {failed} 次，这个时段可能没人）' if failed else ''}{room}",
            # 房间里的对局可能还会开始、停在别的画面（卡住等）：照常算失败
            ArenaNoMatch if screen in ARENA_MATCH_SCREENS and not room else NavigationError,
        )

    def _gekiso_lb(self) -> None:
        """自由对战只能在匹配后设置 LB。限时内优先完成准备，失败时不再开启下一局。"""
        game = self.cfg.game
        if game.lb_cost is None and not game.lb_auto:
            return
        try:
            if self.last_screen is not Screen.ARENA_DIFFICULTY:
                raise self._fail("识别曲目后已离开难度选择页")
            self.set_lb_cost(None if game.lb_auto else game.lb_cost, timeout_s=9, zero_if_empty=True)
        except (ScreenFrozen, ServerMaintenance):
            raise
        except NavigationError as e:
            logger.warning("激奏演出设置 LB 失败，将打完当前对局后停止：%s", e)
            self._gekiso_lb_failed = True
            if self.look()[0] is Screen.LB_SETTING:
                self._common_step(Screen.LB_SETTING, self._items)
                self._sleep(self.settle_s)
            if self.look()[0] is not Screen.ARENA_DIFFICULTY:
                raise

    def _match_arena_jacket(self, frame: np.ndarray, jackets: JacketMatcher) -> tuple[int, float] | None:
        crop = crop_jacket(frame, ARENA_JACKET_ROI)
        hit = jackets.identify(crop)
        if hit is not None or not jackets.ids:
            return hit

        def right(image: np.ndarray) -> np.ndarray:
            return image[:, round(image.shape[1] * ARENA_JACKET_LEFT_CROP) :]

        if self._arena_right_jackets is None:
            self._arena_right_jackets = JacketMatcher(
                {mid: right(image) for mid, image in jackets.images.items()},
                min_score=ARENA_JACKET_RIGHT_MIN,
                min_margin=jackets.min_margin,
            )
        hit = self._arena_right_jackets.identify(right(crop))
        if hit is not None:
            mid, score = jackets.rank(crop)[0]
            if mid == hit[0] and score >= ARENA_JACKET_FULL_BACKUP_MIN:
                return hit
        return None

    def _arena_song(self, items: list[OcrItem]) -> SongLabel:
        """难度选择页右边的封面、封面下的曲名和设定难度的等级：转盘刚停时可能还在动画中，连续两次认出同一首封面
        （等级也一样）、或者连续两次曲名和等级一致才采用。封面优先（#107：长曲名在框里滚动，每次读到的都不一样；
        带符号的曲名也读不准），认不出封面时由曲名兜底（见 :func:`~ournotes_auto.runner.identify_song`）。"""
        jackets = self._jackets_or_none()
        diff = self.cfg.game.difficulty
        prev = None
        for _ in range(8):
            title, level = arena_song(items, diff)
            frame = self._frame
            jacket = None
            if jackets is not None and isinstance(frame, np.ndarray):
                jacket = self._match_arena_jacket(frame, jackets)
            cur = (title, level, jacket)
            if prev is not None and level == prev[1]:
                same_jacket = jacket is not None and prev[2] is not None and jacket[0] == prev[2][0]
                if same_jacket or (title and title == prev[0]):
                    break
            prev = cur
            self._sleep(0.3)
            screen, items = self.look()
            if screen is not Screen.ARENA_DIFFICULTY:
                break
        else:
            logger.debug("难度选择页读数不稳定，采用最后一次")
        title, level, jacket = cur
        logger.debug("%s：曲名 %r，%s 等级 %s，封面 %s", self._multiplayer_name, title, diff.upper(), level, jacket)
        if jackets is not None and jackets.ids and jacket is None:  # 一张封面都没有（曲名表下载失败等）时截图没用
            logger.info("%s难度选择页的封面认不出，只按曲名认歌（截图 %s）", self._multiplayer_name, self.save_debug("arena_song", frame))
        return SongLabel(title, diff, level, jacket)

    def arena_ready(self, timeout_s: float = 150.0) -> None:
        """难度选择页：点设定的难度 → 准备完毕，等其他人都准备好、演奏画面出现（左上角 SCORE）后立即返回。

        为了尽快看到演奏画面，这里主要识别左上角一小块；只在点了准备完毕后 ARENA_OPTIONS_TAP_S 内再看整个画面，
        弹出演出前选项设置（#111）时点「演出」。``timeout_s`` 内没出现演奏画面时报错。
        """
        diff = self.cfg.game.difficulty
        self.tap(BTN_ARENA_DIFFICULTY[diff], diff.upper())
        self._sleep(0.6)
        self.tap(BTN_ARENA_READY, "准备完毕")
        ready_at = self._ready_at = time.monotonic()
        while time.monotonic() - ready_at < timeout_s:
            frame, _ = self.source.grab()
            if find(self.ocr.read(frame, PLAY_SCORE_ROI), "SCORE"):
                logger.debug("点准备完毕 %.1fs 后进入演奏画面", time.monotonic() - ready_at)
                return
            if time.monotonic() - self._ready_at < ARENA_OPTIONS_TAP_S:
                screen, items = self.look(still_ok=True)  # 等其他人准备时画面不动是正常的
                if screen is Screen.LIVE_OPTIONS and self._arena_options_start(items):
                    logger.info("点准备完毕后弹出了演出前选项设置，点「演出」")
            self._sleep(0.1)
        self.look()
        raise self._fail(f"点准备完毕后 {timeout_s:.0f}s 没有进入演奏画面")

    def read_arena_result(self, expected_total: int | None = None, timeout_s: float = 360.0) -> ArenaOutcome:
        """演奏后一路点到结算页，记下名次、段位分增减和加减后的段位分（结果弹窗上的；名次没读到时看排名页），
        在结算页读判定数后返回，停在结算页（之后 :meth:`leave_result` 回到激奏舞台首页）。

        同步失败时歌还在放，超时较长。错过了结算页（已经到了后面几页）时判定数为 None。
        """
        place = gain = total = None
        deadline = time.monotonic() + timeout_s
        guess_at: float | None = None  # 开始看到像段位变化、但认不出的画面的时刻
        guessed = False

        def parse(its: list[OcrItem]):
            p, g = arena_result(its)
            if p is None:
                return None
            t = arena_ap_total(its)
            if t is None:  # 一位数的段位分（刚开始打的乐队）检测不到，直接识别那一块
                t = arena_ap_text(self.ocr.read_text(self._frame, ARENA_AP_ROI))
            return p, g, t

        ended = False
        while time.monotonic() < deadline:
            screen, items = self.look(still_ok=not ended)
            if screen in ARENA_PLAYED or screen is Screen.RESULT_OTHER:
                ended = True
            if screen is Screen.RESULT:
                counts = self._read_result_page(items, expected_total)
                return ArenaOutcome(place, gain, total, counts, self._arena_lb)
            if screen in (Screen.RESULT_REWARD, Screen.RESULT_EXP_NEXT, Screen.RESULT_EXP, self.band_screen, self.song_screen):
                logger.warning("错过了%s的结算页，没有判定数", self._multiplayer_name)
                return ArenaOutcome(place, gain, total, None, self._arena_lb)
            if screen in RELOGIN_SCREENS:
                raise self._fail("游戏回到了标题画面，本局没有结算")
            if screen is Screen.ARENA_RESULT:
                got = self._stable_read(parse, items, tries=8) or parse(items)
                if got is not None:
                    place, gain, total = got
                    logger.info(
                        "激奏舞台：第 %d 名，段位分 %s%s",
                        place,
                        "?" if gain is None else f"{gain:+d}",
                        "" if total is None else f"（现在 {total}）",
                    )
                else:
                    logger.warning("激奏舞台结果弹窗没读出名次（截图 %s）", self.save_debug("arena_result"))
                screen, items = self.last_screen, self._items  # 上面又看过几次
            elif screen is Screen.ARENA_RANKING and place is None:
                place = arena_placement(items)
            rank = arena_rank_change(items) if screen not in ARENA_SCREENS else None
            if rank is not None:
                guess_at = guess_at or time.monotonic()
                if time.monotonic() - guess_at >= ARENA_RANK_GUESS_S:
                    if not guessed:
                        guessed = True
                        logger.warning(
                            "疑似%s（%s），%.0fs 没过去，点一下继续（截图 %s）",
                            rank.value,
                            screen,
                            time.monotonic() - guess_at,
                            self._save_navigation_shot(f"{rank.name.lower()}_guess"),
                        )
                    screen = rank
            else:
                guess_at = None
            if ended and screen in (Screen.UNKNOWN, Screen.RESULT_OTHER) and guess_at is None:
                self._sleep(self.settle_s if self._recover(items, close_only=True) else 1.0)
            elif screen in ARENA_SCREENS or screen in ARENA_RESULT_POPUPS or (ended and screen is Screen.EVENT_PROMO):
                self._common_step(screen, items)
                self._sleep(self.settle_s)
            else:
                self._sleep(1.0)
        raise self._fail(f"{timeout_s:.0f}s 内没有出现{self._multiplayer_name}的结算页")
