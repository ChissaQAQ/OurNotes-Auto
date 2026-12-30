"""界面导航：截图 → OCR 判断画面 → 点击，实现 :class:`~ournotes_auto.runner.Navigator`。

一局的画面顺序（国际服，自由演出）::

    乐曲选择 -[确定]-> 乐队确认 -[LIVE START]-> 演出前选项设置 -[演出]-> 加载 → 演奏
    → LIVE CLEAR/FINISH -[点击]-> 结算(判定数) -[下一步]-> 结算(奖励)
    (+ RANK UP 弹窗 -[OK]->) -[下一步]-> 结算(羁绊) -[再次演出]-> 乐曲选择（同一首歌）

结算页出现后可能陆续弹出达成奖励列表、最高分评级等，都点「关闭」。

开了 ``game.lb_refill`` 时，LB 不够每局消耗就在乐队确认页用道具补充::

    乐队确认 -[消耗LB]-> LIVE BOOST消耗设置 -[恢复]-> 恢复LIVE BOOST（「道具」页）-[饮料 + … OK]->
    将恢复n点LIVE BOOST -[OK]-> 已恢复LIVE BOOST -[OK]-> 消耗设置 -[OK]-> 乐队确认

活动期间羁绊页只有「下一步」，后面还有（第一次）活动故事解锁 -[关闭]-> 获得活动pt达成奖励 -[OK]->
活动结算页（活动pt），它和平时的羁绊页一样有「再次演出」。以后的活动可能还会多出别的页面：离开结算页时
看到「下一步」就点。未知画面先尝试关闭，仍无进展时限制次数重启游戏。

每天游戏日期变更时弹窗要求回到标题画面::

    日期变更 -[前往标题画面]-> 标题 -[TAP TO START]-> 加载 → 登录奖励（×n，每页领取后弹「获得奖励」-[OK]->）
    → 公告 -[关闭]-> 主界面 -[演出]-> 演出首页 -[自由演出]-> 乐曲选择

游戏更新后登录时先弹「数据下载」，点 OK 下载追加数据；要求更新安装包（「检测到新版本」）时任务停下，等玩家自己更新。

游戏闪退（一直认不出画面、进程也不在了）或标题画面点击无反应时，经 adb 重启游戏，同样从标题画面重新登录。

挑战演出（``loop.challenge``，部分活动期间开放）从演出首页的「挑战演出」进，乐曲选择、乐队确认页换成挑战演出的，
消耗 CP 而不是 LB（见 :mod:`.challenge`）；之后的演奏、结算和自由演出一样。
试炼演出（``loop.trial``）从「试炼乐曲」进入活动选曲页，乐队确认页消耗 LB。

激奏舞台（``loop.arena``）从演出首页的「激奏舞台」进，激奏舞台首页代替乐队确认页（选乐队、设 LB 消耗、LIVE START），
匹配后转盘定歌、打设定的难度（见 :mod:`.arena`）；结算页和自由演出一样，「再次演出」回到激奏舞台首页。

开了 ``loop.use_skip`` 时，自由演出先用乐队确认页的「跳过」（每天有次数）消耗 LB::

    乐队确认 -[跳过]-> 确认跳过（和消耗设置一样选消耗）-[跳过]-> 跳过结果 -[下一步]-> 跳过结果（活动pt）-[OK]-> 乐队确认
"""

from __future__ import annotations

import logging
import math
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from concurrent.futures import Future
from pathlib import Path

import cv2
import numpy as np

from ..config import TRIAL_LB_COST, Config
from ..device.base import FrameSource
from ..humanize import Humanizer
from ..player.guard import load_template, pause_visible
from ..records import Chore, RecordStore, game_day
from ..result_reader import OcrItem, ResultCounts, find_labels, merge, parse_int, parse_totals
from ..runner import (
    ArenaMaintenance,
    GameDateChanged,
    GameUpdateRequired,
    LbExhausted,
    LiveNotStarted,
    NavigationError,
    ScreenFrozen,
    ServerMaintenance,
    SongLabel,
    UnexpectedSkip,
)
from .jacket import JacketMatcher, crop_jacket
from .ocr import MaaOcr
from .screens import (
    ARENA_MAINTENANCE_HOME_ROI,
    BOTTOM_LEFT_ROI,
    CHECKIN_REWARD_MODES,
    CHECKIN_REWARDS,
    CLOSE_ROI,
    CP_RADIO,
    LB_ALL_CHECK,
    LB_LIST_DRAG,
    LB_MAX_COST,
    LB_PLUS_X,
    LB_TAB_ITEMS,
    LB_TAB_OTHERS,
    LEVEL_ROI,
    NEXT_ROI,
    NOTIFY_LOGO_Y,
    OK_POPUP_ROI,
    PLAY_SCORE_ROI,
    RECOVER_BLOCK,
    RELOGIN_SCREENS,
    RESULT_COMBO_ROI,
    RESULT_ROW_Y,
    RESULT_SCORE_ROI,
    RESULT_TOTAL_VARIANTS,
    SKIP_ALL_CHECK,
    SKIP_BTN_ROI,
    UNLOCK_CLOSE_ROI,
    LbDrink,
    LbRows,
    Rect,
    Screen,
    GEKISO_DIRECT_ROI,
    arena_failed_like,
    arena_guess,
    band_confirm_song,
    center,
    checkin_reward_dialog,
    checkin_reward_radio,
    classify,
    event_points_close,
    find,
    lb_all_left,
    lb_all_used,
    lb_bar_held,
    lb_bar_timer,
    lb_drinks,
    lb_held,
    lb_preview,
    lb_recover_amount,
    lb_rows,
    loading,
    login_expanded,
    login_rows,
    maintenance_period,
    next_button,
    note_speed,
    parse_level,
    result_cells,
    sdk_point,
    sdk_scale,
    skip_button,
    skip_left,
    story_title,
    title_startable,
    trial_popup_close,
)
from .account import BTN_MENU_CLOSE, AccountMixin
from .ads import AdsMixin
from .arena import (
    ARENA_FAILED_GUESS_S,
    ARENA_OPTIONS_TAP_S,
    ARENA_OPTIONS_WAIT_S,
    ARENA_RETAP_S,
    ARENA_SCREENS,
    ArenaMixin,
)
from .challenge import BTN_CP_CANCEL, CP_CANCEL_ROI, EVENT_LIVE_SCREENS, ChallengeMixin
from .daily import DailyMixin, page_title
from .song_select import (
    BTN_BAND_BACK,
    BTN_DIFFICULTY,
    ListPositions,
    SongSelectMixin,
    filter_open,
    song_locked,
)
from .story import BTN_PLAYER_MENU, BTN_SKIP, BTN_SKIP_CONFIRM, PLAYER_MENU_GAP_S, SKIP_CONFIRM_ROI, StoryMixin

logger = logging.getLogger(__name__)

DESIGN_W, DESIGN_H = 1280, 720

# 找不到按钮文字时使用的固定坐标（1280x720）
BTN_SONG_OK = (1163, 660)  # 乐曲选择：确定
BTN_BACK = (164, 40)  # 左上角主页按钮（设置页点它回到主界面）
BTN_LIVE_START = (1140, 648)
LIVE_TRANSITION_RETRY_S = 6.0  # 慢帧时切换乐队确认、LB 和演出选项可能需要数秒
BTN_OPTIONS_START = (782, 612)  # 演出前选项设置：演出
BTN_OPTIONS_CANCEL = (499, 612)
BTN_NEXT = (1088, 660)  # 结算：下一步
BTN_AGAIN = (1104, 660)  # 结算：再次演出
BTN_CLOSE = (640, 652)  # 达成奖励列表：关闭
EVENT_PROMO_CLOSE_ROI = (920, 40, 290, 180)  # 居中宣传图的右上角，允许弹窗大小变化
BTN_TOGGLE_TIMING = (1212, 396)  # 结算：⇄ 切换 FAST/SLOW
BTN_LB_OK = (640, 658)
BTN_LB_COST = (920, 665)  # 乐队确认页：消耗LB（打开 LIVE BOOST消耗设置）
# 消耗设置弹窗里持有数旁边的「恢复」（打开恢复LIVE BOOST），只在开了 game.lb_refill、LB 不够时点
BTN_LB_RECOVER = (940, 575)
LB_RECOVER_ROI: Rect = (860, 545, 160, 60)
# 恢复LIVE BOOST 弹窗：左取消右 OK。OK 只在开了 game.lb_refill、核对过选中的是「道具」页、数量和预览之后点
# （星钻分页绝不点，「观看广告」分页只有看广告的任务点，见 ads.py）；其余时候只点取消。按钮文字分别只在左右半边找
BTN_LB_RECOVER_CANCEL = (498, 663)
LB_RECOVER_CANCEL_ROI: Rect = (400, 630, 200, 70)
BTN_LB_RECOVER_OK = (782, 663)
LB_RECOVER_OK_ROI: Rect = (680, 630, 200, 70)
# 「将恢复n点LIVE BOOST。确定要恢复吗？」左取消右 OK；「已恢复LIVE BOOST。」只有 OK
BTN_LB_CONFIRM_CANCEL = (497, 572)
BTN_LB_CONFIRM_OK = (782, 572)
LB_CONFIRM_CANCEL_ROI: Rect = (340, 540, 300, 70)
LB_CONFIRM_OK_ROI: Rect = (640, 540, 300, 70)
BTN_LB_RECOVERED_OK = (640, 570)
LB_RECOVERED_OK_ROI: Rect = (540, 540, 200, 60)
BTN_RANK_UP_OK = (640, 550)
BTN_PAUSE_END = (356, 579)  # 暂停：终止
BTN_PAUSE_RETRY = (640, 579)  # 暂停：重试（这首歌从头开始）
BTN_PAUSE_CONTINUE = (923, 579)  # 暂停：继续
BTN_PLAY_PAUSE = (1240, 38)  # 演奏画面右上角的暂停按钮（模板 play_pause.png 的中心）
# 终止确认：右边的「终止」（弹窗标题也是「终止」，只在按钮行找）
BTN_ABORT_CONFIRM = (781, 572)
ABORT_CONFIRM_ROI: Rect = (640, 540, 300, 70)
# 重试确认：和终止确认一样的布局，左边「取消」右边「重试」（弹窗标题也是「重试」）
BTN_RETRY_CANCEL = (497, 572)
BTN_RETRY_CONFIRM = (781, 572)
RETRY_CANCEL_ROI: Rect = (340, 540, 300, 70)
RETRY_CONFIRM_ROI: Rect = (640, 540, 300, 70)
BTN_HOME_LIVE = (1081, 650)  # 主界面：演出
BTN_FREE_LIVE = (872, 350)  # 演出首页：自由演出
TAP_LIVE_END = (640, 650)
BTN_TO_TITLE = (640, 572)  # 日期变更：前往标题画面；连接失败：返回标题画面
BTN_MAINTENANCE_TO_TITLE = (640, 652)  # 服务器维护中：返回标题画面
BTN_ARENA_MAINTENANCE_HOME = (640, 651)  # 功能维护中：返回主页
# 数据下载：左取消右 OK，OK 只在右半边找
BTN_DOWNLOAD_OK = (782, 655)
DOWNLOAD_OK_ROI: Rect = (660, 620, 250, 70)
# 标题画面：TAP TO START（不要点右上角的菜单按钮）
BTN_TAP_TO_START = (950, 585)
# 「开启消息通知」弹窗（B 站 SDK）右上角的 ⓧ，1280x720 下量的，点之前按 sdk_point 换算
BTN_NOTIFY_CLOSE = (822, 171)
TAP_LOGIN_BONUS = (640, 650)  # 登录奖励演出：点下方空白处继续
BTN_REWARD_OK = (640, 659)  # 获得奖励 / GRADE UP 弹窗底部的 OK
BTN_UNLOCK_CLOSE = (640, 570)  # 乐曲解锁 / 故事解锁：关闭
TAP_NEW_SONG = (640, 627)  # 追加乐曲演出：TAP TO NEXT
# 全屏视频点「跳过」后的确认「要跳过这段视频吗？」：左取消右 OK
BTN_VIDEO_SKIP_OK = (782, 570)
VIDEO_SKIP_OK_ROI: Rect = (640, 535, 300, 70)
# 主界面角色对话：点下面的对话框关掉（关掉后这里是主界面底部「招募」「商店」之间的空隙）
TAP_HOME_TALK = (640, 600)
TITLE_TAP_GAP_S = 3.0
# 标题画面出现 TAP TO START 后点了这么久还没反应就重启游戏；回到主界面之前最多重启几次
TITLE_STUCK_S = 60.0
# 标题画面这么久还没出现 TAP TO START（平时 7 秒左右）：多半是被没见过的弹窗挡住了，报错停下，不再干等
TITLE_LOADING_S = 120.0
# 「连接失败」：回到标题画面后等一会儿再登录；进到游戏之前连续这么多次都连不上（断网、维护）就报错
CONNECT_RETRY_WAIT_S = 10.0
MAX_CONNECT_RETRIES = 3
MAX_RESTARTS = 2
# 连续这么久认不出画面就检查一次游戏是否还在运行（闪退后停在桌面上）
APP_CHECK_S = 30.0
# 认不出（或以为还在播动画）的画面这么久一点没变，就是停在了没见过的页面或弹窗上，干等不会变（比 APP_CHECK_S 长，
# 闪退后的桌面先由 _check_app 处理）。模拟器截图没有噪声，停住的画面逐像素相同；动画、转圈的缩略图会变几十上百。
# 认出了的画面点了 FROZEN_TAPS 次以上、这么久一点没变（点的位置不对，或者游戏不响应）也算（标题画面另有 TITLE_STUCK_S）
FROZEN_S = 38.0
FROZEN_THUMB = (160, 90)
FROZEN_DIFF = 4
FROZEN_TAPS = 3
# 未知画面分阶段恢复。按钮位置稳定即可关，下一步或空白处还要看弹窗主体是否静止。
CLOSE_STABLE_S = 2.0
RECOVER_S = 6.0
RECOVER_BACK_S = 12.0
UNKNOWN_SHOT_S = 25.0  # 留图独立于返回键，及时恢复的弹窗只记日志
LAUNCH_GRACE_S = 35.0  # 启动 Logo 和片头不参与通用试点、返回和留图
RECOVER_TAPS = 3
RECOVER_CROSS_ROI: Rect = (800, 0, 480, 300)
RESTART_RESET_S = 12.0  # 登录后主界面可能只闪一下，等确认恢复再清零
# 读结算页之前最多点掉这么多次弹窗。每周第 5 天的第一局最多：达成奖励列表、「已完成演出打卡！」、
# 「演出打卡奖励」（没有预选时先选奖励再点 OK）、又一次「已完成演出打卡！」，有的要点两下才关掉（#132）
RESULT_POPUP_TAPS = 12
# 首次确认结算页后，再读时只需要标题、五行标签、FAST/SLOW 表头、连击和下一步。
# 数字表另按当前帧识别，不能把动画中的数字随这些文字一起缓存。
RESULT_REGIONS: tuple[Rect, ...] = (
    (45, 9, 230, 65), (633, 364, 162, 213), (865, 342, 179, 34), (1032, 510, 208, 61), (947, 622, 286, 82),
)
# 功能维护页的标题、正文、时间区间、返回主页。
ARENA_MAINTENANCE_REGIONS: tuple[Rect, ...] = (
    (515, 20, 250, 56), (577, 148, 560, 54), (575, 286, 570, 47), (564, 622, 152, 62),
)
CHECKIN_TAPS = 3  # 单选按钮最大尝试次数
CHECKIN_OK_TEXT_ROI: Rect = (615, 647, 50, 27)  # 「OK」文字区域，禁用时文字是灰色的
CHECKIN_FORGET_S = 60.0  # 离上次看到「演出打卡奖励」这么久之后再看到，算新的一次（一周才弹一次）
RECOVER_BUTTONS = ("关闭", "取消")
RECOVER_UNSAFE = (*RECOVER_BLOCK, "确认", "OK")
TAP_RECOVER = (640, 600)
# 整幅画面一直在动时的保底。故事播放和角色对话沿用较长的等待时间。
UNKNOWN_STUCK_S = 45.0
RECOVER_SCREENS = (Screen.UNKNOWN, Screen.RESULT_OTHER)
# 按上面两条判断卡住的画面（故事播放画面是认出来了，但一直跳不过去也算卡住；主界面角色对话点了关不掉也是）
STUCK_SCREENS = (*RECOVER_SCREENS, Screen.STORY_PLAYER, Screen.HOME_TALK)
# LB 用完改为消耗 0 后，这么久之内不再尝试按配置消耗（LB 随时间恢复；玩家升级时回满，看到升级画面就重新尝试）
LB_EMPTY_RETRY_S = 30 * 60
# start_live("auto")（挂机不等 LB）：持有 LB 时每局消耗这么多，没有时消耗 0
LB_AUTO_COST = 1
# 不用解锁就能选的最大消耗（T.G.W CARD 10 级解锁 4、14 级解锁 5）
LB_BASE_COST = 3
# 「全部消耗」（每天能用的次数看月卡，一般 1 次）一次最多消耗这么多；持有这么多以上，或者比一局局消耗能省这么多局以上时用（game.lb_auto）
LB_ALL_MAX = 10
LB_ALL_SAVE = 2
# 乐队确认页「跳过」：确认跳过弹窗左「关闭」右「跳过」；跳过结果页右下「下一步」，活动pt页右下「OK」
BTN_SKIP_LIVE = (780, 664)
BTN_SKIP_CLOSE = (497, 657)
BTN_SKIP_LIVE_CONFIRM = (781, 657)
BTN_SKIP_RESULT_OK = (1126, 659)
# 结算页出现约 1s 后可能叠上来的弹窗（首次达成奖励、评级提升及其奖励等），读数前先关掉
RESULT_POPUPS = (Screen.ACHIEVEMENT, Screen.POPUP, Screen.GRADE_UP, Screen.REWARD, Screen.OK_POPUP)
GEKISO_SCREENS = (Screen.GEKISO_SONG_SELECT, Screen.GEKISO_BAND_CONFIRM)
# 已经进入游戏、可以开始任务的画面（启动游戏时等到这些之一）
IN_GAME_SCREENS = frozenset(
    (Screen.HOME, Screen.LIVE_TOP, Screen.SONG_SELECT, Screen.BAND_CONFIRM, *EVENT_LIVE_SCREENS, *GEKISO_SCREENS, Screen.ARENA_TOP)
)
# 乐曲选择、乐队确认页（自由演出和挑战演出的）
SONG_SCREENS = (Screen.SONG_SELECT, Screen.BAND_CONFIRM, *EVENT_LIVE_SCREENS, *GEKISO_SCREENS)
# 随机选曲后选中的还是没解锁的歌时最多点几次
RANDOM_LOCKED_TRIES = 5
# 要重试时还在开场（曲名卡片还没消失，看不到暂停按钮；首音符同步被开场的灯光骗了）：最多等演奏画面出来这么久
INTRO_WAIT_S = 15.0
INTRO_POLL_S = 0.15
# 还在加载（「NOW LOADING」，网络慢时进歌要很久，#98）：每次等 INTRO_WAIT_S，加载完后再等一次开场，最多等这么多次
LOADING_WAIT_ROUNDS = 4
# 单选按钮/复选框选中时中心是白色（约 255），未选中是暗红（约 50）
LIT_THRESHOLD = 150


