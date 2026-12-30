"""offset 自动修正：用实测得到的判定模型检验收敛。"""

import calendar
import json
import os
import random
import time
from contextlib import nullcontext
from dataclasses import asdict
from statistics import mean

import pytest

from ournotes_auto import release
from ournotes_auto.config import AutoTuneConfig
from ournotes_auto.records import (
    CHORE_ADS,
    CHORE_KINDS,
    CHORE_RECRUITS,
    ArenaResult,
    Chore,
    HistoryCache,
    PlayResult,
    RecordStore,
    game_day,
    next_game_day,
    parse_arena,
    parse_chore,
    parse_result,
    suggest_offset_delta,
)

# 实测（MuMu，迷星叫 EASY，91 个有时机的判定）：offset=0 时整体晚约 8ms，
# 按键离散度约 1.5ms，PERFECT 中心 ±2.4ms 内不标 FAST/SLOW
LATE_MS, SPREAD_MS, UNMARKED_MS, TIMED = 8.0, 1.5, 2.4, 91


@pytest.mark.parametrize("combo,expected", [(804, True), (803, False), (805, False), (None, None)])
def test_good_full_combo_requires_all_notes(combo, expected):
    r = PlayResult(1, "expert", 788, 15, 1, 0, 0, max_combo=combo)
    assert r.full_combo is expected
    assert r.all_perfect is False


def test_good_never_grants_ap_or_overrides_breaks():
    r = PlayResult(1, "expert", 803, 0, 1, 0, 0, max_combo=804)
    assert r.full_combo and not r.all_perfect
    assert PlayResult(1, "expert", None, 0, 1, 0, 0, max_combo=804).full_combo is None
    assert not PlayResult(1, "expert", 803, 0, 1, 1, 0, max_combo=804).full_combo
    assert not PlayResult(1, "expert", 803, 0, 1, 0, 1, max_combo=804).full_combo


def test_history_cache_reads_only_appended_rows_and_rechecks_prefix(tmp_path):
    store = RecordStore(tmp_path)
    parsed = []

    def parse(line):
        parsed.append(line)
        return parse_result(line)

    cache = HistoryCache(store.records_path, parse)
    assert cache.read() == []
    store.append(PlayResult(1, "expert", timestamp=2))
    assert cache.read() == store.history()
    assert cache.read() == store.history() and len(parsed) == 1
    stamp = cache.generation
    store.append(PlayResult(2, "expert", timestamp=3))
    assert cache.read() == store.history() and len(parsed) == 2 and cache.generation == stamp
    store.append(PlayResult(3, "expert", timestamp=1))
    assert cache.read() == store.history() and len(parsed) == 3 and cache.generation != stamp
    path = store.records_path
    old = path.stat()
    path.write_bytes(path.read_bytes().replace(b"expert", b"master"))
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert cache.read() == store.history() and len(parsed) == 6
    path.write_bytes(path.read_bytes().splitlines(keepends=True)[0])
    assert cache.read() == store.history()
    path.unlink()
    assert cache.read() == []


def test_history_cache_does_not_keep_partial_or_oversized_files(tmp_path):
    store = RecordStore(tmp_path)
    cache = HistoryCache(store.records_path, parse_result)
    raw = json.dumps(asdict(PlayResult(1, "expert", timestamp=1))).encode()
    store.records_path.write_bytes(b"invalid\n" + raw[:45])
    assert cache.read() == [] and not cache.cacheable
    with store.records_path.open("ab") as f:
        f.write(raw[45:] + b"\r\n")
    assert cache.read() == store.history() and cache.cacheable
    cache.MAX_BYTES = 50
    assert cache.read() == store.history() and not cache.cacheable and not cache._rows


def fake_result(offset, rng):
    fast = slow = 0
    for _ in range(TIMED):
        err = offset + LATE_MS + rng.gauss(0, SPREAD_MS)
        fast += err < -UNMARKED_MS
        slow += err > UNMARKED_MS
    return fast, slow


