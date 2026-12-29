"""MuMu 截图失败时的重试与重连（#119：以前截图失败一次就当作意外错误把任务停掉）。"""

import logging
import time

import numpy as np
import pytest

from ournotes_auto.device import mumu
from ournotes_auto.device.mumu_ipc import MuMuIpcError


class FakeClock:
    """代替 mumu 模块里的 time：sleep 只推进假时钟，不真的等。"""

    perf_counter = staticmethod(time.perf_counter)

    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FlakyIpc:
    """前 ``fails`` 次截图失败；``connect`` 后恢复（``connect_ok`` 为假时连不上），分辨率变成 ``size_after``。"""

    def __init__(self, fails, game_display=-1, connect_ok=True, size_after=(4, 3)):
        self.fails = fails
        self.game_display = game_display
        self.connect_ok = connect_ok
        self.size_after = size_after
        self.display_id = 0
        self.width, self.height = 4, 3
        self.captures = self.connects = 0

    def capture_raw(self):
        self.captures += 1
        if self.fails > 0:
            self.fails -= 1
            raise MuMuIpcError("nemu_capture_display", 4)
        return np.zeros((self.height, self.width, 4), np.uint8)

    def game_display_id(self):
        return self.game_display

    def connect(self):
        self.connects += 1
        if not self.connect_ok:
            raise MuMuIpcError("nemu_connect('C:/MuMu', 1)，模拟器实例是否已启动？", 0)
        self.fails = 0
        self.width, self.height = self.size_after


@pytest.fixture
def clock(monkeypatch):
    c = FakeClock()
    monkeypatch.setattr(mumu, "time", c)
    return c


def test_capture_retries_until_it_works(clock):
    """截图失败几次后恢复：接着返回画面，不重连；游戏的 display 变了就换过去。"""
    ipc = FlakyIpc(fails=3, game_display=5)
    frame, _ = mumu.MuMuFrameSource(ipc).grab()
    assert frame.shape == (3, 4, 3)
    assert (ipc.captures, ipc.connects, ipc.display_id) == (4, 0, 5)
    assert clock.t == 3 * mumu.RECOVER_STEP_S


def test_capture_reconnects_after_retrying(clock):
    """重试 RECOVER_S 秒还是失败：重连一次，恢复了就接着用。"""
    ipc = FlakyIpc(fails=10**6)
    frame, _ = mumu.MuMuFrameSource(ipc).grab()
    assert frame.shape == (3, 4, 3)
    assert ipc.connects == 1
    assert clock.t >= mumu.RECOVER_S


def test_capture_gives_up_when_reconnect_fails(clock):
    """重连也连不上（模拟器闪退、卡死）：抛 MuMuIpcError，由命令行说明原因、请玩家重启 MuMu。"""
    ipc = FlakyIpc(fails=10**6, connect_ok=False)
    with pytest.raises(MuMuIpcError, match="nemu_connect"):
        mumu.MuMuFrameSource(ipc).grab()
    assert ipc.connects == 1


def test_capture_gives_up_when_resolution_changed(clock):
    """重连后分辨率变了：坐标都是按原来的分辨率算的，不接着用。"""
    ipc = FlakyIpc(fails=10**6, size_after=(8, 6))
    with pytest.raises(MuMuIpcError, match="分辨率从 4x3 变成了 8x6"):
        mumu.MuMuFrameSource(ipc).grab()


@pytest.mark.parametrize("shape", [(3, 4), (13, 27), (720, 1280), (1080, 1920)])
def test_frame_conversion_does_not_alias_ipc_or_previous_frame(shape):
    raw = np.random.default_rng(5).integers(0, 256, (*shape, 4), dtype=np.uint8)
    ipc = FlakyIpc(0)
    ipc.capture_raw = lambda: raw
    source = mumu.MuMuFrameSource(ipc)
    expected = raw[::-1, :, 2::-1].copy()
    frame, t = source.grab()
    assert frame.flags.c_contiguous and np.array_equal(frame, expected)
    raw.fill(0)
    second, t2 = source.grab()
    assert not second.any() and t2 >= t
    assert np.array_equal(frame, expected)


def test_signature_reuse_and_sync_report(caplog):
    raw = np.zeros((17, 25, 4), dtype=np.uint8)
    ipc = FlakyIpc(0)
    seq = iter([(0, 0, 1), (0, 0, 3), (1, 1, 0), (16, 24, 2), (0, 0, 1)])

    def capture():
        raw[next(seq)] += 1
        return raw

    ipc.capture_raw = capture
    source = mumu.MuMuFrameSource(ipc, idle_s=10)
    with caplog.at_level(logging.DEBUG, logger=mumu.__name__), source.measure_sync():
        source.grab()
        frame, _ = source.grab()
        assert frame[0, 24, 0] == 1  # 忽略 alpha 变化和未采样像素
        buffers = {id(source._sample), id(source._prev)}
        source.grab()
        assert {id(source._sample), id(source._prev)} == buffers
    assert source._stats is None and caplog.text.count("同步耗时") == 1
    assert "取帧 3 次，IPC 5 次" in caplog.text


def test_idle_frame_and_failed_sync_do_not_retain_stats(caplog):
    source = mumu.MuMuFrameSource(FlakyIpc(0), idle_s=0)
    with caplog.at_level(logging.DEBUG, logger=mumu.__name__), pytest.raises(InterruptedError), source.measure_sync():
        source.grab()
        source.grab()
        raise InterruptedError
    assert source._stats is None and "取帧 2 次，IPC 2 次" in caplog.text
