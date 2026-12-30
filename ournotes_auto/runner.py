"""全自动循环：识别曲目 → 开始演奏 → 同步并执行 → 读取结算 → 修正 offset → 下一首。

界面操作由 :class:`Navigator` 负责（MaaFramework 实现见 ``nav``），本模块只负责编排，便于用假对象测试。
"""

from __future__ import annotations

import logging
import statistics
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from time import perf_counter
from typing import TYPE_CHECKING, NamedTuple, Protocol

from . import notify, sysmem
from .charts.bdon import BdonClient, ChartNotFound
from .charts.catalog import Catalog, Song
from .charts.model import Chart
from .config import Config, parse_daily_time
from .humanize import Humanizer
from .nav.screens import LB_MAX_COST
from .player.guard import LifeDepleted, PlayInterrupted
from .player.session import PlayOutcome, PlaySession, SyncFailed
from .player.sync import NoFirstNote, SyncTimeout
from .records import ArenaResult, PlayResult, RecordStore, game_day, next_game_day
from .result_reader import JUDGEMENTS, ResultCounts, timing_counts

if TYPE_CHECKING:
    from .songgate import SongGate
    from .sources import SongSource
    from .stats import Tracker

logger = logging.getLogger(__name__)

# 挂机等 LB 恢复：按顶栏的恢复倒计时睡到恢复后再看（多等几秒），最多隔这么久看一次
# （倒计时读不到时；等待期间游戏也可能日期变更，要重新登录）
LB_POLL_S = 600.0
LB_POLL_MARGIN_S = 5.0
# 挂机遇到服务器维护：隔这么久回到标题画面重新登录一次，看开服没有
MAINTENANCE_POLL_S = 600.0
# 挂机定时领取：录音室练习没领成时最多隔这么久再领；日常没领全时隔这么久再领，一天最多领这么多次
STUDIO_RETRY_S = 1800.0
DAILY_RETRY_S = 600.0
DAILY_TRIES = 3
# 挂机每天领取的日常（录音室练习由定时收获领，看故事要等剧情播完，不在这里领）
IDLE_DAILY_JOBS = ("missions", "pass", "limited", "beginner", "tgw", "recruit", "gifts")
# 挂机重跑前面的任务（loop.rerun_since）：游戏日期变更后等这么久再退出，日期变更的弹窗、重新登录先过去
RERUN_DELAY_S = 300.0
# 游戏出帧率按最近这么多次同步的中位数看（见 loop.min_fps）
FPS_WINDOW = 5
# 激奏舞台从第一次没匹配到对局算起，这么久都没匹配到（这个时段没人）就结束，接着跑后面的任务
ARENA_NO_MATCH_S = 3600.0


def _hours_text(seconds: float) -> str:
    """休息、演奏时长的说法：45 秒、20 分钟、3.4 小时。"""
    if seconds < 60:
        return f"{seconds:.0f} 秒"
    if seconds < 3600:
        return f"{seconds / 60:.0f} 分钟"
    return f"{seconds / 3600:.1f} 小时"


def next_daily_time(now: float, at: tuple[int, int]) -> float:
    """``now``（Unix 秒）之后下一次到本地时间 ``at``（时, 分）的时刻。"""
    t = datetime.fromtimestamp(now).replace(hour=at[0], minute=at[1], second=0, microsecond=0)
    if t.timestamp() <= now:
        t += timedelta(days=1)
    return t.timestamp()


class NavigationError(RuntimeError):
    pass


class LiveNotStarted(NavigationError):
    """确定仍在演出前的菜单中，不能按歌曲仍在播放等待结算。"""


class UnexpectedSkip(LiveNotStarted):
    """普通演出误入跳过弹窗，关闭后可重新确认本曲。"""


class GameDateChanged(NavigationError):
    """点击 LIVE START 时游戏换日，尚未进入演奏，重新登录后可重试。"""


class ScreenFrozen(NavigationError):
    """停在认不出的画面上、画面一直不动（多半是没见过的页面或弹窗在等人操作），重试也没用。"""


class GameUpdateRequired(ScreenFrozen):
    """游戏弹出「检测到新版本」，只能去应用商店更新安装包（只有「前往商店」，不点）：和画面卡住一样，干等没用，任务立刻停下。"""


class ArenaMissed(ScreenFrozen):
    """激奏舞台连着几局对局开始了、却没认出难度选择页（没适配的语言或版面）：再打也是不演奏、白白消耗 LB 拿最后一名，
    和画面卡住一样，任务立刻停下。"""


class LiveAbnormal(ScreenFrozen):
    """演奏画面不对劲（重试过还是连首音符都看不到），重启游戏后下一局还是这样：再打也是白白消耗 LB，
    和画面卡住一样，任务立刻停下。"""


class ArenaNoMatch(NavigationError):
    """激奏舞台到了时限还没匹配到对局（这个时段可能没人）：不算失败，另外计时（见 :data:`ARENA_NO_MATCH_S`）。"""


class ServerMaintenance(NavigationError):
    """游戏显示服务器维护页：开服之前什么都做不了。"""


class ArenaMaintenance(NavigationError):
    """仅激奏舞台在维护，跳过当前任务，其他任务可以照常运行。"""


class LbExhausted(Exception):
    """LB 已用完（且不允许改为消耗 0 继续打）。"""


class RestartForUpdate(Exception):
    """挂机收到更新请求，在安全的时机退出（见 :meth:`Runner._check_update`）。"""


class RerunTasks(Exception):
    """挂机到了重跑前面任务的时候，在安全的时机退出（见 :meth:`Runner._check_rerun`）。"""


class CpExhausted(LbExhausted):
    """挑战演出的挑战pt（CP）不够一局的消耗了：和 LB 用完一样结束。"""


class SongLabel(NamedTuple):
    """乐队确认页上显示的曲目信息；识别不到的项为 None。"""

    title: str
    difficulty: str | None = None
    level: int | None = None
    jacket: tuple[int, float] | None = None  # 封面匹配到的 (musicId, 相关系数)


class ArenaOutcome(NamedTuple):
    """激奏舞台一局的结果；读不到的项为 None。"""

    placement: int | None  # 名次（1～5）
    ap_gain: int | None  # 段位分增减
    ap_total: int | None  # 加减后的段位分
    counts: ResultCounts | None  # 结算页的判定数（错过了结算页时为 None）
    lb_cost: int | None  # 这局消耗的 LB（-1 为全部消耗；没设置过时为 None）