@dataclass
class _Recovery:
    """一次连续未知画面的恢复进度。背景动画不能重置次数或返回键预算。"""

    since: float
    panel: np.ndarray
    panel_since: float
    close: tuple[int, int] | None = None
    close_since: float = 0.0
    taps: int = 0
    last_action: float = -math.inf
    blocked: bool = False
    tried_close: bool = False
    backed: bool = False
    saved: bool = False

    def observe(self, now: float, panel: np.ndarray, close: tuple[int, int] | None) -> None:
        # 对照初始主体而非相邻两帧，防止把缓慢滚动当成静止。忽略边缘动画和少量闪光。
        if (cv2.absdiff(self.panel, panel) > 12).mean() > 0.05:
            self.panel, self.panel_since = panel, now
        if close is None or self.close is None or math.dist(close, self.close) > 12:
            self.close, self.close_since = close, now


def _near_color(frame: np.ndarray, x: int, y: int, bgr: tuple[int, int, int]) -> bool:
    """固定布局的初筛。抽查小块的均色，转场、弹窗变暗、颜色不符时走整屏。"""
    h, w = frame.shape[:2]
    cx, cy = round(x * w / DESIGN_W), round(y * h / DESIGN_H)
    r = max(1, round(3 * w / DESIGN_W))
    mean = cv2.mean(frame[cy - r:cy + r, cx - r:cx + r])
    return all(abs(v - want) <= 20 for v, want in zip(mean, bgr))


def _close_crosses(frame: np.ndarray, rect: Rect) -> Iterator[tuple[int, int]]:
    """按设计坐标找蓝底白叉，与弹窗文案、背景无关。"""
    left, top, width, height = rect
    roi = crop_jacket(frame, rect)
    if not roi.size:
        return
    roi = cv2.resize(roi, (width, height), interpolation=cv2.INTER_AREA)
    white = cv2.inRange(roi, (205, 205, 205), (255, 255, 255))
    _, _, boxes, _ = cv2.connectedComponentsWithStats(white)
    for bx, by, w, h, area in boxes[1:].tolist():
        # 白叉实测约 28×28，先排除文字、边框和实心圆。
        if not (22 <= w <= 36 and abs(w - h) <= 3 and 0.32 < area / (w * h) < 0.7):
            continue
        cx, cy = bx + w // 2, by + h // 2
        if _promo_cross(roi, cx, cy, w):
            yield left + cx, top + cy


def event_promo_close(frame: np.ndarray) -> tuple[int, int] | None:
    """找居中活动宣传图右上角的蓝底白叉。每期插画和文案不同，不依赖 OCR。"""
    for x, y in _close_crosses(frame, EVENT_PROMO_CLOSE_ROI):
        # 至少两条长直边与按钮中心对齐，排除别处的关闭按钮。左边界按居中布局推算。
        edges = (
            crop_jacket(frame, (x - 7, y + 45, 14, 240)),
            crop_jacket(frame, (DESIGN_W - x - 7, y + 45, 14, 240)),
            crop_jacket(frame, (440, y - 7, 400, 14)).transpose(1, 0, 2),
        )
        if sum(_promo_edge(strip) for strip in edges) >= 2:
            return x, y
    return None


def _promo_cross(roi: np.ndarray, x: int, y: int, size: int) -> bool:
    """白色中心和四条斜臂，正上下左右及斜臂外侧均为蓝色底。"""
    if min(x, y, roi.shape[1] - x, roi.shape[0] - y) < size:
        return False
    icon = cv2.resize(roi[y - size : y + size, x - size : x + size], (56, 56))
    for dx, dy in ((0, 0), (-8, -8), (8, 8), (-8, 8), (8, -8)):
        if icon[27 + dy : 30 + dy, 27 + dx : 30 + dx].mean(axis=(0, 1)).min() < 205:
            return False
    for dx, dy in ((0, -16), (0, 16), (-16, 0), (16, 0), (-15, -15), (15, 15), (-15, 15), (15, -15)):
        b, g, r = icon[27 + dy : 30 + dy, 27 + dx : 30 + dx].mean(axis=(0, 1))
        if not (b > 110 and b - max(g, r) > 35 and r < 125):
            return False
    return True


def _promo_edge(strip: np.ndarray) -> bool:
    """取垂直于边界的两点比较，要求同一位置有超过一半的像素发生明显变化。"""
    if strip.shape[1] < 3 or not strip.size:
        return False
    delta = cv2.absdiff(strip[:, 2:], strip[:, :-2]).max(axis=2)
    return (delta > 16).mean(axis=0).max() > 0.5


def plan_refill(drinks: list[LbDrink], need: int, budget: int | None) -> list[int]:
    """用道具补充 ``need`` 个 LB 时每种饮料各用几瓶（和 ``drinks`` 一一对应）：先用恢复得少的凑，凑不够再用大的
    （多补的 LB 留着下局用），总共不超过 ``budget`` 个（None 为不限）。"""
    plan = [0] * len(drinks)
    gain = 0
    for i in sorted(range(len(drinks)), key=lambda i: drinks[i].lb):
        d = drinks[i]
        while gain < need and plan[i] < d.owned - d.chosen and (budget is None or gain + d.lb <= budget):
            plan[i] += 1
            gain += d.lb
    return plan


def lb_auto_cost(held: int, top: int, all_ok: bool) -> tuple[int, bool]:
    """自动选消耗（game.lb_auto）：持有 ``held`` 个、最大能选 ``top`` 时这一局消耗几个、要不要勾「全部消耗」。

    平时选 ``min(held, top)``（持有不够就全部消耗掉）。「全部消耗」今天还能用（``all_ok``）时，持有 :data:`LB_ALL_MAX`
    个以上（它最多就消耗这么多），或者一局局消耗完要多打 :data:`LB_ALL_SAVE` 局以上，就勾上。
    """
    cost = min(held, top)
    use_all = all_ok and (held >= LB_ALL_MAX or math.ceil(held / max(top, 1)) - 1 >= LB_ALL_SAVE)
    return cost, use_all


@dataclass
class _LbPick:
    """在一个 LB 消耗弹窗里选消耗时的尝试次数。"""

    taps: int = 0  # 点单选按钮、拖列表
    all_taps: int = 0  # 点「全部消耗」
    dragged: bool = False  # 找最大消耗时拖过列表

