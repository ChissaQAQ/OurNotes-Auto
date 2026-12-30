"""界面选项 / 控制器信息 → 演奏子进程的命令行参数。在演奏进程里运行（``python -m ournotes_auto agent-run``），Agent 不导入。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..config import JP_PACKAGE, parse_daily_time
from ..device.mumu_ipc import find_dll
from ..nav.screens import ARENA_BANDS, LB_MAX_COST
from ..notify import CHANNELS as NOTIFY_CHANNELS
from ..sources import ARENA_BAND_MODES, CHALLENGE_COSTS, CHALLENGE_SONG_MODES, DIFFICULTIES

PARAM_NODE = "OurNotesParam"  # 界面选项都覆盖到这个节点的 attach 上
TASKS = {
    "start": "启动游戏",
    "switch_server": "切换服务器",
    "switch_account": "切换账号",
    "daily": "领取日常",
    "ads": "看广告",
    "repeat": "重复刷歌",
    "clear_lb": "清体力",
    "idle": "挂机",
    "ap": "AP补完",
    "challenge": "挑战演出",
    "trial": "试炼演出",
    "trial_idle": "挂机（试炼演出）",
    "gekiso": "激奏演出",
    "arena": "激奏舞台",
    "arena_idle": "挂机（激奏舞台）",
    "quit": "退出游戏",
    "records": "打开统计窗口",
    "prefetch": "预下载谱面",
    "notify_test": "推送测试",
}
LOCAL_TASKS = {"records", "notify_test", "prefetch"}  # 不需要连接模拟器
RUN_TASKS = ("repeat", "clear_lb", "idle", "ap", "challenge", "trial", "trial_idle", "arena", "arena_idle", "gekiso")
IDLE_TASKS = ("idle", "arena_idle", "trial_idle")  # 挂机：LB 用完等恢复、定时领取
TRIAL_TASKS = ("trial", "trial_idle")
# 领取日常的各项（与 ``daily --jobs`` 一致），界面上的开关是 attach 里的 ``daily_<项目>``
DAILY_JOBS = ("studio", "story", "event", "event_missions", "missions", "pass", "limited", "beginner", "tgw", "recruit", "gifts")
NEW_DAILY_JOBS = frozenset(("event", "event_missions", "recruit"))  # 旧资源的 attach 没有时不做
AD_JOBS = ("recruit", "lb", "studio")  # 看广告的各项（与 ``ads --jobs`` 一致），界面上的开关是 attach 里的 ``ads_<项目>``
# 录音室练习的 SKIP 用在哪个乐队（attach 的 ``ads_studio_band``，与 ``ads --studio-band`` 一致）：练习Lv 最高的，或者指定乐队
AD_STUDIO_BANDS = ("highest", *ARENA_BANDS)
LOOP_SONG_MODES = ("current", "random", "ap_first", "list")  # 重复刷歌 / 清体力 / 挂机可选的选曲方式
# 重复刷歌 / 清体力 / 挂机的难度：优先高难度（high_first）在「优先没 AP 的歌」时从高到低依次补，其他选曲方式按 EXPERT
LOOP_DIFFICULTIES = (*DIFFICULTIES, "high_first")
AP_ORDERS = ("hard_first", "easy_first")
NOTIFY_EVENTS = {"all": "done,error,maintenance", "problems": "error,maintenance"}  # 界面选项「推送哪些消息」→ notify.events
TOUCH_MODES = ("minitouch", "mumu")

# MuMu 12 第 n 个实例的 adb 端口
MUMU_BASE_PORT = 16384
MUMU_PORT_STEP = 32


class ParamError(ValueError):
    """界面传来的参数有问题，消息直接显示给用户。"""


def _mumu_config(info: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """控制器 config 里的 ``extras.mumu``（界面识别到 MuMu 时会填写）；config 可能是 JSON 字符串。"""
    config = info.get("config")
    if isinstance(config, str):
        try:
            config = json.loads(config)
        except ValueError:
            return None
    if not isinstance(config, Mapping):
        return None
    mumu = (config.get("extras") or {}).get("mumu")
    return mumu if isinstance(mumu, Mapping) else None


def _mumu_root(adb_path: str) -> str | None:
    """adb 在 MuMu 安装目录里（如 ``D:\\MuMuPlayer\\nx_main\\adb.exe``）时推出安装根目录。"""
    if not adb_path:
        return None
    for parent in Path(adb_path).parents:
        try:
            find_dll(str(parent))
        except FileNotFoundError:
            continue
        return str(parent)
    return None


def _mumu_index(serial: str) -> int | None:
    """按 MuMu 12 的端口规则从 ``127.0.0.1:16416`` 这样的地址推出实例序号。"""
    host, sep, port = serial.rpartition(":")
    if not sep or not port.isdigit() or host not in ("127.0.0.1", "localhost"):
        return None
    offset = int(port) - MUMU_BASE_PORT
    if offset < 0 or offset % MUMU_PORT_STEP:
        return None
    return offset // MUMU_PORT_STEP


def device_from_controller(info: Mapping[str, Any]) -> dict[str, str]:
    """界面连接的控制器（``Controller.info``）→ ``device.*`` 配置。"""
    if str(info.get("type", "")).lower() != "adb":
        raise ParamError("只支持模拟器（ADB 控制器）")
    adb_path = str(info.get("adb_path") or "")
    serial = str(info.get("adb_serial") or "")
    if not serial:
        raise ParamError("没有连接模拟器，请先在界面里选择并连接 MuMu 模拟器")

    # 不看 extras.mumu.enable：那是 MaaFramework 自己是否走 MuMu 接口，本工具总是需要它
    mumu = _mumu_config(info) or {}
    root = str(mumu["path"]) if mumu.get("path") else _mumu_root(adb_path)
    index = mumu.get("index")
    index = _mumu_index(serial) if index is None or index == "" else int(index)
    if root is None or index is None:
        raise ParamError(f"没有识别到 MuMu 模拟器（{serial}）：目前只支持 MuMu 12，截图与触控需要 MuMu 的接口")
    try:
        find_dll(root)
    except FileNotFoundError:
        raise ParamError(f"MuMu 安装目录 {root} 里找不到截图接口 external_renderer_ipc.dll") from None
    return {
        "device.backend": "mumu",
        "device.mumu_path": root,
        "device.instance": str(index),
        "device.adb_path": adb_path,
        "device.adb_serial": serial,
    }


def _get(attach: Mapping[str, Any], key: str) -> Any:
    if key not in attach:
        raise ParamError(f"缺少参数 {key}（{PARAM_NODE}.attach）")
    return attach[key]


def _choice(attach: Mapping[str, Any], key: str, choices: tuple[str, ...]) -> str:
    value = str(_get(attach, key)).strip().lower()
    if value not in choices:
        raise ParamError(f"参数 {key} 应为 {'/'.join(choices)}：{value}")
    return value


def _int(attach: Mapping[str, Any], key: str, lo: int, hi: int | None = None) -> int:
    raw = _get(attach, key)
    try:
        if isinstance(raw, bool):
            raise ValueError
        value = int(str(raw).strip())
    except ValueError:
        raise ParamError(f"参数 {key} 应为整数：{raw!r}") from None
    if value < lo or (hi is not None and value > hi):
        raise ParamError(f"参数 {key} 应在 {lo}~{hi if hi is not None else '∞'}：{value}")
    return value


def _bool(attach: Mapping[str, Any], key: str) -> bool:
    raw = _get(attach, key)
    if isinstance(raw, bool):
        return raw
    low = str(raw).strip().lower()
    if low in ("true", "yes", "1"):
        return True
    if low in ("false", "no", "0"):
        return False
    raise ParamError(f"参数 {key} 应为 true/false：{raw!r}")


def flag(attach: Mapping[str, Any], key: str, default: bool = False) -> bool:
    """可选开关（``debug_log`` ``check_update`` 等）：资源是旧版、attach 里没有这一项时用默认值。"""
    return _bool(attach, key) if key in attach else default


def _lb_cost(attach: Mapping[str, Any], key: str = "lb_cost", lo: int = 0) -> dict[str, str]:
    """``lb_cost`` / ``clear_lb_cost``：``auto``（每局按持有数自动选）、``keep``（不改游戏里的设置，只有 ``lb_cost``）
    或 ``lo``~5。"""
    raw = str(_get(attach, key)).strip().lower()
    if raw == "auto":
        return {"game.lb_cost": "null", "game.lb_auto": "true"}
    if raw == "keep" and key == "lb_cost":
        return {"game.lb_cost": "null", "game.lb_auto": "false"}
    return {"game.lb_cost": str(_int(attach, key, lo, LB_MAX_COST)), "game.lb_auto": "false"}


def _lb_spends(sets: Mapping[str, str]) -> bool:
    """按这些配置项会消耗 LB（自动选，或每局消耗 1~5）。"""
    return sets["game.lb_auto"] == "true" or sets["game.lb_cost"] not in ("null", "0")


def _lb_refill(attach: Mapping[str, Any]) -> dict[str, str]:
    """``lb_refill``（开关）、``lb_refill_count``（最多补充多少 LB，0 为直到道具用完）；资源是旧版没有这两项时不补充。
    每局不消耗 LB（消耗 0、不改游戏里的设置）时照传，``run`` 命令不补充（见 :func:`~ournotes_auto.commands.drop_refill_without_cost`）。"""
    if not flag(attach, "lb_refill"):
        return {"game.lb_refill": "false"}
    return {"game.lb_refill": "true", "game.lb_refill_limit": str(_int(attach, "lb_refill_count", 0))}


def _studio_claim(attach: Mapping[str, Any]) -> str:
    """挂机的 ``studio_claim``（开关）、``studio_claim_hours``（间隔 1~12 小时）；资源是旧版没有这两项时不领。"""
    if not flag(attach, "studio_claim"):
        return "0"
    return str(_int(attach, "studio_claim_hours", 1, 12))


def _daily_claim(attach: Mapping[str, Any]) -> str:
    """挂机的 ``daily_claim``（开关）、``daily_claim_time``（每天领取日常的时间 时:分）；资源是旧版没有这两项时不领。"""
    if not flag(attach, "daily_claim"):
        return ""
    raw = str(_get(attach, "daily_claim_time"))
    try:
        hour, minute = parse_daily_time(raw)
    except ValueError:
        raise ParamError(f"参数 daily_claim_time 应为 时:分（如 22:30）：{raw!r}") from None
    return f"{hour:02d}:{minute:02d}"


def _ap_settings(attach: Mapping[str, Any]) -> dict[str, str]:
    chosen = [d for d in DIFFICULTIES if _bool(attach, f"ap_{d}")]  # DIFFICULTIES 从低到高
    if not chosen:
        raise ParamError("AP补完至少要选一个难度")
    if _choice(attach, "ap_order", AP_ORDERS) == "hard_first":
        chosen.reverse()
    lb_cost = _lb_cost(attach)
    return {
        "loop.song_mode": "ap",
        "loop.ap_difficulties": ",".join(chosen),
        "loop.ap_max_attempts": str(_int(attach, "ap_max_attempts", 1, 99)),
        **lb_cost,
        **_lb_refill(attach),
        "loop.until_lb_empty": "false",
        "loop.wait_lb": "false",
        "loop.use_skip": "false",
    }


def _difficulty(attach: Mapping[str, Any]) -> tuple[str, bool]:
    """``difficulty`` → （游戏里选的难度, 是否「优先高难度」）；优先高难度时选 EXPERT。"""
    difficulty = _choice(attach, "difficulty", LOOP_DIFFICULTIES)
    high_first = difficulty == "high_first"
    return (DIFFICULTIES[-1] if high_first else difficulty), high_first


def _challenge_cost(attach: Mapping[str, Any]) -> dict[str, str]:
    """``challenge_cost``：``auto``（每局按持有数自动选）、``keep``（不改游戏里的设置）或 200/400/800/1600。"""
    raw = str(_get(attach, "challenge_cost")).strip().lower()
    if raw == "auto":
        return {"game.challenge_cost": "null", "game.challenge_auto": "true"}
    if raw == "keep":
        return {"game.challenge_cost": "null", "game.challenge_auto": "false"}
    cost = _int(attach, "challenge_cost", 0)
    if cost not in CHALLENGE_COSTS:
        raise ParamError(f"参数 challenge_cost 应为 auto/keep/{'/'.join(map(str, CHALLENGE_COSTS))}：{cost}")
    return {"game.challenge_cost": str(cost), "game.challenge_auto": "false"}


def _event_live_settings(task: str, attach: Mapping[str, Any]) -> dict[str, str]:
    """活动的曲目和难度选项相同，挑战使用 CP，试炼使用 LB。"""
    difficulty, high_first = _difficulty(attach)
    sets = {
        "loop.song_mode": (mode := _choice(attach, "challenge_song_mode", CHALLENGE_SONG_MODES)),
        "game.difficulty": difficulty,
        "game.lb_refill": "false",
        "loop.until_lb_empty": "false",
        "loop.wait_lb": "false",
        "loop.use_skip": "false",
    }
    if mode == "ap_first":
        sets["loop.ap_first_difficulties"] = ",".join(reversed(DIFFICULTIES)) if high_first else difficulty
    if task in TRIAL_TASKS:
        idle = task in IDLE_TASKS
        sets.update(_lb_cost(attach, "clear_lb_cost", 0 if idle else 1))
        sets.update(_lb_refill(attach))
        sets["loop.until_lb_empty"] = "true" if _lb_spends(sets) else "false"
        sets["loop.wait_lb"] = "true" if idle else "false"
    else:
        sets.update(_challenge_cost(attach))
    return sets


def _arena_settings(task: str, attach: Mapping[str, Any]) -> dict[str, str]:
    """激奏舞台：``arena_difficulty``（四个难度，#134；资源是旧版、没有这一项时打 EXPERT），LB 选项同重复刷歌
    （激奏舞台）/ 挂机（挂机（激奏舞台））。不跳过、GREAT 比例至少 1%、时机偏移至少 ±16ms 由 ``run`` 命令统一设
    （见 :func:`~ournotes_auto.commands.arena_defaults`）。"""
    sets = {
        "loop.arena": "true",
        "loop.arena_band": (band := _choice(attach, "arena_band", ARENA_BAND_MODES)),
        "game.difficulty": _choice(attach, "arena_difficulty", DIFFICULTIES) if "arena_difficulty" in attach else "expert",
    }
    if band == "selected":
        bands = [b for b in ARENA_BANDS if flag(attach, f"arena_pick_{b}")]
        if not bands:
            raise ParamError("指定乐队轮换请至少选择一个乐队")
        sets["loop.arena_bands"] = ",".join(bands)
    if band in ("rotate", "selected"):
        sets["loop.arena_games_per_band"] = str(_int(attach, "arena_games_per_band", 1))
    if task == "arena":
        sets.update(_lb_cost(attach))
        sets["loop.until_lb_empty"] = "false"
    else:
        sets.update(_lb_cost(attach, "clear_lb_cost", 0))
        sets["loop.until_lb_empty"] = "true" if _lb_spends(sets) else "false"  # 消耗 0 时不等 LB，一直打
    sets.update(_lb_refill(attach))
    sets["loop.wait_lb"] = "true" if task == "arena_idle" else "false"
    return sets


def _humanize(attach: Mapping[str, Any]) -> dict[str, str]:
    """拟人化：GREAT 比例（``human_great``，有 ``human_great_max`` 时每局在两者之间随机）、时机偏移、位置随机
    及可选的 ``human_behavior``（自然操作）。资源是旧版、没有后两项时不随机、不开。"""
    great_max = _int(attach, "human_great_max", 0, 20) if "human_great_max" in attach else 0
    return {
        "play.touch.great_ratio": str(_int(attach, "human_great", 0, 20) / 100),
        "play.touch.great_ratio_max": str(great_max / 100),
        "play.touch.jitter_ms": str(_int(attach, "human_timing", 0, 20)),
        "play.touch.position_jitter": "1" if _bool(attach, "human_position") else "0",
        "play.humanize.enabled": "true" if flag(attach, "human_behavior") else "false",
    }


def _daily_hours(attach: Mapping[str, Any]) -> str:
    """``daily_hours``：每个游戏日最多演奏几小时，0 为不限；资源是旧版、没有这一项时不限。"""
    return str(_int(attach, "daily_hours", 0, 24)) if "daily_hours" in attach else "0"


CHECKIN_REWARDS = ("default", "gems", "crystal", "sp_ticket", "prism")  # 与 nav.screens.CHECKIN_REWARD_MODES 一致


def _checkin_reward(attach: Mapping[str, Any]) -> str:
    """``checkin_reward``：每周第 5 天的「演出打卡奖励」拿哪个；资源是旧版、没有这一项时不改（拿游戏里选中的）。"""
    return _choice(attach, "checkin_reward", CHECKIN_REWARDS) if "checkin_reward" in attach else "default"


def run_settings(task: str, attach: Mapping[str, Any]) -> dict[str, str]:
    """任务名 + 界面选项 → ``--set`` 配置项。

    共用 attach 键：``max_plays`` ``touch`` ``restart_low_fps``（关掉时不因游戏变卡重启，旧资源没有这项时开）、
    ``daily_hours``（每日演奏上限）、``checkin_reward``（演出打卡奖励拿哪个）和拟人化的 ``human_great`` ``human_great_max`` ``human_timing`` ``human_position`` ``human_behavior``。
    重复刷歌 / 清体力 / 挂机另有 ``song_mode`` ``difficulty``（四个难度或 ``high_first``；``song_mode`` 为 list 时还有
    ``song_list``）；重复刷歌另有 ``lb_cost``（``keep``、``auto`` 或 0~5），
    清体力 / 挂机另有 ``clear_lb_cost``（``auto`` 或清体力 1~5、挂机 0~5：0 时不等 LB，有就消耗、用完消耗 0 一直打）
    和 ``use_skip``（先用「跳过」消耗 LB）；AP补完另有 ``ap_expert`` 等
    四个难度开关、``ap_order``、``ap_max_attempts`` 和 ``lb_cost``。四个任务都有 ``lb_refill`` ``lb_refill_count``
    （LB 不足时用道具补充）。挂机另有 ``studio_claim`` ``studio_claim_hours``（定时领取录音室练习）和
    ``daily_claim`` ``daily_claim_time``（每天定时领取日常），其他任务不领；还有 ``rerun_daily``（见 :func:`_rerun`）。
    挑战演出只有 ``challenge_song_mode``（current / rotate / ap_first）、``difficulty`` 和 ``challenge_cost``
    （``keep`` 或 200/400/800/1600），不用 LB 相关的选项。
    试炼演出使用同样的选曲和难度设置，LB 选项与清体力相同；挂机（试炼演出）还可固定消耗 0，支持定时领取。
    激奏舞台 / 挂机（激奏舞台）没有选曲，另有 ``arena_difficulty``（四个难度）和 ``arena_band``（current、各乐队或
    rotate、selected），轮换时共用 ``arena_games_per_band``，selected 只轮换勾选的乐队。挂机（激奏舞台）同样定时领取。
    """
    if task not in RUN_TASKS:
        raise ParamError(f"未知任务：{task}")
    idle = task in IDLE_TASKS
    sets = {
        "device.touch": _choice(attach, "touch", TOUCH_MODES),
        "loop.max_plays": str(_int(attach, "max_plays", 0)),
        "loop.challenge": "true" if task == "challenge" else "false",
        "loop.trial": "true" if task in TRIAL_TASKS else "false",
        "loop.arena": "false",
        "loop.gekiso": "true" if task == "gekiso" else "false",
        "loop.studio_claim_hours": _studio_claim(attach) if idle else "0",
        "loop.daily_claim_time": _daily_claim(attach) if idle else "",
        "loop.daily_hours": _daily_hours(attach),
        "game.checkin_reward": _checkin_reward(attach),
        **_humanize(attach),
    }
    if not flag(attach, "restart_low_fps", True):
        sets["loop.min_fps"] = "0"
    if task == "ap":
        return {**sets, **_ap_settings(attach)}
    if task == "challenge" or task in TRIAL_TASKS:
        return {**sets, **_event_live_settings(task, attach)}
    if task == "gekiso":
        return {
            **sets,
            **_lb_cost(attach),
            "game.lb_refill": "false",
            "game.difficulty": _choice(attach, "arena_difficulty", DIFFICULTIES),
            "loop.until_lb_empty": "false",
            "loop.wait_lb": "false",
        }
    if task in ("arena", "arena_idle"):
        return {**sets, **_arena_settings(task, attach)}
    sets["game.difficulty"], high_first = _difficulty(attach)
    sets["loop.song_mode"] = mode = _choice(attach, "song_mode", LOOP_SONG_MODES)
    if mode == "ap_first":
        sets["loop.ap_first_difficulties"] = ",".join(reversed(DIFFICULTIES)) if high_first else sets["game.difficulty"]
    if mode == "list":
        songs = str(_get(attach, "song_list")).strip()
        if not songs:
            raise ParamError("选曲方式为歌单时要填写歌单")
        sets["loop.song_list"] = songs
    if task == "repeat":
        sets.update(_lb_cost(attach))
        sets["loop.until_lb_empty"] = "false"
    else:
        sets.update(_lb_cost(attach, "clear_lb_cost", 0 if task == "idle" else 1))
        sets["loop.until_lb_empty"] = "true" if _lb_spends(sets) else "false"  # 挂机消耗 0 时不等 LB，一直打
    sets.update(_lb_refill(attach))
    sets["loop.wait_lb"] = "true" if task == "idle" else "false"
    sets["loop.use_skip"] = "true" if task != "repeat" and flag(attach, "use_skip") else "false"
    return sets


def _daily_jobs(attach: Mapping[str, Any]) -> str:
    jobs = [job for job in DAILY_JOBS if (flag if job in NEW_DAILY_JOBS else _bool)(attach, f"daily_{job}")]
    if not jobs:
        raise ParamError("领取日常至少要选一项")
    return ",".join(jobs)


def _ad_jobs(attach: Mapping[str, Any]) -> str:
    jobs = [job for job in AD_JOBS if _bool(attach, f"ads_{job}")]
    if not jobs:
        raise ParamError("看广告至少要选一项")
    return ",".join(jobs)


def global_args(attach: Mapping[str, Any]) -> list[str]:
    """子进程的全局参数：日志按 JSON 行输出、从标准输入接收停止；「调试日志」开着时加 ``-v``。"""
    return ["--json-log", "--stdin-stop", *(["-v"] if flag(attach, "debug_log") else [])]


GAME_LANGUAGES = {"auto": "auto", "default": "intl", "ko": "intl", "ja": "jp"}


def _game_language(task: str, attach: Mapping[str, Any]) -> dict[str, str]:
    """仅切服任务读取界面上的 server_target。后续任务由 Agent 传入本轮生效的服。"""
    language = _choice(attach, "game_language", tuple(GAME_LANGUAGES)) if "game_language" in attach else ""
    if task == "switch_server":
        server = _choice(attach, "server_target", ("intl", "jp"))
    elif "active_server" in attach:
        server = _choice(attach, "active_server", ("intl", "jp"))
    elif language:
        server = GAME_LANGUAGES[language]
    else:
        return {}
    settings = {"device.server": server}
    if server == "jp":
        settings["device.package"] = JP_PACKAGE
    elif language == "ko":
        settings["loop.ocr_model"] = "ko_kr"
    return settings


def _notify(attach: Mapping[str, Any]) -> dict[str, str]:
    """``notify_channel``（off 或推送方式）、``notify_target``（推送地址）、``notify_events``（all / problems）；
    资源是旧版、attach 里没有这几项时不改（用 config.yaml 里的）。"""
    if "notify_channel" not in attach:
        return {}
    channel = _choice(attach, "notify_channel", ("off", *NOTIFY_CHANNELS))
    if channel == "off":
        return {"notify.channel": ""}
    return {
        "notify.channel": channel,
        "notify.target": str(_get(attach, "notify_target")).strip(),
        "notify.events": NOTIFY_EVENTS[_choice(attach, "notify_events", tuple(NOTIFY_EVENTS))],
    }


def _set_args(sets: Mapping[str, str]) -> list[str]:
    args: list[str] = []
    for key, value in sets.items():
        args += ["--set", f"{key}={value}"]
    return args


def _rerun(task: str, attach: Mapping[str, Any], since: Any) -> dict[str, str]:
    """挂机的 ``rerun_daily``（每天重跑前面的任务，开关）：开着、Agent 交来了挂机前面的任务开始运行的时刻
    （``rerun_since``，前面没有任务时不交）时，游戏日期变更后退出让 Agent 重跑；资源是旧版没有这一项时不重跑。"""
    if task not in IDLE_TASKS or since is None or not flag(attach, "rerun_daily"):
        return {}
    try:
        if isinstance(since, bool):
            raise ValueError
        return {"loop.rerun_since": str(float(since))}
    except (TypeError, ValueError):
        raise ParamError(f"参数 rerun_since 应为时间戳：{since!r}") from None


def _continues(payload: Mapping[str, Any]) -> dict[str, str]:
    """挂机为重跑前面的任务退出后，Agent 给重跑的任务、重新启动的挂机交 ``continues``：接着前面的运行（见 ``loop.continues``）。"""
    return {"loop.continues": "true"} if payload.get("continues") is True else {}


def worker_args(task: str, attach: Mapping[str, Any], device: Mapping[str, str]) -> list[str]:
    """``python -m ournotes_auto`` 之后的参数（不含日志 / 停止相关的全局参数，见 ``global_args``）。"""
    if task == "records":
        return ["records"]
    if task == "prefetch":
        return ["charts", "prefetch"]
    if task == "notify_test":
        return [*_set_args(_notify(attach)), "notify-test"]
    language = _game_language(task, attach)
    if task in ("start", "switch_server"):
        sets = {**device, "device.touch": _choice(attach, "touch", TOUCH_MODES)}
        tail = ["start"]
    elif task == "quit":
        sets = dict(device)
        tail = ["quit"]
    elif task == "switch_account":
        if "device.package" in language:
            raise ParamError("日服不能切换账号（只有国际服的 B 站账号能切换）")
        account = str(_get(attach, "account")).strip()
        if not account:
            raise ParamError("切换账号要填写账号名")
        sets = {**device, "device.touch": _choice(attach, "touch", TOUCH_MODES)}
        tail = ["switch-account", account]
    elif task == "daily":
        sets = {**device, "device.touch": _choice(attach, "touch", TOUCH_MODES)}
        tail = ["daily", "--jobs", _daily_jobs(attach)]
    elif task == "ads":
        sets = {**device, "device.touch": _choice(attach, "touch", TOUCH_MODES)}
        tail = ["ads", "--jobs", _ad_jobs(attach), "--studio-band", _choice(attach, "ads_studio_band", AD_STUDIO_BANDS)]
    else:
        sets = {**device, **run_settings(task, attach)}
        tail = ["run", *(["--watch-combo"] if _bool(attach, "watch_combo") else [])]
    sets.update(language)
    sets.update(_notify(attach))
    return _set_args(sets) + tail


def agent_argv(payload: Any) -> tuple[str, list[str]]:
    """Agent 交来的任务 ``{"task", "attach", "controller"}``（``controller`` 是界面连接的 ``Controller.info``；挂机另有
    ``rerun_since``，见 :func:`_rerun`；重跑时另有 ``continues``，见 :func:`_continues`）→ (任务名, ``python -m ournotes_auto`` 之后的完整参数)。

    参数在演奏进程里转换而不是在 Agent 里：Agent 只负责转发，这里的代码改了热更新就能生效。
    """
    if not isinstance(payload, Mapping):
        raise ParamError("任务参数格式不对")
    task = str(payload.get("task", ""))
    if task not in TASKS:
        raise ParamError(f"未知任务：{task}")
    attach = payload.get("attach") or {}
    controller = payload.get("controller") or {}
    if not isinstance(attach, Mapping) or not isinstance(controller, Mapping):
        raise ParamError("任务参数格式不对")
    device = {} if task in LOCAL_TASKS else device_from_controller(controller)
    rerun = _set_args({**_rerun(task, attach, payload.get("rerun_since")), **_continues(payload)})
    return task, [*global_args(attach), *rerun, *worker_args(task, attach, device)]