class Navigator(Protocol):
    def ensure_band_confirm(self, difficulty: str | None = None) -> None:
        """从任意画面进入所选演出模式的乐队确认页（LIVE START 所在页）；
        经过乐曲选择页时选 ``difficulty``。"""
        ...

    def selected_song(self) -> SongLabel:
        """乐队确认页上的曲名、难度与等级。"""
        ...

    def choose_next_song(self, mode: str) -> None:
        """按 ``mode`` 换歌（current 时什么都不做）。"""
        ...

    def selected_locked(self) -> bool:
        """选中的歌还没解锁（不在乐队确认页时进入乐曲选择页看）。"""
        ...

    def start_live(self, lb_short: str = "zero") -> None:
        """点击 LIVE START 后立即返回（首音符同步需要尽早开始看画面）。

        LB 用完（弹出恢复 LIVE BOOST）时：``zero`` 改为消耗 0 继续；``stop`` 抛出 :class:`LbExhausted`。
        挑战演出的 CP 不够一局时抛出 :class:`CpExhausted`。
        """
        ...

    def skip_live(self, lb_short: str = "zero") -> bool:
        """乐队确认页「跳过」一次（``loop.use_skip``），回到乐队确认页；没有次数、LB 用完时不跳过，返回 False。"""
        ...

    def retry_live(self) -> None:
        """演奏中暂停 → 重试，这首歌从头开始，点完立即返回；不在演奏画面或重试没生效时抛 NavigationError。"""
        ...

    def lb_status(self, check: bool = False) -> tuple[int | None, int | None]:
        """乐队确认页上的 LB 持有数和下一个恢复的倒计时（秒），读不到的项为 None；``check`` 时再用消耗设置弹窗核对持有数。"""
        ...

    def read_result(self, expected_total: int | None = None) -> ResultCounts:
        """等待结算页，读取判定总数（``expected_total`` 为谱面音符数，用来核对读数），再切换 FAST/SLOW 读取分列。"""
        ...

    def leave_result(self) -> None:
        """离开结算页并回到乐队确认页（もう一回ライブ 或 ホーム → 重新进入）。"""
        ...

    # 以下供选曲策略（sources）使用

    def clear_status_filter(self) -> None:
        """把乐曲选择页的「游玩状况」筛选改回「不指定」。"""
        ...

    def set_song_category(self, name: str) -> str | None:
        """切换乐曲选择页的分类（原创 / 翻唱 / 全部），返回切换前的分类。"""
        ...

    def set_song_filter(self, difficulty: str | None = None, status: str | None = None, reset: bool = False) -> None:
        """设置筛选的难度和游玩状况（``status`` 见 ``nav.song_select.STATUS_OPTIONS``）。"""
        ...

    def random_song(self):
        """点「随机选曲」，返回抽到的歌（``nav.song_select.SongPick``）。"""
        ...

    def select_song(self, music_id: int):
        """在列表里找到并选中 ``music_id``，返回 ``SongPick``；列表里没有时返回 None。"""
        ...

    def next_challenge_song(self) -> None:
        """挑战演出乐曲选择页：选中下一首（最后一首之后回到第一首）。"""
        ...

    def challenge_song_ap(self, difficulty: str) -> tuple[str, bool]:
        """挑战演出乐曲选择页：选上 ``difficulty``，返回选中的歌的曲名和它在这个难度是否已经 AP。"""
        ...

    def run_daily(self, jobs) -> list[str]:
        """领取日常（``jobs`` 为 ``nav.daily.DAILY_JOBS`` 里的项目），返回出错的项目名，最后停在主界面。"""
        ...

    def pending_task_rewards(self) -> list[str]:
        """收获回到主界面后，哪些任务入口有奖励红点。"""
        ...

    def relogin(self) -> None:
        """停在服务器维护页时回到标题画面重新登录，等到进入游戏；还在维护时抛 :class:`ServerMaintenance`。"""
        ...

    def restart_game(self) -> bool:
        """重启游戏，等到重新进入游戏（主界面）；不能重启时返回 False。"""
        ...

    def go_home(self) -> None:
        """回到主界面。"""
        ...

    # 以下为激奏舞台（``loop.arena``，这时 ensure_band_confirm 进入的是激奏舞台首页）

    def arena_band(self) -> str | None:
        """激奏舞台首页上现在选的乐队（``nav.screens.ARENA_BANDS`` 之一），认不出时为 None。"""
        ...

    def arena_select_band(self, band: str) -> None:
        """在激奏舞台首页换到 ``band``。"""
        ...

    def start_arena(self, lb_short: str = "zero") -> SongLabel:
        """点 LIVE START 开始匹配，转盘定歌后在难度选择页返回封面、曲名和 EXPERT 等级（LB 同 :meth:`start_live`）；
        到了时限还没匹配到时抛 :class:`ArenaNoMatch`。"""
        ...

    def arena_ready(self) -> None:
        """难度选择页：选 EXPERT、准备完毕，演奏画面出现时立即返回。"""
        ...

    def read_arena_result(self, expected_total: int | None = None) -> ArenaOutcome:
        """演奏后一路点到结算页，返回名次、段位分和判定数，停在结算页。"""
        ...


def identify_song(catalog: Catalog, label: SongLabel, difficulty: str) -> tuple[Song, str]:
    """封面优先，曲名兜底；返回 (曲目, 依据说明)，认不出或证据矛盾时抛 NavigationError。

    封面匹配到的曲目与画面上的等级不符时，只有曲名也指向它才采用（等级偶尔读错），否则宁可不打。
    同系列曲名（如 Symbol I～IV）只差编号和符号，OCR 容易混淆，曲名匹配时也用等级排除。
    """
    by_title = catalog.match(label.title, difficulty=difficulty, level=label.level)
    if label.jacket is not None and label.jacket[0] in catalog.songs:
        song = catalog.get(label.jacket[0])
        level = song.level(difficulty)
        if label.level is None or level == label.level or (by_title is not None and by_title[0] is song):
            return song, f"封面相似度 {label.jacket[1]:.2f}"
        raise NavigationError(
            f"封面像 {song.display_title()}（{song.music_id}），但它的 {difficulty} 等级为 {level}，"
            f"画面上为 {label.level}，曲名 {label.title!r} 也对不上"
        )
    if by_title is None:
        raise NavigationError(f"无法识别曲目：曲名 {label.title!r}（{difficulty} Lv.{label.level}），封面也不确定")
    return by_title[0], f"曲名匹配度 {by_title[1]:.0f}"


@dataclass
class RunStats:
    plays: int = 0
    full_combo: int = 0
    all_perfect: int = 0
    failures: int = 0
    skips: int = 0  # 用「跳过」消耗 LB 的次数（不算在 plays 里）
    lb_wait_s: float = 0.0  # 挂机时等 LB 恢复的时间
    maintenance: bool = False  # 因服务器维护停止
    restart: bool = False  # 为换上新版本退出（挂机），Agent 换完后用同样的参数重新启动
    rerun: bool = False  # 游戏日期变更后退出（挂机），Agent 重跑完前面的任务后用同样的参数重新启动
    no_match: int = 0  # 激奏舞台到了时限还没匹配到对局的次数（不算在 failures 里）
    unmatched: bool = False  # 激奏舞台 ARENA_NO_MATCH_S 都没匹配到对局，提前结束（不算失败）
    capped: bool = False  # 到了每日演奏上限（loop.daily_hours），提前结束（不算失败）
    reason: str = ""

    @property
    def failed(self) -> bool:
        if self.maintenance or self.reason in ("连续失败", "连续换歌失败", "画面冻结", "需要更新游戏", "没有可用谱面"):
            return True
        return not self.reason and bool(self.failures and not self.plays and not self.unmatched)

    def summary(self) -> str:
        skips = f"；跳过 {self.skips} 次" if self.skips else ""
        no_match = f"；没匹配到对局 {self.no_match} 次{'，提前结束' if self.unmatched else ''}" if self.no_match else ""
        capped = "；到了每日演奏上限，提前结束" if self.capped else ""
        end = f"，{self.reason}，停止" if self.reason and self.failed else ""
        if self.reason == "激奏舞台维护":
            end = "，激奏舞台维护中，提前结束"
        return f"共演奏 {self.plays} 局：FC {self.full_combo}，AP {self.all_perfect}，失败 {self.failures}{skips}{no_match}{capped}{end}"