class GameNavigator(SongSelectMixin, DailyMixin, AdsMixin, StoryMixin, ChallengeMixin, ArenaMixin, AccountMixin):
    def __init__(
        self,
        config: Config,
        source: FrameSource,
        touch,
        ocr: MaaOcr,
        stop: threading.Event | None = None,
        settle_s: float = 1.0,
        jackets: JacketMatcher | Future | None = None,
        restart_app: Callable[[], None] | None = None,
        app_running: Callable[[], bool] | None = None,
        store: RecordStore | None = None,
        app_in_front: Callable[[], bool] | None = None,
        front_window: Callable[[], str | None] | None = None,
        press_back: Callable[[], None] | None = None,
        chores: RecordStore | None = None,
    ):
        self.cfg = config
        # 开了自然操作才生成、记下操作习惯的种子（同一游戏日同一套）
        habit = store.habit_key(config.device.package) if store is not None and config.play.humanize.enabled else None
        self.humanizer = Humanizer(config.play.humanize, habit_key=habit)
        self.source = source
        self.touch = touch
        self.ocr = ocr
        self.stop = stop or threading.Event()
        self.settle_s = settle_s
        self._jackets = jackets
        self.store = store  # 记「全部消耗」今天用过没有
        self._rows_matcher: JacketMatcher | None = None  # 认列表缩略图用（第一次按曲目选歌时建）
        self.list_positions = ListPositions()
        self._filter_status: str | None = None  # 本次运行设好的「游玩状况」筛选（STATUS_OPTIONS 的键），不确定时为 None
        self.restart_app = restart_app
        self.app_running = app_running
        self.app_in_front = app_in_front  # 游戏的界面在前台（认不出的画面上试着点一下恢复之前查）
        # 收到了停止请求、正等这首歌打完（「停止时打完当前这首」，见 songgate.py）：这时游戏不在了就不重启、不干等
        self.stop_pending: Callable[[], bool] = lambda: False
        # 看广告（ads.py）：获得焦点的窗口（``包名/界面``）、按返回键
        self.front_window = front_window
        self.press_back = press_back
        self.last_screen = Screen.UNKNOWN
        self._trace: deque[str] = deque(maxlen=12)
        self._unknown_shots: dict[str, Path] = {}
        self.launch_started_at: float | None = None
        self.debug_shots = False  # MXU「调试日志」或命令行 -v，不能按文件日志级别判断
        self.prev_screen = Screen.UNKNOWN  # 上一次 look 认出的画面
        self._frame = None
        self._promo_close: tuple[int, int] | None = None
        self._items: list[OcrItem] = []
        self._ok_popup_seen: str | None = None  # 同一提示只记一次文字
        self._recovery: _Recovery | None = None
        self._healthy_since: float | None = None
        lb = config.game.lb_cost
        if lb is not None and lb not in range(LB_MAX_COST + 1):
            raise ValueError(f"game.lb_cost 应为 0~{LB_MAX_COST} 或 null，而不是 {lb!r}")
        self._lb_cost: int | None = None  # 本次运行已在游戏里设置并核对过的 LB 消耗
        self._lb_all = False  # 上面设置时勾了「全部消耗」（开始演出后记下今天用过了）
        self._lb_all_out = False  # 本次运行「全部消耗」勾不上（今天的次数用完了？）
        self._lb_all_jam = False  # 本次运行点了也勾不上过（弹窗上写着还剩次数也不再试）
        self._lb_top: int | None = None  # 消耗设置里最大能选几个（看过之后）
        self._lb_capped = False  # 已经提示过 game.lb_cost 超过了能选的最大值
        self.challenge = config.loop.challenge
        self.trial = config.loop.trial
        self.multiplayer = config.loop.multiplayer
        self.gekiso = config.loop.gekiso
        self._gekiso_lb_failed = False
        self._in_trial = False  # 试炼的乐队确认没有模式标志，从选曲页记住它
        if self.gekiso:
            self.song_screen, self.band_screen = GEKISO_SCREENS
        elif self.multiplayer:
            self.song_screen = self.band_screen = Screen.ARENA_TOP
        elif self.trial:
            self.song_screen, self.band_screen = Screen.TRIAL_SONG_SELECT, Screen.TRIAL_BAND_CONFIRM
        elif self.challenge:
            self.song_screen, self.band_screen = Screen.CHALLENGE_SONG_SELECT, Screen.CHALLENGE_BAND_CONFIRM
        else:
            self.song_screen, self.band_screen = Screen.SONG_SELECT, Screen.BAND_CONFIRM
        self._foreign_screens = frozenset((*SONG_SCREENS, Screen.ARENA_TOP)) - {self.song_screen, self.band_screen}
        # 设置 LB 消耗、看持有数的页面（顶栏有 LB、下面有「消耗LB」）
        self._lb_screen = self.band_screen if self.multiplayer or self.trial else Screen.BAND_CONFIRM
        if self.gekiso:
            self._lb_screen = Screen.ARENA_DIFFICULTY  # 自由对战进入难度选择后才出现「消耗LB」
        self._arena_lb: int | None = None  # 激奏舞台这一局开始时的 LB 消耗设置
        self._rank_change_taps = 0  # 激奏舞台段位变化画面点了几次（轮流点两处）
        self._arena_missed = 0  # 激奏舞台连续几局对局开始了却没认出难度选择页
        self._match_failed_at = -ARENA_RETAP_S  # 上次点激奏舞台匹配失败弹窗「关闭」的时刻
        self._failed_like_at: float | None = None  # 开始看到像匹配失败、但认不出文字的弹窗的时刻
        self._options_since = 0.0  # 这次开始看到演出前选项设置的时刻（激奏舞台里等它自己过去）
        self._entry_tapped_at = -math.inf
        self._ready_at = -ARENA_OPTIONS_TAP_S  # 激奏舞台上次点准备完毕的时刻（之后弹出的演出前选项设置点「演出」）
        self._band_templates: dict[str, tuple[np.ndarray, ...]] | None = None  # 激奏舞台首页的乐队标志
        self._arena_right_jackets: JacketMatcher | None = None  # 封面左侧被表情遮住时，只比较右侧
        self.recruit_shots: list[Path] = []  # 这次存下的招募结果截图（存了就要更新统计页的「招募记录」）
        self._chore_store = chores if chores is not None else store  # 做成的看广告、招募、领取任务奖励记在这里（没有就不记）
        self.chores: list[Chore] = []  # 这次记下的（有的话结束时更新统计页）
        self._side_templates: dict[str, np.ndarray | None] = {}  # 主界面左侧入口的图标（第一次用时加载）
        cp = config.game.challenge_cost
        if cp is not None and cp not in CP_RADIO:
            raise ValueError(f"game.challenge_cost 应为 {'/'.join(map(str, CP_RADIO))} 或 null，而不是 {cp!r}")
        if config.game.checkin_reward not in CHECKIN_REWARD_MODES:
            raise ValueError(
                f"game.checkin_reward 应为 {' / '.join(CHECKIN_REWARD_MODES)}，而不是 {config.game.checkin_reward!r}"
            )
        self._reward_pick_taps = 0  # 这一次「演出打卡奖励」里点了几次单选按钮
        self._reward_pick_at = -math.inf  # 上次处理「演出打卡奖励」的时刻
        self._reward_pick_said = False  # 这一次的结果（选了哪个 / 没能选）记过日志了
        self._reward_pick_point: tuple[int, int] | None = None  # 这一次点过的单选按钮（选中后那一行的字读不出来时按它核对）
        self._cp_cost: int | None = None  # 本次运行在游戏里核对过的挑战pt消耗
        self._cp_top: int | None = None  # 自动选消耗（game.challenge_auto）时发现最大能选到这一档（再大的选不中）
        self._challenge_missing = 0  # 连续几次在演出首页没认出「挑战演出」
        self._challenge_taps = 0  # 点了几次「挑战演出」还没进去
        self._lb_empty_at: float | None = None  # 上次因 LB 用完改为消耗 0 的时刻
        # 用道具补充 LB（game.lb_refill）：还能补多少（None 为不限）、已经补了多少、是否不再补充（道具用完、额度用完）
        self._refill_left: int | None = config.game.lb_refill_limit or None
        self._refilled = 0
        self._refill_out = False
        self._title_since: float | None = None  # 标题画面第一次可以点击的时刻
        self._title_wait_since: float | None = None  # 标题画面开始等 TAP TO START 出现的时刻
        self._title_tap_at = -TITLE_TAP_GAP_S
        self._restarts = 0
        self._connect_errors = 0  # 进到游戏之前连续遇到「连接失败」的次数
        self._unknown_since: float | None = None  # 连续认不出画面的起点（每检查一次游戏进程重新计）
        self._app_check_errors = 0  # 认不出画面期间连着几次查不了游戏进程（adb 没反应）
        self._still = None  # (起点, 缩略图)：画面从什么时候起没变过
        self._still_taps = 0  # 那之后点了几次
        self._stuck_since: float | None = None  # 从什么时候起一直认不出画面（不论在不在动）
        self._story_menu_at = -PLAYER_MENU_GAP_S  # 上次点故事播放画面右上角菜单的时刻
        self._pause_template = load_template()  # 认演奏画面右上角的暂停按钮（重试前确认还在演奏）

    # ------------------------------------------------------------ 基础操作

    def _check_stop(self) -> None:
        if self.stop.is_set():
            raise NavigationError("已停止")

    def _sleep(self, seconds: float) -> None:
        if self.stop.wait(seconds):
            raise NavigationError("已停止")

    @property
    def jackets(self) -> JacketMatcher | None:
        """封面匹配器；还在后台加载（见 :func:`~ournotes_auto.context.load_jackets_async`）时等它加载完。"""
        if isinstance(self._jackets, Future):
            if not self._jackets.done():
                logger.info("等曲目封面下载完…")
                while not self._jackets.done():
                    self._sleep(0.2)
            self._jackets = self._jackets.result()
        return self._jackets

    def _jackets_or_none(self) -> JacketMatcher | None:
        """同 :attr:`jackets`，但加载出错时不抛出：记一条警告、之后不再认封面（只认曲名），返回 None。"""
        try:
            return self.jackets
        except NavigationError:
            raise
        except Exception as e:
            logger.warning("曲目封面加载失败，只按曲名认歌：%s", e)
            self._jackets = None
            return None

    def _fixed_screen(self, frame: np.ndarray, result_check: bool) -> tuple[Screen, list[OcrItem]] | None:
        """只在已知布局上合并识别。任一关键位置不符，就在同一帧按完整流程检查弹窗。"""
        if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.shape[2] != 3:
            return None
        if not hasattr(self.ocr, "read_regions"):
            return None
        if result_check and self.last_screen is Screen.RESULT:
            # 灰色奖励按钮、蓝色下一步和表格中部应同时可见。
            if not (
                _near_color(frame, 733, 650, (222, 195, 190))
                and _near_color(frame, 1179, 653, (247, 166, 126))
                and _near_color(frame, 812, 466, (73, 46, 45))
            ):
                return None
            items = self.ocr.read_regions(frame, RESULT_REGIONS)
            self._check_stop()
            if not items or classify(items) is not Screen.RESULT or not next_button(items):
                return None
            labels = find_labels(items)
            if "combo" not in labels or any(
                j not in labels or abs(labels[j].cy - y) > 8 for j, y in RESULT_ROW_Y.items()
            ):
                return None
            # 表头漏字会导致重复点击 ⇄，必须让两列文字和蓝色 FAST 底色相互印证。
            fast, slow = bool(find(items, "FAST")), bool(find(items, "SLOW"))
            header = (255, 169, 0) if fast else (74, 69, 65)
            if fast == slow and _near_color(frame, 885, 352, header):
                return Screen.RESULT, items
        elif (
            self.cfg.loop.arena
            and _near_color(frame, 555, 665, (240, 218, 215))
            and _near_color(frame, 1103, 268, (114, 68, 67))
        ):
            items = self.ocr.read_regions(frame, ARENA_MAINTENANCE_REGIONS)
            self._check_stop()
            if (
                items and classify(items) is Screen.ARENA_MAINTENANCE
                and find(items, "功能维护中", exact=True)
                and find(items, "返回主页", ARENA_MAINTENANCE_HOME_ROI, exact=True)
                and " ~ " in (maintenance_period(items) or "")
            ):
                return Screen.ARENA_MAINTENANCE, items
        return None

    def look(
        self, still_ok: bool = False, blocking_ok: bool = False, *, result_check: bool = False,
    ) -> tuple[Screen, list[OcrItem]]:
        """截图并判断画面。``still_ok``：画面长时间不动也正常（等结算时歌可能还在放），不按 FROZEN_S 判断卡住。

        看到服务器维护页时抛 :class:`ServerMaintenance`（开服之前什么都做不了），激奏舞台任务遇到单项维护时
        点返回主页并抛 :class:`ArenaMaintenance`，要求更新游戏时抛
        :class:`GameUpdateRequired`（要玩家自己去更新），``blocking_ok`` 时照常返回。
        """
        self._check_stop()
        frame, _ = self.source.grab()
        self._check_stop()
        self._frame = frame
        fixed = None if blocking_ok else self._fixed_screen(frame, result_check)
        if fixed is None:
            items = self.ocr.read(frame)
            self._check_stop()
            screen = classify(items)
        else:
            screen, items = fixed
        self._items = items
        # 宣传图文案可能被当成其他页面的标题或按钮，优先按图形识别，保留维护和强制更新提示。
        self._promo_close = None
        if isinstance(frame, np.ndarray) and screen not in (
            Screen.MAINTENANCE, Screen.ARENA_MAINTENANCE, Screen.UPDATE_REQUIRED
        ):
            self._promo_close = event_promo_close(frame)
            if self._promo_close is not None:
                screen = Screen.EVENT_PROMO
        if screen is Screen.TRIAL_SONG_SELECT:
            self._in_trial = True
        elif self._in_trial and screen is Screen.CHALLENGE_SONG_SELECT:
            # 试炼标记偶尔漏读时，试炼选曲页会被识别为挑战选曲页。
            screen = Screen.TRIAL_SONG_SELECT
        elif screen in RELOGIN_SCREENS or screen in (
            Screen.HOME, Screen.LIVE_TOP, Screen.SONG_SELECT, Screen.CHALLENGE_BAND_CONFIRM
        ):
            self._in_trial = False
        elif screen is Screen.BAND_CONFIRM and self._in_trial:
            screen = Screen.TRIAL_BAND_CONFIRM
        # 故事播放画面也是名牌加台词，可能认成主界面角色对话：先按右上角的菜单按钮认
        if screen in (Screen.UNKNOWN, Screen.HOME_TALK) and isinstance(frame, np.ndarray) and self._player_menu_button():
            screen = Screen.STORY_PLAYER
        # 激奏舞台任务里认不出的画面：还没适配的语言（#105）按不分语言的特征猜是哪一页（简中等照常按文字认，不走这里）
        guessed = False
        if screen is Screen.UNKNOWN and self.multiplayer and (guess := arena_guess(items)) is not None:
            screen, guessed = guess, True
        # 匹配失败的弹窗（#113）认不出文字时：中间偏下只有「关闭」、停了 ARENA_FAILED_GUESS_S 没过去才算
        if screen is Screen.UNKNOWN and self.multiplayer and arena_failed_like(items):
            now = time.monotonic()
            if self._failed_like_at is None:
                self._failed_like_at = now
            if now - self._failed_like_at >= ARENA_FAILED_GUESS_S:
                screen, guessed = Screen.ARENA_MATCH_FAILED, True
        else:
            self._failed_like_at = None
        if screen != self.last_screen:
            self._entry_tapped_at = -math.inf
            self._trace.append(screen.name)
            logger.debug("画面：%s%s", screen, "（认不出文字，按位置猜的）" if guessed else "")
        self.prev_screen, self.last_screen = self.last_screen, screen
        if screen is Screen.TITLE or screen in IN_GAME_SCREENS:
            self.launch_started_at = None
        if screen in EVENT_LIVE_SCREENS:
            self._challenge_taps = 0
        if screen is Screen.MAINTENANCE and not blocking_ok:
            period = maintenance_period(items)
            raise ServerMaintenance(f"服务器维护中{f'（维护时间 {period}）' if period else ''}")
        if screen is Screen.ARENA_MAINTENANCE and self.cfg.loop.arena and not blocking_ok:
            period = maintenance_period(items)
            self._leave_arena_maintenance(items)
            raise ArenaMaintenance(f"激奏舞台维护中{f'（维护时间 {period}）' if period else ''}")
        if screen is Screen.UPDATE_REQUIRED and not blocking_ok:
            raise self._fail("游戏有新版本，请先手动更新游戏（到应用商店下载最新版本）", GameUpdateRequired)
        if screen not in (Screen.TITLE, Screen.UNKNOWN):
            self._title_since = self._title_wait_since = None
        if screen in (Screen.TITLE, Screen.DATE_CHANGE):
            self._filter_status = None  # 重新登录后游戏里的筛选不一定还是原来的
        if screen not in IN_GAME_SCREENS:
            self._healthy_since = None
        elif self._healthy_since is None:
            self._healthy_since = time.monotonic()
        if screen is Screen.RESULT or (
            self._healthy_since is not None and time.monotonic() - self._healthy_since >= RESTART_RESET_S
        ):
            self._restarts = 0
        if screen in IN_GAME_SCREENS:  # 激奏舞台连着打时可以一直不回主界面（#130）
            self._connect_errors = 0
        restarts = self._restarts
        if screen is Screen.UNKNOWN:
            self._check_app()
        else:
            self._unknown_since = None
            self._app_check_errors = 0
        # 等待演奏、匹配、下载时，既不试点也不按未知页超时重启。闪退仍由 _check_app 处理。
        protected = still_ok or screen is Screen.ARENA_MATCHING
        if not protected and screen in RECOVER_SCREENS:
            protected = loading(items) or bool(find(items, "SCORE", PLAY_SCORE_ROI) or find(items, "正在匹配")) or (
                isinstance(frame, np.ndarray) and self._in_play(frame)
            )
        if protected or screen not in RECOVER_SCREENS:
            self._recovery = None
        if self._restarts == restarts:
            self._check_frozen(screen, protected)
        if self._restarts == restarts:
            # 日常、故事列表有自己的标题，主分类器会返回 UNKNOWN。滚动选条目时不能累计未知页超时。
            known_page = screen is Screen.UNKNOWN and (page_title(items) is not None or story_title(items) is not None)
            self._check_stuck(screen, protected or known_page)
        if self._restarts != restarts:
            # 不把重启之前的按钮交给调用方。
            self._reset_screen_watch()
            self.last_screen, self._items = Screen.UNKNOWN, []
            return self.last_screen, self._items
        return screen, items

    def _heal_display_id(self) -> None:
        """游戏在运行却一直认不出画面时，按包名重新解析一次 display_id（#58）。

        自动重启后如果 display_id 被解析成了模拟器桌面之类的非游戏画面（见 ``wait_for_game_display``），
        对着那个画面 OCR 永远认不出。这里查一次按包名的值，变了就换过来，让下一帧截到游戏的画面。
        """
        ipc = getattr(self.source, "ipc", None)
        if ipc is None or not hasattr(ipc, "game_display_id"):
            return
        try:
            d = ipc.game_display_id()
        except Exception as e:  # DLL 偶发异常不该让导航崩掉
            logger.debug("重新解析 display_id 失败：%s", e)
            return
        if d < 0 or d == ipc.display_id:
            return
        logger.warning("认不出画面，游戏的 display_id 变成了 %s（当前 %s），改用新的", d, ipc.display_id)
        ipc.display_id = d

    def _check_app(self) -> None:
        """一直认不出画面时确认游戏还在运行，闪退了就重新启动（之后从标题画面重新登录）。"""
        if self.app_running is None:
            return
        t = time.monotonic()
        if self._unknown_since is None:
            self._unknown_since = t
        if t - self._unknown_since < APP_CHECK_S:
            return
        self._unknown_since = t
        try:
            running = self.app_running()
        except (OSError, subprocess.SubprocessError) as e:
            logger.warning("检查游戏进程失败：%s", e)
            self._app_check_errors += 1
            # 正等着停止：连着两次都查不了（不是一时的）就不再干等；只有一次时照常接着等
            if self.stop_pending() and self._app_check_errors >= 2:
                raise self._fail("认不出画面，也确认不了游戏还在运行（模拟器没反应？）") from e
            return
        self._app_check_errors = 0
        if running:
            self._heal_display_id()
            return
        if self.stop_pending():  # 正等着停止：游戏都不在了，不用再把它启动起来
            raise self._fail("游戏没有在运行")
        if self.restart_app is None or self._restarts >= MAX_RESTARTS:
            raise self._fail("游戏没有在运行（可能闪退了）")
        logger.warning("游戏没有在运行（可能闪退了），重新启动（截图 %s）", self._save_navigation_shot("unknown"))
        self._restarts += 1
        self._relaunch()

    def _relaunch(self) -> None:
        """重启后重新保护片头，不沿用上次的未知画面和卡住计时。"""
        assert self.restart_app is not None
        self.launch_started_at = time.monotonic()
        self.restart_app()
        self._reset_screen_watch()

    def _reset_screen_watch(self) -> None:
        """游戏画面被中断，下一帧重新观察。保留重启次数限制。"""
        self._recovery = self._still = self._stuck_since = self._unknown_since = None
        self._still_taps = 0

    def _check_frozen(self, screen: Screen, still_ok: bool) -> None:
        """画面 FROZEN_S 内一点没变，而且认不出（或以为还在播动画）、或者认出了但点了 FROZEN_TAPS 次都没反应：重启游戏；
        不能重启（重启次数用完）时抛 :class:`ScreenFrozen` 让任务停下，不再反复重试。要能确认游戏还在运行才判断。"""
        if still_ok or screen is Screen.TITLE or self.app_running is None:
            self._still = None
            return
        if not isinstance(self._frame, np.ndarray):  # 测试里用画面名代替截图
            self._still = None
            return
        gray = cv2.cvtColor(self._frame, cv2.COLOR_BGR2GRAY)
        thumb = cv2.resize(gray, FROZEN_THUMB, interpolation=cv2.INTER_AREA)
        now = time.monotonic()
        if self._still is None or int(cv2.absdiff(self._still[1], thumb).max()) > FROZEN_DIFF:
            self._still = (now, thumb)
            self._still_taps = 0
            return
        since = self._still[0]
        unknown = screen in STUCK_SCREENS
        if now - since < FROZEN_S or not (unknown or self._still_taps >= FROZEN_TAPS):
            return
        try:
            running = self.app_running()
        except (OSError, subprocess.SubprocessError) as e:
            logger.warning("检查游戏进程失败：%s", e)
            running = False
        if not running:
            self._still = (now, thumb)  # 过一阵再查
            return
        if unknown:
            why = f"画面 {now - since:.0f}s 没有变化，也认不出是什么页面（可能是没见过的页面或弹窗）"
        else:
            why = f"{screen}点了 {self._still_taps} 次，画面 {now - since:.0f}s 都没有变化（点的位置不对或者游戏没反应）"
        self._restart_stuck(why, ScreenFrozen)

    def _check_stuck(self, screen: Screen, still_ok: bool) -> None:
        """保底：一直认不出画面（画面在动，_check_frozen 不管）UNKNOWN_STUCK_S，就重启游戏。加载、下载中不算；
        不能重启游戏（没有 ``restart_app``）时不管，等导航自己超时。"""
        if still_ok or screen not in STUCK_SCREENS or self.restart_app is None:
            self._stuck_since = None
            return
        now = time.monotonic()
        if self._stuck_since is None:
            self._stuck_since = now
        elif now - self._stuck_since >= (UNKNOWN_STUCK_S if screen in RECOVER_SCREENS else 150.0):
            self._restart_stuck(f"{now - self._stuck_since:.0f}s 都认不出是什么页面（可能是没见过的页面或演出）")

    def _restart_stuck(self, why: str, error: type[NavigationError] = NavigationError) -> None:
        """卡在认不出的画面上：重启游戏（之后从标题画面重新登录）；不能重启或确认恢复前已经重启了
        MAX_RESTARTS 次时抛 ``error``。"""
        self._still = self._stuck_since = None
        if self.restart_app is None or self._restarts >= MAX_RESTARTS:
            raise self._fail(why, error)
        logger.warning("%s，重启游戏（截图 %s）", why, self._save_navigation_shot(self.last_screen.name.lower()))
        self._restarts += 1
        self._relaunch()

    def tap(self, point: tuple[int, int], what: str = "") -> None:
        if self.humanizer.enabled:
            # 只对已识别按钮的中心做小幅偏移；固定坐标、单选框和未知画面不猜可点击范围。
            for it in self._items:
                if math.dist(center(it), point) <= 1 and it.w >= 12 and it.h >= 12:
                    point = (
                        point[0] + self.humanizer.rng.uniform(-min(3, it.w / 6), min(3, it.w / 6)),
                        point[1] + self.humanizer.rng.uniform(-min(2, it.h / 6), min(2, it.h / 6)),
                    )
                    break
            # 演出选项、重试、多人准备等有同步时限的步骤不增加等待。
            if self.last_screen in (Screen.HOME, Screen.LIVE_TOP, Screen.SONG_SELECT, Screen.CHALLENGE_SONG_SELECT,
                                    Screen.TRIAL_SONG_SELECT, Screen.BAND_CONFIRM, Screen.TRIAL_BAND_CONFIRM):
                self._sleep(self.humanizer.menu_delay())
        w, h = self.source.size
        x, y = round(point[0] * w / DESIGN_W), round(point[1] * h / DESIGN_H)
        logger.debug("点击 %s (%d,%d)", what, x, y)
        self._check_stop()
        self.touch.tap(x, y)
        self._trace.append(f"({x},{y})")
        self._still_taps += 1

    def _button(
        self, items: list[OcrItem], text: str, default: tuple[int, int], roi: Rect | None = None
    ) -> tuple[int, int]:
        # 必须完全相等：「演出」按钮所在弹窗的标题「演出前选项设置」也包含「演出」
        it = find(items, text, roi, exact=True)
        return center(it) if it is not None else default

    def _lit(self, point: tuple[int, int]) -> bool:
        """最近一帧上 ``point``（设计坐标）附近是否是亮白色（选中的单选按钮/复选框）。"""
        h, w = self._frame.shape[:2]
        x, y = round(point[0] * w / DESIGN_W), round(point[1] * h / DESIGN_H)
        r = max(1, round(3 * w / DESIGN_W))
        return float(self._frame[y - r : y + r + 1, x - r : x + r + 1].mean()) > LIT_THRESHOLD

    def save_debug(self, name: str, frame=None) -> Path | None:
        frame = self._frame if frame is None else frame
        if frame is None:
            return None
        signature = None
        if name == "unknown" and isinstance(frame, np.ndarray):
            small = cv2.resize(frame, (9, 8), interpolation=cv2.INTER_AREA)
            gray = small.mean(axis=2) if small.ndim == 3 else small
            signature = f"{int(gray.mean()) // 16:x}" + np.packbits(gray[:, 1:] > gray[:, :-1]).tobytes().hex()
            if signature in self._unknown_shots:
                return self._unknown_shots[signature]
            if len(self._unknown_shots) >= 8:
                return None
            name = f"unknown_{signature}"
        path = Path("debug/nav") / f"{time.strftime('%Y%m%d_%H%M%S')}_{name}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        # cv2.imwrite 不支持非 ASCII 路径（项目目录可能含中文）
        ok, buf = cv2.imencode(".png", frame)
        if not ok:
            return None
        path.write_bytes(buf.tobytes())
        if signature:
            self._unknown_shots[signature] = path
        return path

    def debug_shot(self, name: str) -> Path | None:
        """截一张现在的画面存到 debug/nav（出问题时留个底）；截图或保存失败时为 None，不影响流程。"""
        try:
            frame, _ = self.source.grab()
            return self.save_debug(name, frame)
        except Exception as e:  # 只是留底用的：模拟器没反应、磁盘写不了都不该让任务出错
            logger.debug("留底的截图没存成：%s", e)
            return None

    def _save_navigation_shot(self, name: str) -> Path | None:
        try:
            return self.save_debug(name)
        except (OSError, cv2.error) as e:
            logger.warning("导航截图保存失败：%s", e)
            return None

    def _fail(self, message: str, error: type[NavigationError] = NavigationError) -> NavigationError:
        logger.debug("导航轨迹 %s", " > ".join([*self._trace, self.last_screen.name]))
        path = self._save_navigation_shot(self.last_screen.name.lower())
        return error(f"{message}（画面：{self.last_screen}{f'，截图 {path}' if path else ''}）")

    def _leave_arena_maintenance(self, items: list[OcrItem]) -> None:
        self.tap(self._button(items, "返回主页", BTN_ARENA_MAINTENANCE_HOME, ARENA_MAINTENANCE_HOME_ROI), "返回主页")

    def _tap_entry(self, point: tuple[int, int], what: str) -> None:
        """慢帧下同一页面可能持续多个识别周期，给上次点击留出切页时间。"""
        if time.monotonic() - self._entry_tapped_at >= 3.0:
            self.tap(point, what)
            self._entry_tapped_at = time.monotonic()

    def _close_unexpected_skip(self, items: list[OcrItem]) -> None:
        # 只有 skip_live 可以确认消耗。即使开启跳过，其他流程也不能替它确认。
        self._tap_entry(self._button(items, "关闭", BTN_SKIP_CLOSE, BOTTOM_LEFT_ROI), "关闭意外的确认跳过")

    def _common_step(self, screen: Screen, items: list[OcrItem]) -> bool:
        """与目标无关的通用处理（关弹窗、翻页），做了操作返回 True。"""
        if screen is Screen.LIVE_END:
            self.tap(TAP_LIVE_END, "LIVE CLEAR")
        elif screen is Screen.ARENA_MAINTENANCE:
            self._leave_arena_maintenance(items)  # 其他任务遇到上次留下的弹窗，返回主页后照常继续
        elif screen is Screen.EVENT_PROMO and self._promo_close is not None:
            self.tap(self._promo_close, "关闭活动宣传弹窗")
        elif screen in (Screen.ACHIEVEMENT, Screen.POPUP):
            if close := event_points_close(items):
                self.tap(center(close), "关闭全服活动进度")
            elif close := trial_popup_close(items):
                self.tap(center(close), "关闭试炼弹窗")
            elif find(items, "前往帮助"):  # 说明有好几页时「关闭」到最后一页才亮
                self._help_step(items)
            else:
                self.tap(self._button(items, "关闭", BTN_CLOSE), "关闭")
        elif screen is Screen.UNLOCK:
            what = find(items, "现在可以选择") or find(items, "已解锁")
            logger.info("解锁：%s", what.text.strip() if what else "（没认出内容）")
            self.tap(self._button(items, "关闭", BTN_UNLOCK_CLOSE, UNLOCK_CLOSE_ROI), "关闭")
        elif screen is Screen.NEW_SONG:
            self.tap(TAP_NEW_SONG, "TAP TO NEXT")
        elif screen is Screen.HOME_TALK:
            self.tap(TAP_HOME_TALK, "关闭角色对话")
        elif screen in (Screen.RESULT,Screen.RESULT_REWARD, Screen.RESULT_EXP_NEXT):
            self.tap(self._button(items, "下一步", BTN_NEXT), "下一步")
        elif screen is Screen.RESULT_OTHER and (it := next_button(items)):
            # 没见过的结算页（活动可能多出几页）。读判定数时不经过这里，所以看到「下一步」就点
            self.tap(center(it), "下一步")
        elif screen is Screen.RESULT_EXP:
            self.tap(self._button(items, "再次演出", BTN_AGAIN), "再次演出")
        elif screen is Screen.RANK_UP:
            self._lb_empty_at = None
            self.tap(self._button(items, "OK", BTN_RANK_UP_OK), "OK")
        elif screen is Screen.SKIP_CONFIRM:
            self._close_unexpected_skip(items)
        elif screen is Screen.LB_SETTING:
            self.tap(BTN_LB_OK, "OK")  # 保持当前 LB 设置
        elif screen is Screen.CP_SETTING:
            self.tap(self._button(items, "取消", BTN_CP_CANCEL, CP_CANCEL_ROI), "取消")
        elif screen is Screen.LB_RECOVER:
            self._cancel_lb_recover(items)
        elif screen is Screen.LB_RECOVER_CONFIRM:  # 没在补充 LB 时不确认
            self.tap(self._button(items, "取消", BTN_LB_CONFIRM_CANCEL, LB_CONFIRM_CANCEL_ROI), "取消")
        elif screen is Screen.LB_RECOVERED:
            self.tap(self._button(items, "OK", BTN_LB_RECOVERED_OK, LB_RECOVERED_OK_ROI), "OK")
        elif screen is Screen.LIVE_OPTIONS:
            now = time.monotonic()
            if self.prev_screen is not screen:
                self._options_since = now
            if self.multiplayer and self._arena_options_start(items):  # 刚点了准备完毕弹出的（#111）：点「演出」
                return True
            if self.multiplayer and now - self._options_since < ARENA_OPTIONS_WAIT_S:
                # 激奏舞台里是点了准备完毕后弹出的（#111），点取消会撤回准备：不点，等对局开始
                if self.prev_screen is not screen:
                    logger.info("激奏舞台里的演出前选项设置不点取消（会撤回准备），等对局开始")
                return True
            self.tap(self._button(items, "取消", BTN_OPTIONS_CANCEL), "取消")
        elif screen is Screen.SETTINGS:
            self.tap(BTN_BACK, "返回")
        elif screen is Screen.PAUSE:
            logger.warning("演出处于暂停状态，终止本次演出")
            self.tap(self._button(items, "终止", BTN_PAUSE_END), "终止")
        elif screen is Screen.ABORT_CONFIRM:
            self.tap(self._button(items, "终止", BTN_ABORT_CONFIRM, ABORT_CONFIRM_ROI), "终止")
        elif screen is Screen.RETRY_CONFIRM:
            # 重试只在 retry_live 里确认；别处看到说明演奏已经不管了，回到暂停菜单按上面终止
            self.tap(self._button(items, "取消", BTN_RETRY_CANCEL, RETRY_CANCEL_ROI), "取消")
        elif screen is Screen.HOME:
            self._tap_entry(BTN_HOME_LIVE, "演出")
        elif screen is Screen.LIVE_TOP:
            if self.challenge or self.trial:
                return self._enter_challenge(items)
            if self.multiplayer:
                return self._enter_arena(items)
            self._tap_entry(self._button(items, "自由演出", BTN_FREE_LIVE), "自由演出")
        elif screen in ARENA_SCREENS:
            return self._arena_step(screen, items)
        elif screen in self._foreign_screens:
            # 挑战演出、激奏舞台和自由演出的页面互相走错了：退回演出首页再进。连续两次认出才退（页面淡入时可能认错）
            if self.prev_screen is not screen:
                return False
            self.tap(BTN_BAND_BACK, "返回")
        elif screen is Screen.DATE_CHANGE:
            logger.info("游戏日期变更，回到标题画面重新登录")
            self.tap(self._button(items, "前往标题画面", BTN_TO_TITLE), "前往标题画面")
        elif screen is Screen.TITLE:
            self._on_title(items)
        elif screen is Screen.NOTIFY:
            self.tap(sdk_point(BTN_NOTIFY_CLOSE, sdk_scale(items, NOTIFY_LOGO_Y)), "关闭「开启消息通知」")
        elif screen is Screen.NOTIFY_PERMISSION:
            # 系统弹窗也按 dp 排版，位置随分辨率 / DPI 变，而且紧挨着上面的「允许」：只按认出的文字点
            if not (it := find(items, "不允许", exact=True)):
                return False
            self.tap(center(it), "不允许发送通知")
        elif screen is Screen.TITLE_MENU:
            self.tap(BTN_MENU_CLOSE, "关闭")
        elif screen is Screen.USER_CENTER:
            self._user_center_back(items)
        elif screen is Screen.LOGIN_HISTORY:
            # 账号退出了登录（不是切换账号时）：登录上次登录的账号；列表展开着时选第一行（最近登录的）
            if login_expanded(items):
                if not (rows := login_rows(items)):
                    return False
                self.tap(center(rows[0]), "选择最近登录的账号")
            else:
                logger.warning("账号未登录，登录上次登录的账号")
                self._login(items)
        elif screen is Screen.CONNECT_ERROR:
            self._connect_errors += 1
            if self._connect_errors > MAX_CONNECT_RETRIES:
                # 任务下一轮再看到「连接失败」时照样等一会儿、重新登录，不一看到就报错（#130）
                self._connect_errors = 0
                raise self._fail(f"连续 {MAX_CONNECT_RETRIES} 次重新登录都连接失败（网络或服务器问题）")
            logger.warning("连接失败（发生网络连接错误），%.0f 秒后回到标题画面重新登录", CONNECT_RETRY_WAIT_S)
            self._sleep(CONNECT_RETRY_WAIT_S)
            self.tap(self._button(items, "返回标题画面", BTN_TO_TITLE), "返回标题画面")
        elif screen is Screen.DATA_DOWNLOAD:
            logger.info("下载追加的游戏数据")
            self.tap(self._button(items, "OK", BTN_DOWNLOAD_OK, DOWNLOAD_OK_ROI), "OK（数据下载）")
        elif screen is Screen.LOGIN_BONUS:
            self.tap(TAP_LOGIN_BONUS, "登录奖励")
        elif screen in (Screen.REWARD, Screen.GRADE_UP, Screen.BOND_UP):
            if screen is Screen.REWARD and checkin_reward_dialog(items) and self._pick_checkin_reward(items):
                return True  # 点了单选按钮：下一帧核对选中了再点 OK
            self.tap(self._button(items, "OK", BTN_REWARD_OK, CLOSE_ROI), "OK")
        elif screen is Screen.SKIPPABLE:
            logger.info("跳过演出：%s", " / ".join(it.text.strip() for it in items))
            self.tap(center(skip_button(items)), "跳过")
        elif screen is Screen.VIDEO_SKIP:
            # 上面点「跳过」弹出的确认（乐队周年纪念视频等）：点 OK 才真的跳过，不消耗东西
            self.tap(self._button(items, "OK", BTN_VIDEO_SKIP_OK, VIDEO_SKIP_OK_ROI), "OK（跳过视频）")
        elif screen is Screen.STORY_PLAYER:
            # 菜单展开要一点时间，点了没反应隔一会儿再点（展开到一半再点会收起来）
            now = time.monotonic()
            if now - self._story_menu_at < PLAYER_MENU_GAP_S:
                return False
            self._story_menu_at = now
            self.tap(BTN_PLAYER_MENU, "故事菜单")
        elif screen is Screen.STORY_MENU:
            self.tap(BTN_SKIP, "SKIP")
        elif screen is Screen.STORY_SKIP:
            logger.info("跳过故事")
            self.tap(self._button(items, "跳过", BTN_SKIP_CONFIRM, SKIP_CONFIRM_ROI), "跳过")
        elif screen is Screen.OK_POPUP:
            # 仅记录文字。反复点不掉时仍由卡住或超时逻辑留图。
            texts = " / ".join(it.text.strip() for it in items)
            if texts != self._ok_popup_seen:
                self._ok_popup_seen = texts
                logger.info("只有 OK 的提示，点击继续：%s", texts)
            self.tap(self._button(items, "OK", BTN_REWARD_OK, OK_POPUP_ROI), "OK")
        elif screen in RECOVER_SCREENS:
            return self._recover(items)
        else:
            return False
        return True

    def _pick_checkin_reward(self, items: list[OcrItem]) -> bool:
        """按配置选奖励。默认保留预选项，OK 灰掉时才选星钻。

        点了单选按钮返回 True，下一帧重新核对。可以确认时返回 False，由调用方点 OK。
        """
        has_frame = isinstance(self._frame, np.ndarray)
        ok_disabled = has_frame and crop_jacket(self._frame, CHECKIN_OK_TEXT_ROI).min(axis=2).max() <= LIT_THRESHOLD
        want = CHECKIN_REWARDS.get(self.cfg.game.checkin_reward)
        if want is None:
            if not ok_disabled:
                return False
            want = CHECKIN_REWARDS["gems"]
        now = time.monotonic()
        if now - self._reward_pick_at > CHECKIN_FORGET_S:
            self._reward_pick_taps, self._reward_pick_said, self._reward_pick_point = 0, False, None
        self._reward_pick_at = now
        radio = checkin_reward_radio(items, want) or self._reward_pick_point
        if radio is None:
            why = "列表里没找到这一项"
        elif not has_frame:
            why = "看不了画面"
        elif not ok_disabled and self._lit(radio):
            if not self._reward_pick_said:
                self._reward_pick_said = True
                logger.info("演出打卡奖励：选「%s」（截图 %s）", want, self.save_debug("checkin_reward"))
            return False
        elif self._reward_pick_taps >= CHECKIN_TAPS:
            why = f"点了 {CHECKIN_TAPS} 次还没选中"
        else:
            self._reward_pick_taps += 1
            self._reward_pick_point = radio
            self.tap(radio, f"选 {want}")
            return True
        if ok_disabled:
            raise self._fail(f"无法确认演出打卡奖励：没能选「{want}」（{why}），OK 仍为灰色")
        if not self._reward_pick_said:
            self._reward_pick_said = True
            shot = self.save_debug("checkin_reward")
            logger.warning("演出打卡奖励：没能选「%s」（%s），照旧拿游戏里选中的那个（截图 %s）", want, why, shot)
        return False

    def _recover(self, items: list[OcrItem], *, close_only: bool = False) -> bool:
        """只在调用方没认出页面时尝试恢复。日常子页面、结算读数前只允许关闭。"""
        if self._still is None or self.last_screen not in RECOVER_SCREENS:
            return False
        if self.front_window is None and self.app_in_front is None:
            return False
        now = time.monotonic()
        panel = self._still[1][18:75, 40:120]
        if self._recovery is None:
            since = now if self.launch_started_at is None else max(now, self.launch_started_at + LAUNCH_GRACE_S)
            self._recovery = _Recovery(since, panel, since)
        state = self._recovery
        elapsed = now - state.since
        # 只暂停通用恢复，正常识别、进程检查和卡死保底继续工作。保护期内也要记住支付提示。
        if any(find(items, text) for text in RECOVER_UNSAFE):
            state.blocked = True
        if self.launch_started_at is not None and now - self.launch_started_at < LAUNCH_GRACE_S:
            return False
        if elapsed >= UNKNOWN_SHOT_S and not state.saved:
            state.saved = True
            path = self._save_navigation_shot("unknown")
            if path is not None:
                logger.warning("连续 %.0fs 未识别，保留现场（截图 %s）", elapsed, path)

        button = next((it for text in RECOVER_BUTTONS if (it := find(items, text, exact=True))), None)
        if button is not None:
            close = center(button)
        else:
            crosses = list(_close_crosses(self._frame, RECOVER_CROSS_ROI))
            close = crosses[0] if len(crosses) == 1 else None
            if len(crosses) > 1:
                state.blocked = True
        state.observe(now, panel, close)
        if now - state.last_action < RECOVER_S:
            return False

        stable = now - state.panel_since >= RECOVER_S
        # 无文字时不点固定坐标。黑白转场也不返回。
        blank = not items and np.ptp(self._still[1]) < 12
        fallback = not (close_only or state.blocked or blank or state.backed)
        back = (
            fallback
            and self.press_back is not None
            and elapsed >= RECOVER_BACK_S
            and (stable if close is None else state.taps > 0 and now - state.close_since >= CLOSE_STABLE_S)
        )
        if back:
            what = "返回"
        elif state.taps >= RECOVER_TAPS:
            return False
        elif close is not None:
            if now - state.close_since < CLOSE_STABLE_S:
                return False
            what = f"「{button.text.strip()}」" if button else "右上角 ×"
            point = close
        elif fallback and stable and not state.tried_close and items:
            button = find(items, "下一步", exact=True)
            point = center(button) if button else TAP_RECOVER
            what = "下一步" if button else "下方空白处"
        else:
            return False

        try:
            # 能读窗口时必须确认是游戏界面。广告可能与游戏同包，焦点未知也不能试点。
            if self.front_window is not None:
                if not self._is_game(self._front()):
                    return False
            elif not self.app_in_front():
                return False
        except (OSError, subprocess.SubprocessError) as e:
            logger.debug("检查游戏是否在前台失败：%s", e)
            return False
        self._check_stop()
        state.last_action = now
        if back:
            state.backed = True  # 即使 ADB 超时也不连按，避免退到桌面
            try:
                self.press_back()
            except (OSError, subprocess.SubprocessError) as e:
                logger.warning("未知画面尝试返回失败：%s", e)
                return False
        else:
            self.tap(point, what)
            state.taps += 1
            if close is not None:
                state.tried_close = True
        logger.warning("连续 %.0fs 未识别，尝试%s", elapsed, what)
        return True

    def _on_title(self, items: list[OcrItem]) -> None:
        """标题画面：出现「TAP TO START」后点击登录。日期变更回到标题后曾出现怎么点都没反应的情况
        （登录 SDK 卡住），只能重启游戏。一直不出现「TAP TO START」时报错停下：被没见过的弹窗挡住时
        （之前遇到过「开启消息通知」），标题画面会让导航的超时一直重新计，不会自己结束。"""
        if find(items, "确定") or find(items, "取消") or find(items, "OK", exact=True):
            raise self._fail("标题画面上有未知弹窗")
        now = time.monotonic()
        if not title_startable(items):
            if self._title_wait_since is None:  # 刚启动，还在加载
                self._title_wait_since = now
            elif now - self._title_wait_since > TITLE_LOADING_S:
                raise self._fail(f"标题画面 {TITLE_LOADING_S:.0f}s 没出现 TAP TO START（可能被没见过的弹窗挡住了）")
            return
        self._title_wait_since = None
        if self._title_since is None:
            self._title_since = now
        if now - self._title_since > TITLE_STUCK_S:
            if self.restart_app is None or self._restarts >= MAX_RESTARTS:
                raise self._fail(f"标题画面 {TITLE_STUCK_S:.0f}s 点击无反应")
            logger.warning("标题画面 %.0fs 点击无反应，重启游戏（截图 %s）", now - self._title_since, self._save_navigation_shot("title"))
            self._restarts += 1
            self._title_since = None
            self._relaunch()
        elif now - self._title_tap_at >= TITLE_TAP_GAP_S:
            self.tap(BTN_TAP_TO_START, "TAP TO START")
            self._title_tap_at = now

    # ------------------------------------------------------------ Navigator 接口

    def _display_id(self) -> str:
        """当前截图用的 MuMu display_id（只用于日志；测试里的假截图源没有它）。"""
        ipc = getattr(self.source, "ipc", None)
        return str(getattr(ipc, "display_id", "?"))

    def ensure_in_game(self, timeout_s: float = 180.0) -> Screen:
        """等到进入游戏（主界面或演出相关页面）：沿途点开标题画面、领登录奖励、关公告。"""
        deadline = time.monotonic() + timeout_s
        last_log = time.monotonic()
        while True:
            screen, items = self.look()
            if screen in IN_GAME_SCREENS:
                return screen
            if screen in RELOGIN_SCREENS:
                deadline = time.monotonic() + timeout_s
            if time.monotonic() > deadline:
                raise self._fail(f"{timeout_s:.0f}s 内未能进入游戏")
            acted = self._common_step(screen, items)
            now = time.monotonic()
            if not acted and now - last_log >= 10.0:
                # 诊断（#58）：卡在认不出的画面上时 look() 只在画面变化时记日志，日志里可能只剩
                # 一行「画面：未知」，看不出等了多久、display_id 是多少。这里定期补一条。
                last_log = now
                logger.debug(
                    "还在等进入游戏：画面 %s，display_id %s，距超时还有 %.0fs",
                    screen,
                    self._display_id(),
                    deadline - now,
                )
            self._sleep(self.settle_s if acted else 1.0)

    def relogin(self, timeout_s: float = 180.0) -> Screen:
        """停在服务器维护页时回到标题画面重新登录，等到进入游戏；还在维护时抛 :class:`ServerMaintenance`。"""
        screen, items = self.look(blocking_ok=True)
        if screen is Screen.MAINTENANCE:
            self.tap(self._button(items, "返回标题画面", BTN_MAINTENANCE_TO_TITLE, CLOSE_ROI), "返回标题画面")
            self._sleep(self.settle_s)
        return self.ensure_in_game(timeout_s)

    def restart_game(self, timeout_s: float = 180.0) -> bool:
        """重启游戏，等到重新进入游戏（从标题画面登录）；没法重启（没有 ``restart_app``）时返回 False。"""
        if self.restart_app is None:
            return False
        self._relaunch()
        self._sleep(3.0)  # 别把重启前的画面当成已经在游戏里
        self.ensure_in_game(timeout_s)
        return True

    def ensure_band_confirm(self, difficulty: str | None = None, timeout_s: float = 90.0) -> None:
        deadline = time.monotonic() + timeout_s
        diff = difficulty or self.cfg.game.difficulty
        while True:
            screen, items = self.look()
            if screen is self.band_screen:
                return
            if screen in RELOGIN_SCREENS:
                deadline = time.monotonic() + timeout_s
            if time.monotonic() > deadline:
                raise self._fail(f"{timeout_s:.0f}s 内未能进入{self.band_screen}页")
            if screen is Screen.GEKISO_SONG_SELECT and self.gekiso:
                self.tap(self._button(items, "直接开始", (805, 658), GEKISO_DIRECT_ROI), "直接开始")
                self._wait_leave(screen)
                continue
            if screen is self.song_screen:
                if screen is Screen.SONG_SELECT:
                    if filter_open(items):  # 面板盖住了难度按钮和「确定」
                        self._close_filter()
                        continue
                    if song_locked(items):
                        raise self._fail("选中的歌还没解锁")
                self.tap(BTN_DIFFICULTY[diff], diff.upper())
                self._sleep(0.6)
                self.tap(self._button(items, "确定", BTN_SONG_OK), "确定")
                # 游戏卡的时候过一阵才切到乐队确认页：等它切过去再看，免得再点一遍难度（点在乐队确认页上会打开综合能力详情）
                self._wait_leave(screen)
                acted = True
            else:
                acted = self._common_step(screen, items)
            self._sleep(self.settle_s if acted else 0.5)

    def _wait_leave(self, screen: Screen, timeout_s: float = 4.0) -> None:
        """点了按钮之后等画面离开 ``screen``（最多 ``timeout_s``）。"""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self._sleep(0.5)
            if self.look()[0] is not screen:
                return

    def selected_song(self) -> SongLabel:
        """刚进入乐队确认页时曲名还可能在动画中（曾读成单个「编」字），连续两次读数一致才采用。"""
        prev = None
        for _ in range(6):
            screen, items = self.look()
            if screen not in (Screen.BAND_CONFIRM, Screen.CHALLENGE_BAND_CONFIRM, Screen.TRIAL_BAND_CONFIRM):
                raise self._fail("不在乐队确认页，无法读取曲名")
            title, diff = band_confirm_song(items)
            label = SongLabel(title, diff, parse_level(self.ocr.read_text(self._frame, LEVEL_ROI)))
            if label == prev:
                break
            prev = label
            self._sleep(0.3)
        else:
            logger.debug("乐队确认页读数不稳定，采用最后一次")
        if self.jackets is not None:
            label = label._replace(jacket=self.jackets.identify(crop_jacket(self._frame)))
        logger.debug(
            "乐队确认页：曲名 %r，难度 %s，等级 %s，封面 %s", label.title, label.difficulty, label.level, label.jacket
        )
        return label

    def choose_next_song(self, mode: str) -> None:
        """``random``：点「随机选曲」，等抽到的歌停下来（列表还在滚时去点确定，看到的还是原来那首）。
        选中的还是没解锁的歌（游戏卡、没点上）就再点，点 RANDOM_LOCKED_TRIES 次还是这样就算了（交给 ensure_band_confirm 报错）。"""
        if mode == "current":
            return
        if mode != "random":
            raise ValueError(f"未知的选曲模式：{mode}")
        for i in range(RANDOM_LOCKED_TRIES):
            pick = self.random_song()
            if not pick.locked or pick.only:
                return
            logger.info("随机选曲后选中的还是没解锁的歌（第 %d 次）", i + 1)

    def selected_locked(self) -> bool:
        """选中的歌还没解锁：在乐队确认页时不会（进得去的都解锁了），否则进入乐曲选择页看。"""
        if self.look()[0] is self.band_screen:
            return False
        return song_locked(self.ensure_song_select())

    def _lb_want(self) -> int | None:
        want = self.cfg.game.lb_cost
        if want is None and self.trial:
            return TRIAL_LB_COST
        if want and self._lb_empty_at is not None and time.monotonic() - self._lb_empty_at < LB_EMPTY_RETRY_S:
            return 0
        return want

    def _lb_auto(self) -> int:
        """``auto``：持有 LB 时每局消耗 :data:`LB_AUTO_COST` 个，没有时消耗 0，返回这一局的消耗。

        按乐队确认页顶栏的持有数判断，和现在的消耗设置对不上时才打开消耗设置弹窗，以弹窗上的持有数为准
        （顶栏的字很小，偶尔读错）。顶栏没读出来时：还没设过就打开弹窗；已经按 0 打了 ``LB_EMPTY_RETRY_S``
        （该恢复出一个了）也打开看一次。
        """
        screen, items = self.look()
        bar = lb_bar_held(items) if screen is self._lb_screen else None
        now = time.monotonic()
        if bar is not None:
            check = self._lb_cost != (LB_AUTO_COST if bar else 0)
        elif self._lb_cost == 0:
            check = self._lb_empty_at is None or now - self._lb_empty_at >= LB_EMPTY_RETRY_S
        else:
            check = self._lb_cost is None
        if check:
            before = self._lb_cost
            held = self.set_lb_cost(LB_AUTO_COST, zero_if_empty=True)
            if self._lb_cost == 0:
                self._lb_empty_at = now
            if self._lb_cost != before:
                if self._lb_cost:
                    logger.info("LB 持有 %s 个：每局消耗 %d 个", "?" if held is None else held, self._lb_cost)
                else:
                    logger.info("LB 用完了：消耗 0 接着打，恢复后再消耗")
        return self._lb_cost

    def _idle_lb_short(self, held: int | None) -> bool:
        """自动档挂机只在攒够最大常规消耗时开局或跳过。"""
        return self.cfg.loop.wait_lb and self.cfg.game.lb_auto and (
            held is None or held < self.effective_lb_cost(LB_MAX_COST)
        )

    def _lb_auto_pick(self, lb_short: str) -> int:
        """``game.lb_auto``：按持有数自动选这一局的消耗（:func:`lb_auto_cost`），返回消耗。持有 0 个时 ``lb_short``
        为 ``stop`` 就抛 :class:`LbExhausted`，否则消耗 0。挂机时不足最大常规消耗也要等。

        顶栏读到的持有数算出来的选择和现在的设置一样时不打开消耗设置弹窗；顶栏没读出来、读到 0（顶栏的字很小，
        用完前用弹窗核对）、还不知道最大能选几个、要用道具补充时打开弹窗，在弹窗上按持有数选。
        """
        screen, items = self.look()
        bar = lb_bar_held(items) if screen is self._lb_screen else None
        top = self._lb_top
        if (
            not bar
            or top is None
            or self._lb_cost is None
            or ((self._can_refill() or self.cfg.loop.wait_lb) and bar < top)
            or lb_auto_cost(bar, top, self._lb_all_ok()) != (self._lb_cost, self._lb_all)
        ):
            before = (self._lb_cost, self._lb_all)
            held = self.set_lb_cost(None, refill=self._can_refill())
            if self._idle_lb_short(held):
                raise LbExhausted("LB 不够挂机一局")
            if (self._lb_cost, self._lb_all) != before:
                if self._lb_all:
                    logger.info("LB 持有 %s 个：这局用「全部消耗」", "?" if held is None else held)
                elif self._lb_cost:
                    logger.info("LB 持有 %s 个：每局消耗 %d 个", "?" if held is None else held, self._lb_cost)
                elif lb_short != "stop":
                    logger.info("LB 用完了：消耗 0 接着打，恢复后再消耗")
        if self._lb_cost == 0 and lb_short == "stop":
            raise LbExhausted("LB 已用完")
        return self._lb_cost

    def _lb_all_ok(self) -> bool:
        """「全部消耗」今天还能用：本次运行没发现勾不上，也没记下今天的次数用完了。"""
        if self._lb_all_out:
            return False
        return self.store is None or self.store.lb_all_used(self.cfg.device.package) != game_day()

    def _lb_all_used(self) -> None:
        """记下今天的「全部消耗」次数用完了（之后不再尝试，到游戏日期变更为止）。"""
        self._lb_all_out = True
        if self.store is not None and self.store.lb_all_used(self.cfg.device.package) != game_day():
            self.store.set_lb_all_used(self.cfg.device.package, game_day())

    def _lb_all_back(self) -> None:
        """弹窗上写着「全部消耗」今日还剩次数：之前记下的今天用完了不算数（游戏改了换日时间、旧版本按别的时间记的，
        或者勾不上时猜错了），照样去勾。本次运行点了也勾不上过的不管，免得每局都去点。"""
        if self._lb_all_jam:
            return
        package = self.cfg.device.package
        stale = self.store is not None and self.store.lb_all_used(package) == game_day()
        if stale or self._lb_all_out:
            logger.info("弹窗上写着「全部消耗」今日还剩次数，之前记的今天已用完不算数")
            self._lb_all_out = False
            if stale:
                self.store.set_lb_all_used(package, None)

    def _lb_all_spent(self) -> None:
        """用了一次「全部消耗」：记下今天用了几次。每天能用几次看月卡（一般 1 次，最高档的 5 次），这里不判断用完没有，
        之后的弹窗上写着「今日次数已用完」、或者勾不上时才记下用完了。"""
        if self.store is None:
            logger.info("用了一次「全部消耗」")
            return
        n = self.store.add_lb_all_use(self.cfg.device.package, game_day())
        logger.info("用了一次「全部消耗」（今天第 %d 次）", n)

    def _lb_started(self) -> None:
        """演出开始了：勾了「全部消耗」的话记下用了一次，下一局重新核对消耗设置。"""
        if self._lb_all:
            self._lb_all = False
            self._lb_cost = None
            self._lb_all_spent()

    def skip_live(self, lb_short: str = "zero", timeout_s: float = 30.0) -> bool:
        """自由演出乐队确认页的「跳过」（``loop.use_skip``）跳过一次，回到乐队确认页，返回是否跳过了。

        还有跳过次数、这局会消耗 LB 时才跳过（消耗按 ``game.lb_cost`` / ``game.lb_auto`` 选，``lb_short`` 为 ``auto``
        时消耗 :data:`LB_AUTO_COST` 个；持有 0 个时点「关闭」不跳过，跳过也要用掉次数）。开了 ``game.lb_refill`` 时
        先在消耗设置里补充。弹出恢复LIVE BOOST 时点取消，不跳过。挑战演出的「跳过」不点。
        """
        if self.challenge or self.trial:
            return False
        screen, items = self.look()
        left = skip_left(items) if screen is Screen.BAND_CONFIRM else None
        btn = skip_button(items, SKIP_BTN_ROI) if left else None
        if btn is None or (lb_bar_held(items) == 0 and not self._can_refill()):  # 顶栏读到持有 0 就不打开确认弹窗了
            return False
        if self.cfg.game.lb_auto and lb_short != "auto":
            want = None
        else:
            want = LB_AUTO_COST if lb_short == "auto" else self._lb_want()
            if not want:
                return False
        if self._can_refill():
            self._refill_if_short(want if want is not None else self._lb_top or LB_MAX_COST)
        self.tap(center(btn), "跳过")
        tapped_at = time.monotonic()
        deadline = tapped_at + timeout_s
        pick = _LbPick()
        chosen: tuple[int, bool] | None = None
        confirmed_at = closed_at = None
        wait_lb = False
        tapped: dict[Screen, float] = {}
        while time.monotonic() < deadline:
            self._sleep(0.5)
            screen, items = self.look()
            t = time.monotonic()
            if screen is Screen.BAND_CONFIRM:
                if closed_at is not None:
                    if wait_lb:
                        raise LbExhausted("LB 不够挂机一局")
                    return False
                if confirmed_at is not None:
                    if t - confirmed_at < 3:
                        continue  # 弹窗正在关闭
                    self._skipped(chosen, left)
                    return True
                if t - tapped_at > 3:  # 点击没生效
                    self.tap(self._button_at(skip_button(items, SKIP_BTN_ROI), BTN_SKIP_LIVE), "跳过")
                    tapped_at = t
            elif screen is Screen.SKIP_CONFIRM:
                if t - (confirmed_at or closed_at or -math.inf) < 3:
                    continue  # 弹窗正在关闭
                held = lb_held(items)
                if held == 0 or (want is None and held is None and pick.taps >= 3):
                    logger.info("LB 用完了，不跳过")
                    self.tap(self._button(items, "关闭", BTN_SKIP_CLOSE, BOTTOM_LEFT_ROI), "关闭")
                    closed_at = t
                    continue
                if not self._lb_find_top(items, want, pick):
                    continue
                if want is None and held is not None and self._idle_lb_short(held):
                    self.tap(self._button(items, "关闭", BTN_SKIP_CLOSE, BOTTOM_LEFT_ROI), "关闭")
                    wait_lb = True
                    closed_at = t
                    continue
                picked = self._lb_pick_step(items, want, held, SKIP_ALL_CHECK, pick)
                if picked is None:
                    continue
                chosen = picked
                logger.debug("跳过：消耗 %d%s（持有 %s）", picked[0], "（全部消耗）" if picked[1] else "", held)
                self.tap(self._button_at(skip_button(items, SKIP_BTN_ROI), BTN_SKIP_LIVE_CONFIRM), "确认跳过")
                confirmed_at = t
            elif screen is Screen.SKIP_RESULT:
                if t - tapped.get(screen, -math.inf) < 2:
                    continue
                it = next_button(items) or find(items, "OK", NEXT_ROI, exact=True)
                self.tap(self._button_at(it, BTN_SKIP_RESULT_OK), it.text if it else "OK")
                tapped[screen] = t
            elif screen is Screen.LB_RECOVER:
                self._cancel_lb_recover(items)
                closed_at = t
            elif screen is Screen.UNKNOWN:
                self._recover(items, close_only=True)  # 淡入淡出和结果页动画期间不试点
            elif not self._common_step(screen, items):  # 跳过后的升级等弹窗
                raise self._fail("跳过时出现意外画面")
        raise self._fail("跳过没有完成")

    def _button_at(self, it: OcrItem | None, default: tuple[int, int]) -> tuple[int, int]:
        return center(it) if it is not None else default

    def _skipped(self, chosen: tuple[int, bool] | None, left: int) -> None:
        cost, use_all = chosen or (None, False)
        logger.info(
            "跳过了一次（消耗 %s，还剩 %d 次）", "全部" if use_all else "?" if cost is None else f"{cost} 个", left - 1
        )
        self._lb_cost = None  # 跳过时选的消耗可能改了游戏里的设置，下一局演奏前重新核对
        if use_all:
            self._lb_all_spent()

    def _prepare_lb(self, lb_short: str) -> tuple[int | None, bool]:
        """点 LIVE START 前按配置设好 LB 消耗（说明见 :meth:`start_live`），返回 (这局要消耗的个数, 是否按持有数自动选)。"""
        if lb_short not in ("zero", "stop", "auto"):
            raise ValueError(f"未知的 LB 不足处理方式：{lb_short}")
        auto_pick = self.cfg.game.lb_auto and lb_short != "auto"
        if self.challenge:
            self._check_cp()
            want = None
        elif lb_short == "auto":
            want = self._lb_auto()
        elif auto_pick:
            want = self._lb_auto_pick(lb_short)
        else:
            want = self._lb_want()
            held = self._refill_if_short(want) if want and self._can_refill() else None
            if lb_short == "stop" and want:
                if held is None and self._lb_bar_empty():
                    # 顶栏偶尔漏读，打开消耗设置弹窗再核对一次（顺便确认消耗设置）
                    held = self.set_lb_cost(want)
                if held == 0:
                    raise LbExhausted("LB 已用完")
            if want is not None and self._lb_cost != self.effective_lb_cost(want):
                self.set_lb_cost(want)
            if want is not None:
                want = self.effective_lb_cost(want)
        return want, auto_pick

    def _on_lb_recover(
        self, items: list[OcrItem], want: int | None, auto_pick: bool, lb_short: str, recovers: int
    ) -> int:
        """点 LIVE START 后弹出了恢复LIVE BOOST（LB 用完时要求先恢复）：取消，能用道具补充就补，否则本局改为消耗 0
        （一段时间后或玩家升级后再按配置设置；``lb_short`` 为 ``stop`` 时抛 :class:`LbExhausted`）。
        回到设 LB 的页面后返回弹出的次数（``recovers`` + 1），由调用方再点 LIVE START。"""
        if self._lb_cost == 0:
            raise self._fail("LB 消耗为 0 仍弹出恢复 LIVE BOOST")
        self._cancel_lb_recover(items)
        self._wait_for(self._lb_screen)
        recovers += 1
        refilled = want and self._can_refill() and self.set_lb_cost(None if auto_pick else want, refill=True)
        if not refilled or recovers > 1 or (auto_pick and self._idle_lb_short(refilled)):
            if lb_short == "stop":
                raise LbExhausted("LB 已用完")
            self._lb_empty_at = time.monotonic()
            self.set_lb_cost(0)
        return recovers

    def _check_live_menu(self, screen: Screen, items: list[OcrItem]) -> None:
        """只处理明确的演出前画面。加载、实际演奏和未知画面仍由原流程处理。"""
        if screen is Screen.SKIP_CONFIRM:
            self._close_unexpected_skip(items)
            raise UnexpectedSkip("演出未开始，已请求关闭意外的确认跳过")
        if screen in (
            Screen.HOME, Screen.LIVE_TOP, Screen.LIVE_OPTIONS, Screen.LB_SETTING,
            Screen.LB_RECOVER, Screen.LB_RECOVER_CONFIRM, Screen.CP_SETTING, *SONG_SCREENS,
        ):
            raise LiveNotStarted(f"当前在{screen}，不再等待本局结算")

    def _start_from_options(self, items: list[OcrItem]) -> None:
        self._check_speed(items)
        # 只取弹窗内的按钮，避免转场中读到背景的「演出」。
        self.tap(self._button(items, "演出", BTN_OPTIONS_START, (670, 582, 225, 51)), "演出")
        deadline = time.monotonic() + LIVE_TRANSITION_RETRY_S
        checked_transition = False
        while True:
            self._sleep(0.25)
            screen, items = self.look()
            if screen in (Screen.LIVE_OPTIONS, self.band_screen) and time.monotonic() < deadline:
                # 弹窗消失后可能短暂露出背后的乐队确认页。只观察，不重复点演出或返回。
                continue
            if (
                screen is Screen.UNKNOWN and not checked_transition and not loading(items)
                and not (isinstance(self._frame, np.ndarray) and self._in_play(self._frame))
            ):
                # 淡入第一帧可能还读不到「确认跳过」。只复核一次，不等完整开场。
                checked_transition = True
                continue
            self._check_live_menu(screen, items)
            if screen in RELOGIN_SCREENS:
                raise LiveNotStarted(f"开始演出时回到{screen}")
            return

    def start_live(self, lb_short: str = "zero") -> None:
        """（按配置设好 LB 消耗后）点击 LIVE START，处理演出前选项设置弹窗后立即返回（弹窗关闭后才开始加载）。

        开了 ``game.lb_refill`` 时先看持有数，少于每局消耗就用道具补充（:meth:`_refill`）。
        LB 不足时游戏照样开始演出，只消耗持有的全部（持有 0 就不消耗），有时则弹出恢复 LIVE BOOST：点取消
        （能用道具补充的话再从消耗设置进去补）。``lb_short`` 为 ``zero`` 时本局改为消耗 0；为 ``stop`` 时
        点 LIVE START 前先核对持有数，用完了（或弹出了恢复窗口）就留在乐队确认页并抛出 :class:`LbExhausted`；
        为 ``auto`` 时不看 ``game.lb_cost``，每局前按持有数选消耗（:meth:`_lb_auto`），弹出恢复窗口同 ``zero``。
        开了 ``game.lb_auto`` 时（``auto`` 除外）每局前按持有数自动选消耗（:meth:`_lb_auto_pick`）。
        """
        if self.trial:
            lb_short = "zero" if self.cfg.game.lb_cost == 0 and not self.cfg.game.lb_auto else "stop"
        want, auto_pick = self._prepare_lb(lb_short)
        self.tap(BTN_LIVE_START, "LIVE START")
        started = time.monotonic()
        can_retap = True
        unknown_since = None
        recovers = 0  # 弹出过几次恢复LIVE BOOST
        while time.monotonic() - started < 10:
            self._sleep(0.3)
            screen, items = self.look()
            if screen is Screen.LIVE_OPTIONS:
                self._start_from_options(items)
                self._lb_started()
                return
            if screen is Screen.DATE_CHANGE:
                self._common_step(screen, items)
                raise GameDateChanged("开始演出时游戏日期变更")
            if screen is Screen.LB_RECOVER and not self.challenge:
                recovers = self._on_lb_recover(items, want, auto_pick, lb_short, recovers)
                self.tap(BTN_LIVE_START, "LIVE START")
                started = time.monotonic()
                can_retap = True
                unknown_since = None
            elif screen is self.band_screen:
                unknown_since = None
                # 只在持续停留于确认页时补点一次，见过转场后不能再用旧坐标。
                if can_retap and self.prev_screen is screen and time.monotonic() - started > LIVE_TRANSITION_RETRY_S:
                    self.tap(BTN_LIVE_START, "LIVE START")
                    can_retap = False
            elif screen is Screen.UNKNOWN:
                can_retap = False
                # 弹窗淡入时也可能识别不出；持续一段时间才认为已直接进入加载（勾选过「下次不再显示」）
                unknown_since = unknown_since or time.monotonic()
                if time.monotonic() - unknown_since > 2.0:
                    self._lb_started()
                    return
            else:
                self._check_live_menu(screen, items)
                raise self._fail("点击 LIVE START 后出现意外画面")
        raise self._fail("点击 LIVE START 后没有进入演出")

    def _in_play(self, frame) -> bool:
        return self._pause_template is not None and pause_visible(frame, self._pause_template)

    def _wait_play(self, timeout_s: float = 2.5, polls: int = 60, interval: float = 0.03) -> bool:
        """不做 OCR、只认暂停按钮，快速等演奏画面出现（确认重试后约 0.36s，歌曲已经开始了）。"""
        if self._pause_template is None:
            return False
        deadline = time.monotonic() + timeout_s
        for _ in range(polls):
            frame, _ = self.source.grab()
            if self._in_play(frame):
                self._frame = frame
                return True
            if time.monotonic() > deadline:
                break
            self._sleep(interval)
        return False

    def _wait_intro(self, items: list[OcrItem]) -> None:
        """要重试时看不到暂停按钮：等开场过去、演奏画面出来，最多 INTRO_WAIT_S。
        还在加载时（items 是刚才看到的画面）每等完一次再看一眼，还在加载、或者刚加载完（接着是开场）就再等一次。"""
        logger.info("还在开场（看不到暂停按钮），等演奏画面出来再重试")
        was_loading = loading(items)
        for _ in range(LOADING_WAIT_ROUNDS):
            if self._wait_play(INTRO_WAIT_S, round(INTRO_WAIT_S / INTRO_POLL_S), INTRO_POLL_S):
                return
            screen, items = self.look()
            self._check_live_menu(screen, items)
            now_loading = loading(items)
            if not (now_loading or was_loading):
                return
            if now_loading:
                logger.info("还在加载（网络慢时进歌要很久），接着等演奏画面")
            was_loading = now_loading

    def retry_live(self, timeout_s: float = 10.0) -> None:
        """演奏中暂停 → 重试 → 确认重试，这首歌从头开始（同步失败、演奏明显对不上时，不用干等歌曲放完）；
        点完立即返回，首音符同步要尽早开始看画面。

        先确认还在演奏画面（右上角的暂停按钮）或暂停菜单上（演奏中被暂停了），都不在就什么都不点；
        演出前选项设置还开着（开始时的「演出」没点上，演出根本没开始）就再点一次「演出」。
        还在开场（认不出的画面）时最多等 INTRO_WAIT_S 让演奏画面出来，还在加载时等得更久（见 _wait_intro）。
        重试没生效时点「继续」接着放完这首歌（「终止」拿不到演出奖励），抛出 NavigationError。
        """
        screen, items = self.look()
        if screen is Screen.LIVE_OPTIONS:  # 演出前选项设置还开着（开始时的「演出」没点上）：再点一次
            self._start_from_options(items)
            return
        self._check_live_menu(screen, items)
        if screen is not Screen.PAUSE:
            if screen is Screen.UNKNOWN and not self._in_play(self._frame):
                self._wait_intro(items)
            if not self._in_play(self._frame):
                raise self._fail("没有在演奏画面上（看不到右上角的暂停按钮），不重试")
            self.tap(BTN_PLAY_PAUSE, "暂停")
        started = paused_at = time.monotonic()
        retry_at = confirm_at = unknown_at = None
        screen = Screen.UNKNOWN
        items: list[OcrItem] = []
        while time.monotonic() - started < timeout_s:
            self._sleep(0.3)
            screen, items = self.look()
            t = time.monotonic()
            unknown_at = (unknown_at or t) if screen is Screen.UNKNOWN else None
            if screen is Screen.PAUSE:
                if retry_at is None or t - retry_at > 2:  # 第一次，或者点了没反应
                    self.tap(self._button(items, "重试", BTN_PAUSE_RETRY), "重试")
                    retry_at = t
            elif screen is Screen.RETRY_CONFIRM:
                if confirm_at is None or t - confirm_at > 2:
                    self.tap(self._button(items, "重试", BTN_RETRY_CONFIRM, RETRY_CONFIRM_ROI), "确认重试")
                    confirm_at = t
                    if self._wait_play():
                        return  # 演奏画面回来了，歌曲已经开始
            elif screen is Screen.LIVE_OPTIONS:  # 重试后如果又弹出演出前选项设置，和开始时一样点「演出」
                self._start_from_options(items)
                return
            elif screen is Screen.UNKNOWN:
                if confirm_at is not None:
                    return  # 确认弹窗关掉了，正在重新开始
                if retry_at is not None:
                    if t - unknown_at >= 3:
                        return  # 没有弹出确认就重新开始了
                elif t - paused_at > 2 and self._in_play(self._frame):  # 点暂停没生效
                    self.tap(BTN_PLAY_PAUSE, "暂停")
                    paused_at = t
            else:
                self._check_live_menu(screen, items)
                raise self._fail("重试时出现意外画面")
        if screen is Screen.RETRY_CONFIRM:
            self.tap(self._button(items, "取消", BTN_RETRY_CANCEL, RETRY_CANCEL_ROI), "取消")
            self._sleep(1.0)
            screen, items = self.look()
        if screen is Screen.PAUSE:
            self.tap(self._button(items, "继续", BTN_PAUSE_CONTINUE), "继续")
        raise self._fail("暂停后重试没有生效")

    def set_lb_cost(
        self, cost: int | None, timeout_s: float = 15.0, refill: bool = False, zero_if_empty: bool = False
    ) -> int | None:
        """乐队确认页 → 消耗LB → 选中 ``cost``（None 为按持有数自动选，见 :func:`lb_auto_cost`）、按像素核对 → OK，
        回到乐队确认页（游戏会记住设置）。返回弹窗上读到的 LB 持有数。``refill`` 时持有数少于 ``cost``（自动选时为
        最大能选的消耗）就点弹窗里的「恢复」用道具补充一次（:meth:`_refill`），否则绝不点「恢复」。
        ``zero_if_empty`` 时弹窗上读到持有 0 就改选 0。"""
        self.tap(BTN_LB_COST, "消耗LB")
        opened = time.monotonic()
        deadline = opened + timeout_s
        pick = _LbPick()
        chosen = (cost, False)
        ok_at = recover_at = None
        refilled = False
        held = None
        while time.monotonic() < deadline:
            self._sleep(0.5)
            screen, items = self.look()
            if screen is self._lb_screen:
                if ok_at is not None:
                    self._lb_cost, self._lb_all = chosen
                    return held
                if time.monotonic() - opened > LIVE_TRANSITION_RETRY_S:  # 点击没生效
                    self.tap(BTN_LB_COST, "消耗LB")
                    opened = time.monotonic()
            elif screen is Screen.LB_SETTING:
                if ok_at is not None and time.monotonic() - ok_at < LIVE_TRANSITION_RETRY_S:
                    continue  # 弹窗正在关闭
                if recover_at is not None and not refilled:
                    if time.monotonic() - recover_at < 3:
                        continue  # 恢复LIVE BOOST 正在打开
                    logger.warning("点「恢复」没有打开恢复LIVE BOOST，这次不补充")
                    refilled = True
                held = lb_held(items)
                want = 0 if zero_if_empty and held == 0 else cost
                if not self._lb_find_top(items, want, pick):
                    continue
                need = self._lb_top if want is None else self.effective_lb_cost(want)
                if refill and recover_at is None and held is not None and need and held < need and self._can_refill():
                    logger.info("LB 持有 %d 个，少于每局消耗 %d 个，用道具补充", held, need)
                    self.tap(self._button(items, "恢复", BTN_LB_RECOVER, LB_RECOVER_ROI), "恢复")
                    recover_at = time.monotonic()
                    continue
                picked = self._lb_pick_step(items, want, held, LB_ALL_CHECK, pick)
                if picked is None:
                    continue
                chosen = picked
                logger.debug(
                    "LB 消耗设置为 %d%s（持有 %s）", picked[0], "（全部消耗）" if picked[1] else "", "?" if held is None else held
                )
                self.tap(self._button(items, "OK", BTN_LB_OK), "OK")
                ok_at = time.monotonic()
            elif screen is Screen.LB_RECOVER and recover_at is not None and not refilled:
                self._refill(items, held, need - held)
                refilled = True
                deadline = time.monotonic() + timeout_s
            elif screen is not Screen.UNKNOWN:  # UNKNOWN：弹窗淡入淡出
                raise self._fail("设置 LB 消耗时出现意外画面")
        raise self._fail("未能设置 LB 消耗")

    def _lb_find_top(self, items: list[OcrItem], want: int | None, pick: _LbPick) -> bool:
        """消耗设置 / 确认跳过弹窗：自动选、或者要选的超过 :data:`LB_BASE_COST` 时先看最大能选几个（列表只放得下 4 行，
        没看到 :data:`LB_MAX_COST` 就往下拖一次，露出上面更大的），记在 ``_lb_top``。做了操作（或没读出来）返回 False。"""
        if self._lb_top is not None or (want is not None and want <= LB_BASE_COST):
            return True
        rows = lb_rows(items)
        if rows is None:
            self._lb_pick_retry(pick, "没读到 LB 消耗的选项")
            return False
        if max(rows.y) < LB_MAX_COST and not pick.dragged:
            self._drag(*LB_LIST_DRAG)
            pick.dragged = True
            return False
        self._lb_top = max(rows.y)
        logger.info("LB 消耗最大能选 %d 个", self._lb_top)
        return True

    def _lb_pick_step(
        self, items: list[OcrItem], want: int | None, held: int | None, check: tuple[int, int], pick: _LbPick
    ) -> tuple[int, bool] | None:
        """消耗设置 / 确认跳过弹窗（「全部消耗」复选框在 ``check``）：选中 ``want``（None 为按持有数 ``held`` 自动选）、
        勾上或取消「全部消耗」。还要操作时做一步、返回 None，都选好了返回 (消耗, 是否全部消耗)。"""
        if lb_all_used(items):
            self._lb_all_used()
        elif lb_all_left(items):
            self._lb_all_back()
        top = self._lb_top
        if want is None:
            if held is None:
                self._lb_pick_retry(pick, "没读到 LB 持有数")
                return None
            cost, use_all = lb_auto_cost(held, top, self._lb_all_ok())
        else:
            cost, use_all = want, False
            if top is not None and want > top:
                if not self._lb_capped:
                    logger.warning("LB 消耗最大只能选 %d 个（设置的是 %d 个），按 %d 个消耗", top, want, top)
                    self._lb_capped = True
                cost = top
        if self._lit(check):
            if use_all:
                return cost, True
            if pick.all_taps >= 3:
                raise self._fail("取消不了「全部消耗」")
            self.tap(check, "取消全部消耗")
            pick.all_taps += 1
            return None
        rows = lb_rows(items)
        selected = None if rows is None else self._lb_selected(rows)
        if selected != cost:
            if pick.taps >= 6:
                if cost > LB_BASE_COST and want is None:
                    # 选不中：多半是看到的更大的消耗还没解锁，按小一个的选
                    logger.warning("LB 消耗选不中 %d（当前 %s），最大按 %d 个算", cost, selected, cost - 1)
                    self._lb_top = cost - 1
                    pick.taps = 0
                    return None
                raise self._fail(f"LB 消耗选不中 {cost}（当前 {selected}）")
            pick.taps += 1
            if rows is None:
                return None  # 没读到选项，下一帧再看
            if cost in rows.y:
                self.tap((rows.x, rows.y[cost]), f"消耗 {cost}")
            elif cost > max(rows.y):
                self._drag(*LB_LIST_DRAG)  # 往下拖，露出上面更大的
            else:
                self._drag(LB_LIST_DRAG[1], LB_LIST_DRAG[0])
            return None
        if use_all:
            if pick.all_taps >= 2:
                self._lb_all_jam = True
                if lb_all_left(items):
                    # 写着还剩次数却勾不上：不是次数用完了，不记下来，这次运行不再试
                    logger.warning("「全部消耗」勾不上（弹窗上写着今日还剩次数），这局消耗 %d 个", cost)
                    self._lb_all_out = True
                elif self.store is not None and self.store.lb_all_uses(self.cfg.device.package, game_day()):
                    # 今天用过了：多半是次数用完了（没认出「今日次数已用完」），记下来，今天不再试
                    logger.info("「全部消耗」勾不上（今天的次数用完了？），这局消耗 %d 个", cost)
                    self._lb_all_used()
                else:
                    logger.info("「全部消耗」勾不上（今天的次数在别处用完了？），这局消耗 %d 个", cost)
                    self._lb_all_out = True
                return cost, False
            self.tap(check, "全部消耗")
            pick.all_taps += 1
            return None
        return cost, False

    def _lb_pick_retry(self, pick: _LbPick, why: str) -> None:
        pick.taps += 1
        if pick.taps > 6:
            raise self._fail(why)

    def _can_refill(self) -> bool:
        return bool(self.cfg.game.lb_refill and self.cfg.game.lb_spends) and not self._refill_out

    def effective_lb_cost(self, want: int) -> int:
        return want if self._lb_top is None else min(want, self._lb_top)

    @property
    def refill_remaining(self) -> int:
        """交给续跑进程的额度。确认后结果未知时也不再补充。"""
        if self._refill_out:
            return 0
        return -1 if self._refill_left is None else self._refill_left

    def _refill_if_short(self, want: int) -> int | None:
        """乐队确认页顶栏的 LB 持有数少于 ``want``（或没读到）时打开消耗设置弹窗核对，确实不够就用道具补充
        （``game.lb_auto`` 时顺便按持有数选好消耗）。返回持有数（读不到为 None）。"""
        screen, items = self.look()
        held = lb_bar_held(items) if screen is self._lb_screen else None
        if held is not None and held >= self.effective_lb_cost(want):
            return held
        return self.set_lb_cost(None if self.cfg.game.lb_auto else want, refill=True)

    def _tab_selected(self, point: tuple[int, int]) -> bool:
        """恢复LIVE BOOST 左边的分页 ``point`` 是否选中：选中的是青绿色（BGR 约 176,162,84），没选中的是深蓝（约 140,84,70）。"""
        h, w = self._frame.shape[:2]
        x, y = round(point[0] * w / DESIGN_W), round(point[1] * h / DESIGN_H)
        r = max(1, round(5 * w / DESIGN_W))
        _, g, red = self._frame[y - r : y + r + 1, x - r : x + r + 1].reshape(-1, 3).mean(axis=0)
        return g > 130 and g - red > 50

    def _items_tab(self) -> bool:
        """最近一帧的恢复LIVE BOOST 选中的是「道具」页（星钻、观看广告都没选中）。"""
        return self._tab_selected(LB_TAB_ITEMS) and not any(self._tab_selected(p) for p in LB_TAB_OTHERS)

    def _refill(self, items: list[OcrItem], held: int, need: int, timeout_s: float = 15.0) -> int:
        """恢复LIVE BOOST 弹窗：在「道具」页按 :func:`plan_refill` 选好饮料，核对数量和预览后 OK → 确认 OK →
        已恢复 OK，回到消耗设置弹窗，返回补充的 LB 数。``held`` 是消耗设置弹窗上读到的持有数（预览左边的数字
        常常漏读，就用它）。选中的不是「道具」页、没有能用的饮料（或剩余额度不够）、
        数量或预览对不上时点取消、返回 0，本次运行不再补充。只点饮料行的「+」和这几个弹窗的 OK / 取消，
        「星钻」「观看广告」分页这里绝不点。"""
        drinks = lb_drinks(items)
        problem = None
        if not self._items_tab():
            problem = "恢复LIVE BOOST 选中的不是「道具」页"
        else:
            plan = plan_refill(drinks, need, self._refill_left)
            gain = sum(n * d.lb for n, d in zip(plan, drinks))
            if not gain:
                if not any(d.owned > d.chosen for d in drinks):
                    logger.info("道具里没有 LIVE BOOST饮料了，不再用道具补充 LB")
                else:
                    logger.info("剩余补充额度（%s 个 LB）不够用一瓶饮料，不再用道具补充 LB", self._refill_left)
                return self._refill_cancel()
            for n, d in zip(plan, drinks):
                for _ in range(n):
                    self.tap((LB_PLUS_X, round(d.y)), f"{d.name} +")
                    self._sleep(0.3)
            for _ in range(3):  # 预览的数字很小，偶尔漏读，多看几帧
                self._sleep(0.5)
                screen, items = self.look()
                chosen = {d.lb: d.chosen for d in lb_drinks(items)}  # 按种类（+1 / +10）对，名字每次 OCR 可能略有不同
                before, after = lb_preview(items) or (None, None)
                if screen is not Screen.LB_RECOVER:
                    self._refill_out = True
                    raise self._fail("选饮料时离开了恢复弹窗，停止补充")
                if not self._items_tab():
                    problem = "选饮料时画面变了"
                elif any(chosen.get(d.lb) != d.chosen + n for n, d in zip(plan, drinks) if n):
                    problem = f"选好的饮料数量对不上（{chosen}）"
                elif after is None or after - (held if before is None else before) != gain:
                    problem = f"恢复预览 {before} ▶ {after} 和要补充的 {gain} 个对不上（持有 {held}）"
                else:
                    problem = None
                    break
        if problem:
            logger.error("%s，点取消，不再用道具补充 LB", problem)
            return self._refill_cancel()
        used = "、".join(f"{d.name}×{n}" for n, d in zip(plan, drinks) if n)
        self.tap(self._button(items, "OK", BTN_LB_RECOVER_OK, LB_RECOVER_OK_ROI), "OK")
        ok_at = time.monotonic()
        confirmed = aborted = recovered = False
        tapped: dict[Screen, float] = {}  # 每个弹窗上次点击的时刻（点了 2s 内弹窗还在，多半是正在关闭）
        deadline = ok_at + timeout_s
        while time.monotonic() < deadline:
            self._sleep(0.5)
            screen, items = self.look()
            t = time.monotonic()
            if t - tapped.get(screen, -math.inf) < 2:
                continue
            if screen is Screen.LB_RECOVER_CONFIRM:
                if confirmed:
                    continue  # 已提交，不重复确认
                amount = lb_recover_amount(items)
                if amount == gain and not aborted:
                    # 点击或下一帧都可能超时。先占用额度，核实成功前禁止再补。
                    self._refill_out = True
                    if self._refill_left is not None:
                        self._refill_left -= gain
                    self.tap(self._button(items, "OK", BTN_LB_CONFIRM_OK, LB_CONFIRM_OK_ROI), "确认恢复")
                    confirmed = True
                else:
                    if not aborted:
                        logger.error("确认弹窗上要恢复 %s 个，和选好的 %d 个对不上，点取消，不再用道具补充 LB", amount, gain)
                    self.tap(self._button(items, "取消", BTN_LB_CONFIRM_CANCEL, LB_CONFIRM_CANCEL_ROI), "取消")
                    aborted = True
                tapped[screen] = t
            elif screen is Screen.LB_RECOVERED:
                recovered = True
                self.tap(self._button(items, "OK", BTN_LB_RECOVERED_OK, LB_RECOVERED_OK_ROI), "OK")
                tapped[screen] = t
            elif screen is Screen.LB_RECOVER:
                if aborted:
                    self.tap(self._button(items, "取消", BTN_LB_RECOVER_CANCEL, LB_RECOVER_CANCEL_ROI), "取消")
                    tapped[screen] = t
                elif not confirmed and t - ok_at > 3:  # 点 OK 没生效
                    self.tap(self._button(items, "OK", BTN_LB_RECOVER_OK, LB_RECOVER_OK_ROI), "OK")
                    ok_at = t
            elif screen is Screen.LB_SETTING:
                if not confirmed:
                    self._refill_out = True
                    return 0
                current = lb_held(items)
                if (current is None and not recovered) or (current is not None and current < held + gain):
                    logger.warning("无法核实道具恢复结果，本次不再补充 LB")
                    return 0
                return self._refilled_ok(gain, used)
            elif screen is not Screen.UNKNOWN:
                raise self._fail("用道具恢复 LB 时出现意外画面")
        raise self._fail("用道具恢复 LB 没有完成")

    def _refill_cancel(self) -> int:
        self._refill_out = True
        self.tap(self._button(self._items, "取消", BTN_LB_RECOVER_CANCEL, LB_RECOVER_CANCEL_ROI), "取消")
        return 0

    def _refilled_ok(self, gain: int, used: str) -> int:
        self._refilled += gain
        self._lb_empty_at = None
        self._refill_out = False
        left = "" if self._refill_left is None else f"，还能补 {self._refill_left} 个"
        logger.info("用道具补充了 %d 个 LB（%s），本次共补充 %d 个%s", gain, used, self._refilled, left)
        if self._refill_left is not None and self._refill_left <= 0:
            logger.info("已补充 %d 个 LB，达到设置的上限，不再用道具补充", self._refilled)
            self._refill_out = True
        return gain

    def _lb_bar_empty(self) -> bool:
        """乐队确认页右上角的 LB 持有数是否读到 0（读不到算没用完，由恢复窗口兜底）。"""
        screen, items = self.look()
        if screen is not self._lb_screen:
            return False
        held = lb_bar_held(items)
        logger.debug("顶栏 LB 持有数：%s", held)
        return held == 0

    def lb_status(self, check: bool = False) -> tuple[int | None, int | None]:
        """乐队确认页右上角的 LB 持有数和下一个恢复的倒计时（秒），读不到的项为 None。
        ``check`` 时再打开消耗设置弹窗核对持有数（顶栏的字很小，偶尔读错；顺便按配置设好消耗），
        顶栏漏读持有数时也这样读。"""
        screen, items = self.look()
        if screen is not self._lb_screen:
            raise self._fail(f"不在{self._lb_screen}页，无法读取 LB")
        held, left = lb_bar_held(items), lb_bar_timer(items)
        if check or held is None or (self.cfg.game.lb_auto and self._lb_top is None):
            if self.cfg.game.lb_auto:
                held = self.set_lb_cost(None)
            elif want := self._lb_want():
                held = self.set_lb_cost(want)
        logger.debug("LB 持有数：%s，恢复倒计时：%s", held, left)
        return held, left

    def _lb_selected(self, rows: LbRows) -> int | None:
        """看得到的几行里选中的消耗（选中的那行不在画面上、或者读不准时为 None）。"""
        lit = [c for c, y in rows.y.items() if self._lit((rows.x, y))]
        return lit[0] if len(lit) == 1 else None

    def _cancel_lb_recover(self, items: list[OcrItem]) -> None:
        logger.warning("弹出了恢复 LIVE BOOST（LB 不足），点取消")
        self.tap(self._button(items, "取消", BTN_LB_RECOVER_CANCEL, LB_RECOVER_CANCEL_ROI), "取消")

    def _wait_for(self, target: Screen, timeout_s: float = 5.0) -> list[OcrItem]:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self._sleep(0.5)
            screen, items = self.look()
            if screen is target:
                return items
        raise self._fail(f"{timeout_s:.0f}s 内没有回到{target}")

    def _check_speed(self, items: list[OcrItem]) -> None:
        speed = note_speed(items)
        want = self.cfg.game.note_speed
        if speed is None:
            logger.debug("未读到节奏图示速度")
        elif abs(speed - want) > 1e-6:
            logger.warning(
                "游戏内节奏图示速度为 %.2f，配置为 %.2f：同步参数 play.sync.tau_s 与流速对应，请改回或重新校准",
                speed,
                want,
            )

    def read_result(self, expected_total: int | None = None, timeout_s: float = 300.0) -> ResultCounts:
        """等待结算页并读取判定数；同步失败时歌曲仍在播放，所以超时较长。

        ``expected_total``：谱面的判定音符数，用来核对、纠正判定总数的读数。
        """
        deadline = time.monotonic() + timeout_s
        ended = False
        while time.monotonic() < deadline:
            screen, items = self.look(still_ok=not ended)
            if screen in (Screen.LIVE_END, Screen.RESULT_OTHER, Screen.ACHIEVEMENT, Screen.GRADE_UP):
                ended = True
            if screen is Screen.RESULT:
                return self._read_result_page(items, expected_total)
            if screen in RELOGIN_SCREENS:
                raise self._fail("游戏回到了标题画面，本局没有结算")
            self._check_live_menu(screen, items)
            if ended and screen in RECOVER_SCREENS:
                self._sleep(self.settle_s if self._recover(items, close_only=True) else 1.0)
            elif screen in (Screen.LIVE_END, *RESULT_POPUPS, Screen.PAUSE, Screen.ABORT_CONFIRM, Screen.RETRY_CONFIRM) or (
                ended and screen is Screen.EVENT_PROMO
            ):
                self._common_step(screen, items)
                self._sleep(self.settle_s)
            elif screen in (
                Screen.RESULT_REWARD,
                Screen.RANK_UP,
                Screen.RESULT_EXP_NEXT,
                Screen.RESULT_EXP,
            ):
                raise self._fail("错过了结算页")
            else:
                self._sleep(1.0)
        raise self._fail(f"{timeout_s:.0f}s 内没有出现结算页")

    def _stable_read(self, parse, items: list[OcrItem], tries: int = 15):
        """结算页数字有滚动动画：连续两次读数一致才采用。``parse`` 读取 ``self._frame``。"""
        prev = None
        for _ in range(tries):
            self._check_stop()
            value = parse(items)
            self._check_stop()
            if value is not None and value == prev:
                return value
            prev = value
            self._sleep(0.4)
            items = self._result_items()
        return None

    def _result_items(self) -> list[OcrItem]:
        """重新识别结算页。首次达成连击/评级奖励、最高分评级提升、演出打卡等会在结算页出现约 1s 后弹窗，先关掉
        （最多点 RESULT_POPUP_TAPS 次）。"""
        for _ in range(RESULT_POPUP_TAPS):
            screen, items = self.look(result_check=True)
            if screen not in RESULT_POPUPS:
                return items
            self._common_step(screen, items)
            self._sleep(self.settle_s)
        raise self._fail("关不掉结算页上的弹窗")

    def _read_cells(
        self, items: list[OcrItem], timing: bool, variant=(0, 0, 0, 0), *,
        expected_total: int | None = None, totals: dict[str, list[int]] | None = None,
    ) -> dict[str, list[int]] | None:
        cells = result_cells(items, timing, variant)
        # 只对能核对的表格尝试批量读取。换框重试仍按原来的单行模型逐格读。
        can_verify = totals is not None if timing else expected_total is not None
        if not any(variant) and can_verify and hasattr(self.ocr, "read_regions"):
            self._check_stop()
            columns = 2 if timing else 1
            rois = [roi for row in cells.values() for roi in row]
            batch = self.ocr.read_regions(self._frame, rois, digit_columns=columns)
            self._check_stop()
            if batch and len(batch) == len(rois) and all(it.text.isdecimal() for it in batch):
                nums = [int(it.text) for it in batch]
                rows = {j: nums[i * columns:(i + 1) * columns] for i, j in enumerate(cells)}
                if not timing and sum(nums) == expected_total:
                    return rows
                if timing and totals is not None and all(
                    sum(row) <= totals[j][0] if j in ("perfect", "miss") else sum(row) == totals[j][0]
                    for j, row in rows.items()
                ):
                    return rows
            logger.debug("结算%s批量读数未通过核对，逐格重读", "分列" if timing else "总数")
        rows = {}
        for j, rois in cells.items():
            nums = []
            for roi in rois:
                self._check_stop()
                nums.append(parse_int(self.ocr.read_text(self._frame, roi)))
            if None in nums:
                return None
            rows[j] = nums
        return rows

    def _read_totals(self, items: list[OcrItem], expected_total: int | None) -> dict[str, list[int]] | None:
        """判定总数：依次换几种框法，取第一个五项之和等于谱面音符数的；都对不上时用第一个读出来的。"""
        fallback = None
        for variant in RESULT_TOTAL_VARIANTS:
            rows = self._read_cells(items, False, variant, expected_total=expected_total)
            if rows is None:
                continue
            if expected_total is None or sum(v[0] for v in rows.values()) == expected_total:
                return rows
            fallback = fallback or rows
        return fallback

    def _read_result_page(self, items: list[OcrItem], expected_total: int | None = None) -> ResultCounts:
        started = time.monotonic()
        if isinstance(self.ocr, MaaOcr) and isinstance(self._frame, np.ndarray):
            self.ocr.remember_regions(self._frame, RESULT_REGIONS, items)
        totals = self._stable_read(lambda its: self._read_totals(its, expected_total), items)
        if totals is None:
            raise self._fail("结算页判定数读取失败")
        totals_frame = self._frame
        total = sum(v[0] for v in totals.values())
        if expected_total is not None and total != expected_total:
            logger.warning("判定数之和 %d 与谱面音符数 %d 不符：%s", total, expected_total, totals)
            self.save_debug("result_totals", totals_frame)
        page_combo = parse_totals(self._items, DESIGN_W).combo  # 整页识别的连击，单独识别失败时用
        # 数字动画结束前点 ⇄ 无效，所以先读总数再切换；切换后以表头 FAST 判断是否生效，避免连点又切回去
        fast: dict[str, int] = {}
        slow: dict[str, int] = {}
        for _ in range(4):
            self.tap(BTN_TOGGLE_TIMING, "⇄")
            # 动画短时读到 FAST 就开始核对两帧，慢设备仍给足 1.2 秒再确认，不能提前点第二次。
            deadline = time.monotonic() + 1.2
            self._sleep(0.35)
            items = self._result_items()
            if find(items, "FAST") is None:
                self._sleep(max(0.0, deadline - time.monotonic()))
                items = self._result_items()
                if find(items, "FAST") is None:
                    continue
            got = self._stable_read(lambda its: self._read_cells(its, timing=True, totals=totals), items, tries=5)
            if got is not None:
                fast = {j: v[0] for j, v in got.items()}
                slow = {j: v[1] for j, v in got.items()}
            break
        else:
            logger.warning("未能切换到 FAST/SLOW 显示")
        # 分数、连击只做记录。切换后再读（两种显示都有），这时数字动画肯定结束了
        score = parse_int(self.ocr.read_text(self._frame, RESULT_SCORE_ROI))
        self._check_stop()
        combo = parse_int(self.ocr.read_text(self._frame, RESULT_COMBO_ROI))
        self._check_stop()
        if combo is None:
            combo = page_combo
        counts = ResultCounts({j: v[0] for j, v in totals.items()}, {}, {}, score, combo)
        rc = merge(counts, fast, slow)
        logger.debug("结算分列 FAST %s，SLOW %s（读数 %.0fms）", rc.fast, rc.slow, (time.monotonic() - started) * 1000)
        if len(rc.fast) < len(fast):
            logger.warning("FAST/SLOW 读数与总数矛盾，已丢弃：总数 %s，FAST %s，SLOW %s", counts.counts, fast, slow)
            self.save_debug("result_timing")
            self.save_debug("result_totals", totals_frame)
        return rc

    def leave_result(self, timeout_s: float = 60.0) -> None:
        """结算页 → 下一步 ×2（活动期间更多）→ 再次演出，停在乐曲选择页（同一首歌；激奏舞台回到激奏舞台首页）。"""
        if self.humanizer.enabled:
            self._sleep(self.humanizer.menu_delay(result=True))
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            screen, items = self.look()
            if screen in SONG_SCREENS or screen is self.band_screen:
                return
            if screen in RELOGIN_SCREENS:
                deadline = time.monotonic() + timeout_s
            if self._common_step(screen, items):
                self._sleep(self.settle_s)
            else:
                self._sleep(0.5)
        raise self._fail("未能离开结算页")