def test_measured_counts():
    cfg = AutoTuneConfig()
    assert suggest_offset_delta(0, 76, cfg) == -cfg.step_ms
    assert suggest_offset_delta(84, 2, cfg) > 0.9 * cfg.step_ms
    assert suggest_offset_delta(3, 4, cfg) == 0.0  # 太少：已在不标区附近
    assert suggest_offset_delta(None, 4, cfg) == 0.0


def test_autotune_converges_without_oscillation(tmp_path):
    rng = random.Random(1)
    cfg = AutoTuneConfig()
    store = RecordStore(tmp_path)
    offsets = []
    for _ in range(12):
        offset = store.learned_offset_ms
        offsets.append(offset)
        fast, slow = fake_result(offset, rng)
        store.autotune(PlayResult(100001, "easy", fast=fast, slow=slow, offset_ms=offset), cfg)
    assert all(abs(o + LATE_MS) <= cfg.step_ms for o in offsets[-5:]), offsets
    assert len(store.history()) == 12


class MemoryStore(RecordStore):
    """state.json 放在内存里（连续写几百次时 Windows 上替换文件偶尔被占用）。"""

    def __init__(self):
        super().__init__("unused")
        self.state = {}

    def _state_lock(self):
        return nullcontext()

    def _load_state(self):
        return json.loads(json.dumps(self.state))

    def _save_state(self, state):
        self.state = state

    def append(self, result):
        pass