class FrameRateWatch:
    """游戏连续运行十几个小时后会越来越卡（实测 17 小时后从 60fps 掉到 30fps 左右，同步失败、整首对不上），
    重启游戏就恢复了。最近 ``window`` 次同步时测到的出帧率中位数低于 ``min_fps`` 时该重启了；
    重启后还是这么低（电脑本身忙不过来、模拟器限了帧率等），重启没用，之后不再管。"""

    def __init__(self, min_fps: float, window: int = FPS_WINDOW):
        self.min_fps = min_fps
        self.enabled = min_fps > 0
        self._recent: deque[float] = deque(maxlen=window)
        self._restarted = False  # 刚重启过，还没看到帧率恢复

    def add(self, fps: float | None) -> None:
        if fps:
            self._recent.append(fps)

    def slow(self) -> float | None:
        """该重启游戏时返回最近的出帧率（中位数），否则 None。"""
        if not self.enabled or len(self._recent) < (self._recent.maxlen or 0):
            return None
        fps = statistics.median(self._recent)
        if fps >= self.min_fps:
            self._restarted = False
            return None
        if self._restarted:
            self.enabled = False
            logger.warning("重启游戏后出帧率还是只有 %.0ffps（电脑太忙或模拟器限了帧率？），不再因为卡顿重启", fps)
            return None
        return fps

    def restarted(self) -> None:
        self._recent.clear()
        self._restarted = True


class _RoundTiming:
    """按实际经过的阶段记一行调试日志。计时包含游戏等待，不在发触控时写日志。"""

    def __init__(self, nav: Navigator):
        self._enabled = logger.isEnabledFor(logging.DEBUG)
        if not self._enabled:
            return
        self._ocr = getattr(getattr(nav, "ocr", None), "counters", None)
        self._before = self._counts()
        self._stage = "选曲准备"
        self._last = perf_counter()
        self._parts: list[str] = []

    def _counts(self):
        if callable(self._ocr):
            try:
                pages, lines, hits, seconds = self._ocr()
                return int(pages), int(lines), int(hits), float(seconds)
            except Exception:  # noqa: BLE001 - 可选的诊断不能盖住停止请求或本局原来的异常
                return None
        return None

    def enter(self, stage: str) -> None:
        if not self._enabled:
            return
        now = perf_counter()
        self._parts.append(f"{self._stage} {(now - self._last) * 1000:.0f}ms")
        self._stage, self._last = stage, now

    def report(self) -> None:
        if not self._enabled:
            return
        self.enter("")
        after = self._counts()
        if self._before is not None and after is not None:
            pages, lines, hits, seconds = (a - b for a, b in zip(after, self._before))
            self._parts.append(f"OCR 检测 {pages} 次/单行 {lines} 次/复用 {hits} 次，识别 {seconds * 1000:.0f}ms")
        logger.debug("本局耗时（含等待）：%s", "，".join(self._parts))