def play_charts(cfg, bias, plays=600, seed=3, play_sd=1.0):
    """轮流随机打 ``bias`` 里的谱面（各自偏 bias[k] ms），返回 (store, 每张谱面后一半的 r)。"""
    rng = random.Random(seed)
    store = MemoryStore()
    rs = {k: [] for k in bias}
    for _ in range(plays):
        k = rng.choice(list(bias))
        offset = store.learned_offset_ms + store.chart_offset_ms(k, "expert", 5.0)
        fast, slow = fake_result(offset + bias[k] + rng.gauss(0, play_sd), rng)
        rs[k].append((slow - fast) / max(fast + slow, 1))
        store.autotune(PlayResult(k, "expert", fast=fast, slow=slow, offset_ms=offset), cfg, 5.0)
    return store, {k: v[len(v) // 2 :] for k, v in rs.items()}


def test_chart_offset_reduces_systematic_bias():
    """一直偏 SLOW / 偏 FAST 的谱面学到自己的 offset，偏差明显变小；对照谱面不受影响，全局不被拉走。"""
    bias = {100001: 0.0, 100002: 0.0, 100003: 0.0, 100004: 0.0, 100005: 4.0, 100006: -4.0}
    _, before = play_charts(AutoTuneConfig(per_chart=False), bias)
    store, after = play_charts(AutoTuneConfig(), bias)
    for k in (100005, 100006):
        assert abs(mean(before[k])) > 0.7 and abs(mean(after[k])) < 0.35, (k, mean(before[k]), mean(after[k]))
        assert store.chart_offset_ms(k, "expert", 5.0) == pytest.approx(-bias[k], abs=2.0)
    for k in (100001, 100002, 100003, 100004):
        assert abs(store.chart_offset_ms(k, "expert", 5.0)) <= 2.0
        assert abs(mean(after[k])) <= abs(mean(before[k])) + 0.2
    assert store.learned_offset_ms == pytest.approx(-LATE_MS, abs=1.5)


def seed_recent(store, cfg, n=10):
    """先打几局中性的谱面，攒够全局近况。"""
    for i in range(n):
        fast, slow = (12, 10) if i % 2 else (10, 12)
        store.autotune(PlayResult(100100 + i, "expert", fast=fast, slow=slow), cfg, 5.0)


def test_chart_offset_needs_consistent_plays_and_is_capped():
    cfg = AutoTuneConfig(chart_max_ms=2.0)
    store = MemoryStore()
    seed_recent(store, cfg)

    def total():
        return store.learned_offset_ms + store.chart_offset_ms(100001, "expert", 5.0)

    for fast, slow in ((0, 50), (50, 0), (0, 50)):
        store.autotune(PlayResult(100001, "expert", fast=fast, slow=slow), cfg, 5.0)
    assert store.chart_offset_ms(100001, "expert", 5.0) == 0.0  # 有正有负：都算在全局上
    totals = [total()]
    for _ in range(8):
        store.autotune(PlayResult(100001, "expert", fast=0, slow=50), cfg, 5.0)
        totals.append(total())
    chart = store.chart_offset_ms(100001, "expert", 5.0)
    assert -2.0 <= chart < -1.0  # 一直偏 SLOW：提前，不超过上限
    assert all(b <= a for a, b in zip(totals, totals[1:], strict=False)) and totals[-1] < totals[0] - 1.5
    # 各谱面 offset 的平均值保持为 0（平均的部分在全局里）
    assert mean(e["offset_ms"] for e in store.chart_offsets().values()) == pytest.approx(0, abs=0.05)
    # 换了流速重新学；清除后都是 0
    assert store.chart_offset_ms(100001, "expert", 10.0) == 0.0
    store.autotune(PlayResult(100001, "expert", fast=0, slow=50), cfg, 10.0)
    assert store.chart_offsets()["100001_expert"]["note_speed"] == 10.0
    assert store.chart_offset_ms(100001, "expert", 5.0) == 0.0
    assert store.clear_chart_offsets() >= 1 and store.chart_offsets() == {}


def test_chart_offset_disabled():
    cfg = AutoTuneConfig(per_chart=False)
    store = MemoryStore()
    seed_recent(store, cfg)
    for _ in range(5):
        store.autotune(PlayResult(100001, "expert", fast=0, slow=50), cfg, 5.0)
    assert store.chart_offsets() == {} and store.learned_offset_ms < -4


def test_lb_all_used_per_account(tmp_path):
    """「全部消耗」今天的次数用完了：按「切换账号」切到的账号分开记。"""
    store = RecordStore(tmp_path)
    assert store.lb_all_used("pkg") is None and store.account("pkg") == ""
    store.set_lb_all_used("pkg", "2026-10-15")  # 没切换过账号
    store.set_account("pkg", "a")
    assert store.lb_all_used("pkg") is None
    store.set_lb_all_used("pkg", "2026-10-16")
    assert store.lb_all_used("pkg") == "2026-10-16" and store.lb_all_used("other") is None
    store.set_account("pkg", "")
    assert store.lb_all_used("pkg") == "2026-10-15"
    store.set_lb_all_used("pkg", None)
    assert store.lb_all_used("pkg") is None
    store.set_account("pkg", "a")
    assert RecordStore(tmp_path).lb_all_used("pkg") == "2026-10-16"
    state = store._load_state()
    state["lb_all_used"]["pkg"] = "2026-10-14"  # 开发版里不分账号的旧格式
    store._save_state(state)
    assert store.lb_all_used("pkg") is None
    store.set_lb_all_used("pkg", "2026-10-17")
    assert store.lb_all_used("pkg") == "2026-10-17"


def test_lb_all_uses_per_account_and_day(tmp_path):
    """「全部消耗」每天用了几次：按账号分开记，换了游戏日从 0 算起。"""
    store = RecordStore(tmp_path)
    assert store.lb_all_uses("pkg", "2026-10-26") == 0
    assert store.add_lb_all_use("pkg", "2026-10-26") == 1
    assert store.add_lb_all_use("pkg", "2026-10-26") == 2
    store.set_account("pkg", "a")
    assert store.lb_all_uses("pkg", "2026-10-26") == 0
    assert store.add_lb_all_use("pkg", "2026-10-26") == 1
    store.set_account("pkg", "")
    assert RecordStore(tmp_path).lb_all_uses("pkg", "2026-10-26") == 2
    assert store.lb_all_uses("pkg", "2026-10-27") == 0 and store.lb_all_uses("other", "2026-10-26") == 0
    assert store.add_lb_all_use("pkg", "2026-10-27") == 1
    assert store.lb_all_uses("pkg", "2026-10-26") == 0


def test_game_day_changes_at_3am_beijing():
    """游戏日期每天北京时间 3:00 变更（1.1.0 起）：23:00~3:00 之间还是前一天。"""
    beijing = lambda d, hm: calendar.timegm(time.strptime(f"{d} {hm}", "%Y-%m-%d %H:%M")) - 8 * 3600
    assert game_day(beijing("2026-10-27", "22:59")) == "2026-10-27"
    assert game_day(beijing("2026-10-27", "23:30")) == "2026-10-27"
    assert game_day(beijing("2026-10-28", "02:59")) == "2026-10-27"
    assert game_day(beijing("2026-10-28", "03:00")) == "2026-10-28"
    assert game_day(beijing("2026-10-28", "10:25")) == "2026-10-28"


def test_next_game_day():
    """之后第一次日期变更的时刻：北京时间 3:00；刚好 3:00 时算明天的。"""
    beijing = lambda d, hm: calendar.timegm(time.strptime(f"{d} {hm}", "%Y-%m-%d %H:%M")) - 8 * 3600
    assert next_game_day(beijing("2026-10-27", "22:59")) == beijing("2026-10-28", "03:00")
    assert next_game_day(beijing("2026-10-28", "02:59") + 59.5) == beijing("2026-10-28", "03:00")
    assert next_game_day(beijing("2026-10-28", "03:00")) == beijing("2026-10-29", "03:00")
    assert next_game_day(beijing("2026-10-28", "10:25")) == beijing("2026-10-29", "03:00")
    for t in (beijing("2026-10-27", "22:59"), beijing("2026-10-28", "03:00"), beijing("2026-12-31", "12:00")):
        n = next_game_day(t)
        assert game_day(n - 1) == game_day(t) != game_day(n)


def test_history_tolerates_new_fields_and_sorts(tmp_path):
    """新版本加的字段不认识也照常读（从新版本导入的记录）；读不了的行跳过；按时间排（导入的旧记录接在末尾）。"""
    lines = [
        {"music_id": 1, "difficulty": "easy", "timestamp": 300.0},
        {"music_id": 2, "difficulty": "hard", "timestamp": 100.0, "new_field": [1, 2]},
        {"music_id": 3, "difficulty": "easy", "timestamp": "坏了"},
        {"difficulty": "easy", "timestamp": 50.0},
        [1, 2],
        {"music_id": 4, "difficulty": "expert", "timestamp": 200, "perfect": 5},
    ]
    text = "\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\nnot json\n"
    (tmp_path / "records.jsonl").write_text(text, encoding="utf-8")
    store = RecordStore(tmp_path)
    assert [r.music_id for r in store.history(limit=None)] == [2, 4, 1]
    assert [r.music_id for r in store.history(limit=2)] == [4, 1]
    assert store.history(limit=0) == [] and store.history(limit=None)[1].perfect == 5


def test_arena_history(tmp_path):
    """激奏舞台每局记在 arena.jsonl（不进 records.jsonl）；读法同演奏记录：新字段不管、读不了的行跳过、按时间排。"""
    store = RecordStore(tmp_path)
    assert store.arena_history() == []
    store.append_arena(ArenaResult(band="mygo", placement=2, ap_gain=12, ap_total=1012, lb_cost=0, title="春日影",
                                   music_id=1, played=True, score=900000, perfect=500, great=5, good=0, bad=0, miss=0, timestamp=200.0))
    store.append_arena(ArenaResult(band="avemujica", placement=5, ap_gain=-8, title="??", timestamp=100.0))
    with (tmp_path / "arena.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"band": "mewtype", "timestamp": 300.0, "new_field": 1}) + "\n")
        f.write(json.dumps({"band": "mygo", "timestamp": "坏了"}) + "\nnot json\n[1]\n")
    assert not store.records_path.exists()
    got = store.arena_history(limit=None)
    assert [r.band for r in got] == ["avemujica", "mygo", "mewtype"]
    assert got[0] == ArenaResult(band="avemujica", placement=5, ap_gain=-8, title="??", timestamp=100.0)
    assert not got[0].played and got[0].music_id is None
    assert (got[1].placement, got[1].ap_gain, got[1].ap_total, got[1].great) == (2, 12, 1012, 5) and got[1].played
    assert [r.band for r in store.arena_history(limit=1)] == ["mewtype"]
    assert parse_arena(json.dumps(asdict(got[1]), ensure_ascii=False)) == got[1]


def test_state_saved_when_file_busy(tmp_path, monkeypatch):
    """state.json 正被别的程序读着、替换不了时等一下再试，不报错；临时文件名带进程号，不留下。"""
    real, calls = os.replace, []

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError("locked")
        real(src, dst)

    monkeypatch.setattr(release.time, "sleep", lambda s: None)
    monkeypatch.setattr(os, "replace", flaky)
    store = RecordStore(tmp_path)
    store.set_account("pkg", "a")
    assert RecordStore(tmp_path).account("pkg") == "a" and len(calls) == 3
    assert not list(tmp_path.glob("*.tmp"))


def test_state_unreadable_never_overwrites(tmp_path, monkeypatch):
    from pathlib import Path

    store = RecordStore(tmp_path)
    store.add_play_seconds("game", "day", 125)
    with monkeypatch.context() as m:
        def fail(*args, **kwargs):
            raise PermissionError

        m.setattr(Path, "read_text", fail)
        with pytest.raises(PermissionError):
            store.set_learned_offset(2)
    assert store.play_seconds("game", "day") == 125
    for bad in ("[", "[]", "null"):
        store.state_path.write_text(bad)
        with pytest.raises(OSError):
            store.set_learned_offset(3)
        assert store.state_path.read_text() == bad


def test_parallel_state_and_instances(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    a, b = (RecordStore(tmp_path, instance=i) for i in (0, 1))
    a.add_lb_all_use("game", "day")
    assert not b.lb_all_uses("game", "day")
    a.set_account("game", "A")
    b.set_account("game", "B")
    assert a.account("game") == "A" and b.account("game") == "B"
    a.set_ap_done("game", "hard", {"time": 1})
    assert not b.ap_done("game", "hard")
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda s: s.add_play_seconds("game", "day", 1), [a, b] * 12))
    assert a.play_seconds("game", "day") == b.play_seconds("game", "day") == 12


def test_play_seconds_per_game_day_and_account(tmp_path):
    """每日演奏上限用的演奏时长：按服和当前账号分开，只算当天，换日后从 0 开始。"""
    from ournotes_auto.records import RecordStore

    store = RecordStore(tmp_path)
    assert store.play_seconds("pkg", "2026-11-10") == 0
    store.add_play_seconds("pkg", "2026-11-10", 100)
    assert store.add_play_seconds("pkg", "2026-11-10", 50.04) == 150.0
    assert store.play_seconds("pkg", "2026-11-10") == 150.0
    assert store.play_seconds("pkg", "2026-11-11") == 0
    assert store.play_seconds("other", "2026-11-10") == 0
    store.set_account("pkg", "alt")  # 切换账号后另算
    assert store.play_seconds("pkg", "2026-11-10") == 0
    store.add_play_seconds("pkg", "2026-11-11", 30)
    store.set_account("pkg", "")
    assert store.play_seconds("pkg", "2026-11-10") == 150.0


def test_habit_key_is_stable_and_per_account(tmp_path):
    from ournotes_auto.records import RecordStore

    store = RecordStore(tmp_path)
    key = store.habit_key("pkg")
    assert key == RecordStore(tmp_path).habit_key("pkg") and key.endswith(":pkg:")
    assert store.habit_key("other") != key
    store.set_account("pkg", "alt")
    assert store.habit_key("pkg") == key + "alt"


def test_chore_history(tmp_path):
    """看广告、招募、领取任务奖励每做成一项在 chores.jsonl 里记一行；读法同演奏记录：新字段不管、读不了的行跳过、按时间排。"""
    store = RecordStore(tmp_path)
    assert store.chore_history() == []
    store.append_chore(Chore("ad_recruit", "20261116_030850_cm.jpg", timestamp=200.0))
    store.append_chore(Chore("missions", timestamp=100.0))
    with (tmp_path / "chores.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"kind": "ad_lb", "timestamp": 300.0, "new_field": 1}) + "\n")
        f.write(json.dumps({"kind": "ad_lb", "timestamp": "坏了"}) + "\n" + json.dumps({"kind": 3, "timestamp": 1.0}) + "\nnot json\n[1]\n")
    assert not store.records_path.exists() and not store.arena_path.exists()
    got = store.chore_history(limit=None)
    assert [(c.kind, c.shot) for c in got] == [("missions", ""), ("ad_recruit", "20261116_030850_cm.jpg"), ("ad_lb", "")]
    assert [c.kind for c in store.chore_history(limit=1)] == ["ad_lb"]
    assert parse_chore(json.dumps(asdict(got[1]), ensure_ascii=False)) == got[1]
    assert set(CHORE_ADS) | set(CHORE_RECRUITS) <= set(CHORE_KINDS) and all(n >= 1 for _, n in CHORE_KINDS.values())


def test_ads_pending(tmp_path):
    """没要到广告的「看广告」项目：按服和账号记，只在记下的那个游戏日有效；格式不对的当作没有。"""
    store = RecordStore(tmp_path)
    assert store.ads_pending("pkg", "2026-11-19") is None
    store.set_ads_pending("pkg", "2026-11-19", None)  # 没有可删的：不写文件
    assert not store.state_path.exists()
    entry = {"jobs": ["recruit", "lb"], "studio_band": "highest", "tries": 1, "next": 1795000000.0}
    store.set_ads_pending("pkg", "2026-11-19", entry)
    assert RecordStore(tmp_path).ads_pending("pkg", "2026-11-19") == entry
    assert store.ads_pending("pkg", "2026-11-20") is None and store.ads_pending("other", "2026-11-19") is None
    store.set_account("pkg", "second")  # 换了账号：各记各的
    assert store.ads_pending("pkg", "2026-11-19") is None
    store.set_ads_pending("pkg", "2026-11-19", {**entry, "jobs": ["studio"]})
    store.set_account("pkg", "")
    assert store.ads_pending("pkg", "2026-11-19") == entry
    store.set_ads_pending("pkg", "2026-11-19", None)
    assert store.ads_pending("pkg", "2026-11-19") is None
    store.set_account("pkg", "second")
    assert store.ads_pending("pkg", "2026-11-19")["jobs"] == ["studio"]
    for bad in ({"jobs": []}, {"jobs": "lb"}, {"jobs": [1]}, {"jobs": ["lb"], "tries": "x"}, {"jobs": ["lb"], "next": None}):
        store.set_ads_pending("pkg", "2026-11-19", bad)
        assert store.ads_pending("pkg", "2026-11-19") is None, bad
    state = json.loads(store.state_path.read_text(encoding="utf-8"))
    state["ads_pending"] = ["oops"]
    store.state_path.write_text(json.dumps(state), encoding="utf-8")
    assert store.ads_pending("pkg", "2026-11-19") is None
    store.set_ads_pending("pkg", "2026-11-19", entry)
    assert store.ads_pending("pkg", "2026-11-19") == entry