class Runner:
    def __init__(
        self,
        config: Config,
        nav: Navigator,
        session: PlaySession,
        client: BdonClient,
        catalog: Catalog,
        store: RecordStore,
        stop: threading.Event | None = None,
        source: SongSource | None = None,
        update: threading.Event | None = None,
        tracker: Tracker | None = None,
        gate: SongGate | None = None,
    ):
        from .sources import make_source

        self.cfg = config
        self.nav = nav
        self.session = session
        self.humanizer = getattr(session, "humanizer", None) or Humanizer(config.play.humanize)
        self.client = client
        self.catalog = catalog
        self.store = store
        self.stop = stop or threading.Event()
        self.update = update or threading.Event()  # 新版本已下载（Agent 经标准输入通知）
        self.source = source or make_source(config, catalog, store)
        self.tracker = tracker  # 统计页（出错只记警告）
        self.session.gate = gate  # 由执行器在实际发送触控期间保护当前歌曲
        self.stats = RunStats()
        self._maintenance_pushed = False  # 这次维护推送过了（重新登录出错回到这里时不再推送）
        self.clock = time.monotonic  # 定时领取录音室练习用（测试里换成假时钟）
        self.wall_clock = time.time  # 每天定时领取日常用（按电脑的本地时间）
        self._next_claim = 0.0  # 下次领取录音室练习的时刻：开始时先领一次
        lc = config.loop
        game = config.game
        if lc.until_lb_empty and not game.lb_spends:
            raise ValueError("打到 LB 用完需要设置 game.lb_cost 为 1~5 或 game.lb_auto")
        if lc.wait_lb and game.lb_cost is None and not game.lb_auto:
            raise ValueError("挂机需要设置 game.lb_cost 为 0~5 或 game.lb_auto")
        if lc.use_skip and not (lc.challenge or lc.trial) and game.lb_cost is None and not game.lb_auto:
            logger.warning("没有设置每局 LB 消耗（不改游戏里的设置），不使用跳过")
        if str(lc.daily_claim_time).strip():
            parse_daily_time(lc.daily_claim_time)  # 时间格式不对时现在就报错
        self._next_daily: float | None = None  # 下次领取日常的时刻：开始后第一次到点时领
        self._daily_tries = 0
        self._rerun_at: float | None = None  # 退出去重跑前面任务的时刻（Unix 秒），不重跑时为 None
        if lc.rerun_since > 0 and lc.wait_lb and lc.max_plays <= 0:
            self._rerun_at = next_game_day(lc.rerun_since) + RERUN_DELAY_S
            when = time.strftime("%m-%d %H:%M", time.localtime(self._rerun_at))
            logger.info("游戏日期变更后（%s）暂停挂机，重跑前面的任务再接着挂机", when)
        elif lc.rerun_since > 0:
            logger.warning("限了局数（打完就结束），日期变更后不重跑前面的任务")
        self.frame_rate = FrameRateWatch(lc.min_fps)
        self._warned_memory = False  # 这次运行提醒过电脑内存快用完了
        self._no_match_since: float | None = None  # 激奏舞台从这时开始的匹配起一直没匹配到对局
        self._abnormal_restarted = False  # 因为演奏画面不对劲重启过游戏，之后还没有打成过一局
        if lc.daily_hours > 0:
            used = self.store.play_seconds(config.device.package, game_day(self.wall_clock()))
            logger.info("每个游戏日最多演奏 %g 小时，今天已演奏 %s", lc.daily_hours, _hours_text(used))

    def _identify(self):
        label = self.nav.selected_song()
        want = self.source.difficulty
        diff = label.difficulty
        expected = getattr(self.source, "expected_song", None)
        if expected is not None and diff != expected[1]:
            raise NavigationError(f"歌单要求 {expected[1]}，当前难度 {diff}，重新选歌")
        if diff is not None and diff != want:
            logger.warning("当前难度为 %s，配置为 %s；按画面上的难度演奏", diff, want)
        diff = diff or want
        song, basis = identify_song(self.catalog, label, diff)
        if expected is not None and song.music_id != expected[0]:
            raise NavigationError(f"歌单要求 {expected[0]}，当前曲目 {song.music_id}，重新选歌")
        logger.info("曲目：%s（%d，%s，%s）", song.display_title(), song.music_id, diff, basis)
        return song, diff

    def _lb_short(self) -> str:
        """LB 不够时怎么办（见 :meth:`Navigator.start_live`）。"""
        lc, game = self.cfg.loop, self.cfg.game
        if lc.wait_lb and not game.lb_cost and not game.lb_auto:
            return "auto"  # 挂机消耗 0：有 LB 就消耗，用完消耗 0 接着打，不等
        return "stop" if lc.until_lb_empty or lc.wait_lb else "zero"

    def _load_chart(self, song: Song, diff: str) -> Chart:
        """谱面格式或校验出错时走本局失败处理。多人模式还要等对局结束。"""
        try:
            return self.client.chart(song.music_id, diff, song.display_title())
        except ValueError as e:
            raise NavigationError(f"谱面 {song.music_id}_{diff} 无效：{e}") from e

    def play_once(self) -> PlayResult | None:
        timing = _RoundTiming(self.nav)
        try:
            return self._play_once(timing)
        finally:
            timing.report()

    def _play_once(self, timing: _RoundTiming) -> PlayResult | None:
        self.nav.ensure_band_confirm(self.source.difficulty)
        if self.cfg.loop.multiplayer:
            return self._play_arena(timing)
        lb_short = self._lb_short()
        if self.cfg.loop.use_skip and not (self.cfg.loop.challenge or self.cfg.loop.trial):
            # 先用跳过次数消耗 LB，用完了再演奏（跳过的是当前选中的歌）
            while not self.stop.is_set():
                if getattr(self.source, "expected_song", None) is not None:
                    self._identify()
                if not self.nav.skip_live(lb_short):
                    break
                self.stats.skips += 1
        song, diff = self._identify()
        level = song.level(diff)
        self._status("play", f"{song.display_title()} · {diff.upper()}{f' {level}' if level else ''}")
        timing.enter("读谱")
        try:
            chart = self._load_chart(song, diff)
        except ChartNotFound as e:
            self.source.done(song, diff, None, playable=False)
            raise NavigationError(f"谱面站没有 {song.music_id}_{diff}") from e
        except ConnectionError as e:
            # 谱面站一时连不上：算这局失败，下一局再试（连续失败够多才停）
            raise NavigationError(str(e)) from e
        self.session.learned_offset_ms = self.store.learned_offset_ms + self._chart_offset(chart)
        timing.enter("进入演出")
        self.nav.start_live(lb_short)
        timing.enter("同步及演奏")
        outcome = self._play(chart)
        timing.enter("等待和读取结算")
        counts = self.nav.read_result(chart.judged_count or None)
        timing.enter("记录和统计")
        # 先记下这一局再离开结算页：离开时出错（如遇到没见过的结算页）也不丢记录
        result = None if outcome is None else self._record(outcome, counts)
        self.source.done(song, diff, result)
        self._finish(result, timing)
        return result

    def _play_arena(self, timing: _RoundTiming) -> PlayResult | None:
        """激奏舞台一局：开始匹配，在难度选择页认歌、取谱面，准备完毕后演奏，结算后记下乐队、名次、段位分和判定数
        （``arena.jsonl``）。认不出歌、谱面站没有谱面时这局不演奏，照样走完（对局开始后退不出去）；
        演奏中没有暂停，同步失败也不能重试，等歌放完。"""
        from .sources import ArenaBands

        band = None if self.cfg.loop.gekiso else self.nav.arena_band()
        # 等 LB 恢复后会跳过选队，匹配前再核对一次，避免误打其他乐队。
        expected = self.source.required_band if isinstance(self.source, ArenaBands) else None
        if expected and band != expected:
            raise NavigationError(f"指定乐队轮换要求 {expected}，当前乐队 {band or '认不出'}，重新选队")
        if self.cfg.loop.gekiso:
            logger.info("激奏演出：自由对战，使用当前编队")
        else:
            logger.info("激奏舞台：开始匹配（乐队 %s）", band or "认不出")
        self._status("match", band or "")
        timing.enter("匹配")
        started = self.clock()
        try:
            label = self.nav.start_arena(self._lb_short())
        except ArenaNoMatch:
            if self._no_match_since is None:
                self._no_match_since = started
            raise
        self._no_match_since = None
        diff = self.source.difficulty  # 设定的难度（默认 EXPERT，#134）
        song = chart = None
        timing.enter("认歌和读谱")
        try:
            song, basis = identify_song(self.catalog, label, diff)
            logger.info("曲目：%s（%d，%s，%s）", song.display_title(), song.music_id, diff, basis)
            chart = self._load_chart(song, diff)
        except ChartNotFound:
            logger.error("谱面站没有 %d_%s，本局不演奏", song.music_id, diff)
        except (NavigationError, ConnectionError) as e:
            logger.error("%s，本局不演奏", e)
        level = song.level(diff) if song else label.level
        title = song.display_title() if song else label.title
        self._status("play", f"{title} · {diff.upper()}{f' {level}' if level else ''}")
        if chart is not None:
            self.session.learned_offset_ms = self.store.learned_offset_ms + self._chart_offset(chart)
        timing.enter("进入演出")
        self.nav.arena_ready()
        timing.enter("同步及演奏")
        outcome = None if chart is None else self._play(chart)
        timing.enter("等待和读取结算")
        arena = self.nav.read_arena_result((chart.judged_count or None) if chart else None)
        timing.enter("记录和统计")
        rc = arena.counts
        result = None if outcome is None or rc is None else self._record(outcome, rc)
        if self.cfg.loop.arena:
            self.store.append_arena(
                ArenaResult(
                    band=band,
                    placement=arena.placement,
                    ap_gain=arena.ap_gain,
                    ap_total=arena.ap_total,
                    lb_cost=arena.lb_cost,
                    title=label.title,
                    music_id=None if song is None else song.music_id,
                    played=outcome is not None,
                    score=None if rc is None else rc.score,
                    max_combo=None if result is None else result.max_combo,
                    **({} if rc is None else {j: rc.counts.get(j) for j in JUDGEMENTS}),
                    **({} if result is None else {"timestamp": result.timestamp}),  # 统计按时间认出这局的演奏记录
                )
            )
        self.source.done(song, diff, result)
        self._finish(result, timing)
        return result

    def _finish(self, result: PlayResult | None, timing: _RoundTiming) -> None:
        """一局记完之后：计数，离开结算页。"""
        if result is not None:
            self._abnormal_restarted = False
            self.stats.plays += 1
            self.stats.full_combo += bool(result.full_combo)
            self.stats.all_perfect += bool(result.all_perfect)
            self._track()
            self._maintenance_over()  # 维护后重新登录出了别的问题、下一局的导航自己进了游戏
        self._log_memory()
        if not self.stop.is_set():
            timing.enter("离开结算")
            self.nav.leave_result()

    def _log_memory(self) -> None:
        """每局记一行内存，看是本程序越用越多还是电脑的内存被占满了（#94）；电脑内存快用完时提醒一次。"""
        status = sysmem.memory_status()
        if status is None:
            return
        own = sysmem.process_private_bytes()
        logger.debug("本进程 %s MB，电脑%s", "?" if own is None else f"{own / sysmem.MB:.0f}", sysmem.describe(status))
        if sysmem.low(status) and not self._warned_memory:
            self._warned_memory = True
            logger.warning(
                "电脑内存快用完了（%s）：可能变卡或闪退，请关掉占内存多的程序；"
                "任务管理器「详细信息」按「提交大小」排序能看到是谁占的",
                sysmem.describe(status),
            )

    def _track(self) -> None:
        if self.tracker is not None:
            self.tracker.update(self.stats)

    def _status(self, kind: str, detail: str = "", **extra) -> None:
        """统计页上显示正在做什么（见 :meth:`.stats.Tracker.status`）；每天定时领取日常时附上下次领取的时刻。"""
        if self.tracker is None:
            return
        if self._daily_at is not None:
            extra.setdefault("daily", self._daily_due())
        self.tracker.status(kind, detail, **extra)

    def _chart_offset(self, chart: Chart) -> float:
        at = self.cfg.autotune
        if not (at.enabled and at.per_chart):
            return 0.0
        value = self.store.chart_offset_ms(chart.music_id, chart.difficulty, self.cfg.game.note_speed)
        if value:
            logger.debug("%s %s 的谱面 offset %+.1fms", chart.title or chart.music_id, chart.difficulty.upper(), value)
        return value

    def _play(self, chart: Chart) -> PlayOutcome | None:
        """演奏一局，返回 None 表示放弃（歌还在放，之后照常等结算）。

        首音符同步失败、演奏中生命值归零（整体对不上了）、演奏中被暂停时从头重试，最多 ``loop.sync_retries`` 次：
        干等这首歌放完几乎拿不到分，这一局消耗的 LB 就浪费了（「终止」也拿不到演出奖励）。
        激奏舞台没有暂停，不重试；同步不可信只是因为残差偏大时照常演奏（见 ``SyncResult.rough``，#130）。

        重试过还是连首音符都看不到（:class:`NoFirstNote`）：演奏画面不对劲，再试也一样，重启游戏
        （:meth:`_restart_abnormal`）。停止请求生效后不重试、不等待结算。
        """
        retries = 0
        while True:
            if self.stop.is_set():
                raise NavigationError("已停止")
            interrupted = False
            try:
                outcome = self.session.play(chart, self.stop, retry=retries > 0, rough_ok=self.cfg.loop.multiplayer)
                if self.stop.is_set():
                    raise NavigationError("已停止")
                return outcome
            except (SyncFailed, SyncTimeout, LifeDepleted, PlayInterrupted) as e:
                if self.stop.is_set():
                    raise NavigationError("已停止") from e
                interrupted = isinstance(e, PlayInterrupted)
                if isinstance(e, NoFirstNote) and retries > 0 and not self.cfg.loop.multiplayer:
                    why = f"{e}{self._shot('no_first_note')}"  # 留一张这时的画面，事后好看是哪里不对劲
                    if self.stop.is_set():
                        raise NavigationError("已停止") from e
                    self._restart_abnormal(why)  # 重启了就抛出 NavigationError
                    logger.error("本局放弃：%s", why)  # 没法重启游戏：不再试了，等歌曲放完
                    return None
                if retries >= self.cfg.loop.sync_retries or self.cfg.loop.multiplayer:
                    if interrupted:
                        # 暂停菜单、闪退后的桌面等交给下一局开头的导航处理
                        raise NavigationError(str(e)) from e
                    # 自由演出 LIFE 归零也不会中断，等歌曲结束后照常离开结算页
                    logger.error("本局放弃：%s", e)
                    return None
                retries += 1
                logger.warning("%s，从头重试（第 %d 次）", e, retries)
            finally:
                self.frame_rate.add(self.session.last_fps)
            try:
                self.nav.retry_live()
            except (ServerMaintenance, LiveNotStarted):
                raise
            except NavigationError as e:
                if interrupted or self.stop.is_set():
                    raise  # 不在演奏画面也不在暂停菜单（闪退等），交给下一局开头的导航处理
                logger.error("重试失败，本局放弃：%s", e)
                return None

    def _shot(self, name: str) -> str:
        """把现在的画面存到 debug/nav，返回「（截图 路径）」；存不了（测试里的假导航、截图失败）时为空串。"""
        shot = getattr(self.nav, "debug_shot", None)
        path = shot(name) if shot is not None else None
        return f"（截图 {path}）" if path else ""

    def _restart_abnormal(self, why: object) -> None:
        """演奏画面不对劲（暂停重试过，还是连首音符都看不到）：重启游戏，这一局算失败（抛出 NavigationError），
        下一局开头的导航从主界面重新进。重启后还没打成过一局又是这样，就停下（:class:`LiveAbnormal`）：
        多半是游戏的设置不对（MV、背景）或者模拟器出了问题，再打只是白白消耗 LB。
        没法重启游戏时什么都不做（调用的地方放弃这一局、等歌曲放完）。"""
        if self._abnormal_restarted:
            raise LiveAbnormal(f"{why}；重启游戏后还是这样（请看看游戏画面、模拟器是否正常，MV 关了没有）")
        logger.warning("%s：重试过还是这样，演奏画面不对劲，重启游戏", why)
        self._status("restart", "演奏画面不对劲")
        if not self.nav.restart_game():
            return
        self._abnormal_restarted = True
        raise NavigationError(f"{why}，已重启游戏")

    def _record(self, outcome: PlayOutcome, rc: ResultCounts) -> PlayResult:
        if not outcome.stats.aborted:
            self.humanizer.completed(outcome.chart)
        judgements = ("perfect", "great", "good", "bad")
        if self.cfg.play.touch.great_ratio > 0:
            judgements = ("perfect", "good", "bad")  # 故意打的 GREAT 偏离 60ms 以上，不拿来修正 offset
        fast, slow = timing_counts(rc, judgements)
        total = sum(v for v in rc.counts.values() if v is not None)
        missed = sum(rc.counts.get(j) or 0 for j in ("good", "bad", "miss"))
        combo = rc.combo
        complete = len(rc.counts) == 5 and None not in rc.counts.values()
        if complete and total and not missed and combo != total:
            # 全连时最大连击就是总数（结算页的连击数偶尔少读开头细长的 1）
            combo = total
        elif complete and combo is not None and not -(-(total - missed) // (missed + 1)) <= combo <= total:
            # 断了 missed 次，最长的一段至少有平均长度
            logger.warning("最大连击读数 %d 与判定数矛盾，不记录", combo)
            combo = None
        result = PlayResult(
            music_id=outcome.chart.music_id,
            difficulty=outcome.chart.difficulty,
            perfect=rc.counts.get("perfect"),
            great=rc.counts.get("great"),
            good=rc.counts.get("good"),
            bad=rc.counts.get("bad"),
            miss=rc.counts.get("miss"),
            fast=fast,
            slow=slow,
            max_combo=combo,
            score=rc.score,
            offset_ms=outcome.offset_ms,
            sync_error_ms=outcome.sync.rms_ms,
            max_late_ms=outcome.stats.max_late_ms,
            stalls=[[round(a), round(b)] for a, b in outcome.stalls] or None,
        )
        # 执行经常迟到或被中断时，FAST/SLOW 不代表 offset 偏差，只记录不修正（偶发一两次迟到不影响）；
        # 大量 MISS 多半是同步到了错误的音符（整体错开），FAST/SLOW 同样没有意义
        st = outcome.stats
        late = st.late_count(4.0)
        if st.aborted or late > max(3, 0.01 * len(st.lateness_ms)):
            why = f"本局执行不稳定（{late} 批迟到超过 4ms）"
        elif total and missed > 0.1 * total:
            why = f"GOOD/BAD/MISS 共 {missed} 个（总 {total}），可能同步到了错误的音符"
        elif not outcome.sync.ok:
            why = "首音符同步存疑"
        else:
            why = None
        if why is None:
            label = f"{outcome.chart.title or outcome.chart.music_id} {outcome.chart.difficulty.upper()}"
            self.store.autotune(result, self.cfg.autotune, self.cfg.game.note_speed, label)
        else:
            self.store.append(result)
            logger.warning("%s，不修正 offset", why)
        tag = "AP" if result.all_perfect else "FC" if result.full_combo else ""
        if outcome.stalls:
            tag += f"（演奏中模拟器卡顿 {len(outcome.stalls)} 次）"
        logger.info(
            "结果：P%s G%s g%s B%s M%s  COMBO %s  FAST/SLOW %s/%s %s",
            result.perfect,
            result.great,
            result.good,
            result.bad,
            result.miss,
            result.max_combo,
            fast,
            slow,
            tag,
        )
        return result

    def _advance(self, first: bool) -> bool:
        """指定歌单或指定乐队轮换选取失败时交给外层重试，其他模式可继续打当前曲目。"""
        from .sources import ArenaBands, SongList

        self._status("select")
        try:
            more = self.source.advance(self.nav, first)
        except (ScreenFrozen, ServerMaintenance, ArenaMaintenance):
            raise
        except (NavigationError, TimeoutError) as e:
            if self.stop.is_set():
                return False
            self._change_failures += 1
            logger.error("换歌失败：%s", e)
            if self._change_failures >= self.cfg.loop.max_failures:
                logger.error("连续换歌失败 %d 次，停止", self._change_failures)
                self.stats.reason = "连续换歌失败"
                return False
            if isinstance(self.source, SongList) or (isinstance(self.source, ArenaBands) and self.source.required_band):
                raise
            return True
        self._change_failures = 0
        if not more:
            logger.info("没有要打的曲目了")
            if self.stats.failures and not self.stats.plays:
                self.stats.reason = "没有可用谱面"
        return more

    def _claim_studio(self) -> None:
        """到时间就去领录音室练习（收获，``loop.studio_claim_hours``，开始时先领一次），领完停在主界面，
        下一局开头的导航会回到乐队确认页。领不成只记录，过一会儿（最多 STUDIO_RETRY_S）再领；
        画面卡住不动、服务器维护时照常停止。"""
        hours = self.cfg.loop.studio_claim_hours
        if hours <= 0 or self.clock() < self._next_claim:
            return
        logger.info("领取录音室练习（收获）")
        self._status("studio")
        try:
            ok = not self.nav.run_daily(["studio"])  # 领取时出的错 run_daily 自己记了
        except (ScreenFrozen, ServerMaintenance):
            raise
        except (NavigationError, TimeoutError) as e:
            if self.stop.is_set():
                return
            logger.error("领取录音室练习：%s", e)
            ok = False
        wait = hours * 3600 if ok else min(hours * 3600, STUDIO_RETRY_S)
        self._next_claim = self.clock() + wait
        if not ok:
            logger.warning("录音室练习没领成，%.0f 分钟后再领", wait / 60)
            return
        # 上一次日常之后可能又打了多人演出。借收获回主页的机会补领，不改变每天的领取时间。
        if not self.cfg.loop.wait_lb or self._daily_at is None or self.stop.is_set():
            return
        if self.wall_clock() >= self._daily_due():
            return  # 接下来会完整领取一次日常
        try:
            if jobs := self.nav.pending_task_rewards():
                logger.info("收获后发现任务红点，补领任务奖励")
                self.nav.run_daily(jobs)
        except (ScreenFrozen, ServerMaintenance):
            raise
        except (NavigationError, TimeoutError) as e:
            if not self.stop.is_set():
                logger.warning("收获后补领奖励失败，保留原定日常领取时间：%s", e)

    @property
    def _daily_at(self) -> tuple[int, int] | None:
        """每天领取日常的时间（时, 分），不领时为 None。"""
        text = self.cfg.loop.daily_claim_time
        return parse_daily_time(text) if str(text).strip() else None

    def _daily_due(self) -> float:
        """下次领取日常的时刻（Unix 秒）。重跑完前面的任务接着挂机时，从重跑开始算：重跑期间到了领取时间的马上补领
        （不然领取时间在 3:05 之后、重跑完之前时每天都错过）。"""
        if self._next_daily is None:
            lc = self.cfg.loop
            now = self.wall_clock()
            base = max(lc.rerun_since, now - 86400) if lc.continues and 0 < lc.rerun_since <= now else now
            self._next_daily = next_daily_time(base, self._daily_at)
        return self._next_daily

    def _claim_daily(self) -> None:
        """挂机每天到 ``loop.daily_claim_time`` 回主界面领一次日常（任务列表里的「领取日常」只在挂机前跑一次，
        挂机跨天后就领不到了；游戏 3:00 日期变更，默认 22:30 领）。有没领成的隔 DAILY_RETRY_S 再领一遍，
        一天最多 DAILY_TRIES 次；画面卡住不动、服务器维护时照常停止。"""
        at = self._daily_at
        if at is None or self.wall_clock() < self._daily_due():
            return
        self._daily_tries += 1
        logger.info("领取日常（每天 %d:%02d）", *at)
        self._status("daily")
        try:
            ok = not self.nav.run_daily(IDLE_DAILY_JOBS)  # 领取时出的错 run_daily 自己记了
        except (ScreenFrozen, ServerMaintenance):
            raise
        except (NavigationError, TimeoutError) as e:
            if self.stop.is_set():
                return
            logger.error("领取日常：%s", e)
            ok = False
        now = self.wall_clock()
        if not ok and self._daily_tries < DAILY_TRIES:
            self._next_daily = now + DAILY_RETRY_S
            logger.warning("日常没领全，%.0f 分钟后再领一遍", DAILY_RETRY_S / 60)
            return
        if not ok:
            logger.warning("日常领了 %d 遍还没领全，明天再领", self._daily_tries)
        self._daily_tries = 0
        self._next_daily = next_daily_time(now, at)

    def _restart_if_slow(self) -> None:
        """游戏变卡了（见 :class:`FrameRateWatch`）就重启游戏，回到主界面后照常换歌。"""
        fps = self.frame_rate.slow()
        if fps is None:
            return
        logger.warning("最近几局游戏只有 %.0ffps（连续运行太久会越来越卡，容易同步失败、打错），重启游戏", fps)
        self.frame_rate.restarted()  # 重启后没能回到游戏（抛异常）时交给下一局的导航，不接着重启
        self._status("restart", f"游戏只有 {fps:.0f}fps")
        if not self.nav.restart_game():
            self.frame_rate.enabled = False

    def _claim_timed(self) -> None:
        """挂机的定时领取：录音室练习、每天的日常（到时间才领），还有「看广告」任务里没要到的广告（到时间再试）。"""
        self._claim_studio()
        if not self.stop.is_set():
            self._claim_daily()
        if not self.stop.is_set():
            self._retry_ads()

    def _retry_ads(self) -> None:
        """挂机：今天的「看广告」任务里没要到广告的项目（游戏说「广告获取失败」，次数没用掉，见 nav/ads.py），
        到了再试的时间就回主界面再做一遍。只做那次任务留下的项目，没留下就什么都不做；
        画面卡住不动、服务器维护时照常停止。"""
        ads_at = self._ads_next()
        if ads_at is None or self.wall_clock() < ads_at:
            return
        self._status("ads")
        try:
            self.nav.retry_ads(self.wall_clock())  # 出的错 run_ads 自己记了
        except (ScreenFrozen, ServerMaintenance):
            raise
        except (NavigationError, TimeoutError) as e:
            if self.stop.is_set():
                return
            logger.error("看广告：%s", e)

    def _claim_wait(self) -> float:
        """距下次定时领取（或退出去重跑前面的任务、再试没要到的广告）还有多少秒（都没有时为无穷大）。"""
        wait = float("inf")
        if self.cfg.loop.studio_claim_hours > 0:
            wait = max(0.0, self._next_claim - self.clock())
        if self._daily_at is not None:
            wait = min(wait, max(0.0, self._daily_due() - self.wall_clock()))
        if self._rerun_at is not None:
            wait = min(wait, max(0.0, self._rerun_at - self.wall_clock()))
        ads_at = self._ads_next()
        if ads_at is not None:
            wait = min(wait, max(0.0, ads_at - self.wall_clock()))
        return wait

    def _ads_next(self) -> float | None:
        """挂机：今天的「看广告」任务里没要到广告的项目下次再试的时刻（Unix 秒）；没有、不是挂机时为 None。"""
        ads_next = getattr(self.nav, "ads_next", None)
        if ads_next is None or not self.cfg.loop.wait_lb:
            return None
        return ads_next(self.wall_clock())

    def _wait_lb(self) -> None:
        """挂机：等 LB 恢复到每局消耗数。自动档按当前解锁的最大常规消耗等，不等「全部消耗」。
        每次醒来都重新进入乐队确认页：等待期间游戏可能日期变更、回到标题画面重新登录；
        到了定时领取录音室练习、日常的时间也会醒来去领，到了重跑前面任务的时间醒来退出。"""
        cost = LB_MAX_COST if self.cfg.game.lb_auto else self.cfg.game.lb_cost
        effective = getattr(self.nav, "effective_lb_cost", lambda want: want)
        last: int | None = -1
        while True:
            self._check_update()
            self._check_rerun()
            self._claim_timed()
            if self.stop.is_set():
                raise NavigationError("已停止")
            self.nav.ensure_band_confirm(self.source.difficulty)
            held, left = self.nav.lb_status()
            need = effective(cost)
            if held is not None and held >= need:
                # 顶栏的小字偶尔读错：继续前用弹窗核对（读多了会一开始又说用完，反复点 LIVE START）
                held, _ = self.nav.lb_status(check=True)
                need = effective(cost)
            if held is not None and held >= need:
                logger.info("LB 恢复到 %d 个，继续", held)
                return
            wait = LB_POLL_S if left is None else min(LB_POLL_S, left + LB_POLL_MARGIN_S)
            wait = min(wait, self._claim_wait())
            if held != last:  # 每恢复一个报一次
                eta = "" if left is None else f"，下一个约 {left // 60}:{left % 60:02d} 后恢复"
                logger.info("LB 持有 %s 个，每局消耗 %d 个：等待恢复%s", "?" if held is None else held, need, eta)
                last = held
            else:
                logger.debug("LB 持有 %s 个，%.0fs 后再看", held, wait)
            have = "?" if held is None else held
            self._status("lb", f"持有 {have} 个，每局消耗 {need} 个", eta=None if left is None else self.wall_clock() + left)
            waited = self.clock()
            stopped = self.stop.wait(wait)
            self.stats.lb_wait_s += self.clock() - waited
            if stopped:
                raise NavigationError("已停止")
            self._track()  # 等很久时统计页上的运行时长也跟着走

    def _wait_maintenance(self, e: ServerMaintenance) -> None:
        """挂机遇到服务器维护：每隔 MAINTENANCE_POLL_S 回到标题画面重新登录一次，开服、进到游戏后返回。
        重新登录遇到别的问题时也返回，交给下一局开头的导航（还在维护会再回到这里）。"""
        logger.warning("%s，每 %.3g 分钟回到标题画面看一次开服没有", e, MAINTENANCE_POLL_S / 60)
        if not self._maintenance_pushed:
            self._maintenance_pushed = True
            self._push("maintenance", "服务器维护中", f"{e}，挂机每 {MAINTENANCE_POLL_S / 60:.3g} 分钟看一次开服没有，开服后自动继续")
        self._status("maintenance", str(e))
        while not self.stop.wait(MAINTENANCE_POLL_S):
            self._check_update()
            self._track()
            try:
                self.nav.relogin()
            except ServerMaintenance:
                logger.info("还在维护")
                continue
            except ScreenFrozen:
                raise
            except (NavigationError, TimeoutError) as e:
                if not self.stop.is_set():
                    logger.warning("维护后重新登录：%s", e)
                return
            logger.info("已开服，继续挂机")
            self._maintenance_over()
            return

    def _maintenance_over(self) -> None:
        """推送过服务器维护的，开服后推送一次。"""
        if self._maintenance_pushed:
            self._maintenance_pushed = False
            self._push("maintenance", "已开服", "挂机已继续")

    def _push(self, event: str, title: str, text: str) -> None:
        """演奏中途的推送在后台发，不耽误打歌。"""
        notify.push(self.cfg.notify, event, title, text, wait=False)

    def _check_update(self) -> None:
        """挂机（不限局数）收到更新请求时，在两局之间、等 LB、等开服这些安全的时机退出，
        Agent 换上新代码后用同样的参数重新启动。其他任务总会结束，等它结束再更新。"""
        if self.update.is_set() and self.cfg.loop.wait_lb and self.cfg.loop.max_plays <= 0:
            raise RestartForUpdate

    def _check_rerun(self) -> None:
        """挂机（不限局数）到了重跑前面任务的时候（``loop.rerun_since`` 之后游戏日期变更、再过 RERUN_DELAY_S），
        在两局之间、等 LB 这些安全的时机退出，Agent 重跑完前面的任务后用同样的参数重新启动。
        等开服时不退出：维护期间前面的任务也跑不了，开服后接着挂机时再退出。"""
        if self._rerun_at is not None and self.wall_clock() >= self._rerun_at:
            raise RerunTasks

    def _arena_unmatched(self) -> bool:
        """激奏舞台从第一次没匹配到对局起过了 :data:`ARENA_NO_MATCH_S` 还没匹配到：回主界面、结束这个任务
        （不算失败，接着跑后面的任务），返回 True；没到时限返回 False，接着匹配。"""
        since = self._no_match_since
        if since is None or self.clock() - since < ARENA_NO_MATCH_S:
            return False
        logger.warning(
            "%s %.0f 分钟都没有匹配到对局（这个时段可能没人），结束，接着跑后面的任务",
            "激奏演出" if self.cfg.loop.gekiso else "激奏舞台", (self.clock() - since) / 60,
        )
        try:
            self.nav.go_home()
        except ScreenFrozen:
            raise  # 画面卡住照常算失败
        except (NavigationError, TimeoutError) as e:  # 后面的任务自己会导航
            logger.warning("回主界面失败：%s", e)
        self.stats.unmatched = True
        return True

    def run(self) -> RunStats:
        if self.tracker is not None:
            self.tracker.start()
        try:
            self._run()
        finally:  # Ctrl+C 中断时也记下这次运行
            if self.tracker is not None:
                self.tracker.finish(self.stats)
        return self.stats

    def _run(self) -> None:
        try:
            self._loop()
        except RestartForUpdate:
            logger.info("新版本已下载，暂停挂机换上新版本，换好后自动继续")
            self.stats.restart = True
            self.stats.reason = "热更新"
        except RerunTasks:
            logger.info("游戏日期变更了，暂停挂机，重跑前面的任务后接着挂机")
            self.stats.rerun = True
            self.stats.reason = "跨日重跑"
            self._close_source()  # 前面的任务可能用别的选曲方式
        except (ScreenFrozen, ServerMaintenance) as e:
            # 干等画面不会变、维护期间什么都做不了，重试也没用（恢复选曲页的设置同样做不了）
            logger.error("%s，停止", e)
            self.stats.failures += 1
            self.stats.maintenance = isinstance(e, ServerMaintenance)
            self.stats.reason = "服务器维护" if self.stats.maintenance else "画面冻结"
            if isinstance(e, GameUpdateRequired):
                self.stats.reason = "需要更新游戏"
        else:
            if not self.stats.reason:
                if self.stop.is_set():
                    self.stats.reason = "手动停止"
                elif self.stats.capped:
                    self.stats.reason = "达到每日上限"
                elif self.stats.unmatched:
                    self.stats.reason = "匹配超时"
                else:
                    self.stats.reason = "完成"
            self._close_source()
        logger.info("%s", self.stats.summary())

    def _close_source(self) -> None:
        """恢复选曲页改过的设置（被停止时不恢复）。"""
        if self.stop.is_set():
            return
        try:
            self.source.close(self.nav)
        except (NavigationError, TimeoutError) as e:
            logger.warning("恢复选曲页的设置失败：%s", e)

    def _human_rest(self) -> None:
        seconds, what = self.humanizer.rest_seconds()
        if seconds <= 0:
            return
        logger.info("自然操作：已连续完成 %d 局，%s %s", self.humanizer.since_rest, what, _hours_text(seconds))
        self._status("rest", f"{what} {_hours_text(seconds)}")
        started = self.clock()
        while not self.stop.is_set():
            remaining = seconds - (self.clock() - started)
            if remaining <= 0 or self.stop.wait(min(remaining, 30.0)):
                break
            self._check_update()
            self._check_rerun()
            self._track()  # 长休息时统计页上的运行时长也跟着走
        self.humanizer.recover(max(0.0, self.clock() - started))

    def _daily_limit_s(self) -> float:
        """今天最多演奏多少秒（``loop.daily_hours``，开了自然操作时每天打个折扣）；不限时为无穷大。"""
        hours = self.cfg.loop.daily_hours
        return hours * 3600 * self.humanizer.daily_scale() if hours > 0 else float("inf")

    def _count_play(self, seconds: float) -> None:
        """记下这一局（含选歌、匹配、结算）花的时间，算每日演奏上限用。"""
        if seconds > 0:
            try:
                end = self.wall_clock()
                boundary = next_game_day(end) - 86400
                today = min(seconds, end - boundary)
                previous = (game_day(boundary - 1), seconds - today) if today < seconds else None
                self.store.add_play_seconds(self.cfg.device.package, game_day(end), today, previous=previous)
            except OSError as e:
                logger.warning("记不下演奏时长（每日演奏上限用）：%s", e)

    def _daily_capped(self) -> bool:
        """到了每日演奏上限：挂机等到下一个游戏日接着打（返回 False），其他任务结束（返回 True）。"""
        limit = self._daily_limit_s()
        if limit == float("inf"):
            return False
        used = self.store.play_seconds(self.cfg.device.package, game_day(self.wall_clock()))
        if used < limit:
            return False
        logger.info("今天已演奏 %s，到了每日演奏上限（%s）", _hours_text(used), _hours_text(limit))
        if not self.cfg.loop.wait_lb:
            self.stats.capped = True
            return True
        self._wait_next_day()
        return False

    def _wait_next_day(self) -> None:
        """挂机到了每日演奏上限：等到下一个游戏日（换日后再过 RERUN_DELAY_S）接着打；
        期间照常定时领取、到了重跑前面任务的时间退出、收到更新请求退出。"""
        until = next_game_day(self.wall_clock()) + RERUN_DELAY_S
        when = time.strftime("%m-%d %H:%M", time.localtime(until))
        logger.info("挂机等到 %s（下一个游戏日）接着打", when)
        while True:
            self._check_update()
            self._check_rerun()
            self._claim_timed()
            left = until - self.wall_clock()
            if left <= 0:
                return
            self._status("cap", f"{when} 接着打")
            if self.stop.wait(min(left, LB_POLL_S, self._claim_wait())):
                raise NavigationError("已停止")
            self._track()

    def _loop(self) -> None:
        lc = self.cfg.loop
        consecutive = 0
        self._change_failures = 0
        first = True
        wait_lb = False  # 上一局因 LB 用完没开始（挂机）：等恢复后接着打这首，不换歌
        while not self.stop.is_set() and (lc.max_plays <= 0 or self.stats.plays < lc.max_plays):
            self._check_update()
            if not first:  # 进过游戏再退出：维护期间为换新版本重新启动的挂机，重跑时间早过了也先等到开服
                self._check_rerun()
            try:
                if not wait_lb:
                    if self._daily_capped():
                        break
                    self._restart_if_slow()
                    self._claim_timed()  # 在换歌之前领：领完从主界面回来再选歌
                    if self.stop.is_set() or not self._advance(first) or self.stop.is_set():
                        break
                    self._human_rest()  # 已确认还有下一首；歌单 / AP 补完结束时不空等
                    if self.stop.is_set():
                        break
                first = False
                if wait_lb:
                    self._wait_lb()
                    wait_lb = False
                started = self.clock()
                try:
                    result = self.play_once()
                except (GameDateChanged, UnexpectedSkip) as e:
                    # 不推进歌单。重新确认曲目、难度和 LB，只重试一次。
                    if self.stop.is_set():
                        break
                    logger.info("%s，重新确认本曲", e)
                    self._check_rerun()
                    result = self.play_once()
                finally:
                    self._count_play(self.clock() - started)
            except ArenaMaintenance as e:
                logger.info("%s，跳过本次激奏舞台", e)
                self.stats.reason = "激奏舞台维护"
                break
            except ServerMaintenance as e:
                # 挂机等到开服接着挂（这局没开始或中途被打断，不算失败；之后照常换歌）；其他任务直接失败
                if not lc.wait_lb:
                    raise
                if self.stop.is_set():  # 打完这首再停时撞上维护：已经停了，不等开服、不推送
                    break
                self._wait_maintenance(e)
                continue
            except LbExhausted as e:
                if not lc.wait_lb:
                    logger.info("%s，结束", e)
                    self.stats.reason = "资源耗尽"
                    break
                wait_lb = True
                continue
            except ScreenFrozen:
                raise
            except ArenaNoMatch as e:  # 这个时段可能没人：不算失败，另外计时
                if self.stop.is_set():
                    break
                logger.warning("%s", e)
                self.stats.no_match += 1
                if self._arena_unmatched():
                    break
                continue
            except (NavigationError, TimeoutError, InterruptedError) as e:  # InterruptedError：同步时被停止
                if self.stop.is_set():
                    break
                result = None
                logger.error("%s", e)
            if result is None:
                consecutive += 1
                self.stats.failures += 1
                if consecutive >= lc.max_failures:
                    logger.error("连续失败 %d 次，停止", consecutive)
                    self.stats.reason = "连续失败"
                    break
            else:
                consecutive = 0
