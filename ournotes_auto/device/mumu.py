"""基于 MuMu IPC 的截图源与触控后端。"""

from __future__ import annotations

import json
import logging
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import cv2
import numpy as np

from ..config import DeviceConfig
from .mumu_ipc import RET_FAILED, MuMuIpc, MuMuIpcError, frame_bgr

logger = logging.getLogger(__name__)

# 截图失败（游戏闪退后 display 没了、模拟器卡住等）时每隔 RECOVER_STEP_S 重试，持续 RECOVER_S 秒，再重连一次，
# 都不行才抛出（#119：以前截图失败一次就当作意外错误把任务停掉）
RECOVER_S = 10.0
RECOVER_STEP_S = 1.0


class _CaptureStats:
    """仅在首音同步期间累计耗时。不保留截图，也不逐帧写日志。"""

    def __init__(self):
        self.start = time.perf_counter()
        self.captures = self.frames = 0
        self.ipc_s = self.ipc_max = self.convert_s = self.grab_s = 0.0
        self.last_frame = None
        self.max_gap = 0.0

    def report(self):
        elapsed = time.perf_counter() - self.start
        logger.debug(
            "同步耗时 %.0fms：取帧 %d 次，IPC %d 次（平均 %.2fms，最大 %.2fms），"
            "图像转换平均 %.2fms，最大帧间隔 %.1fms，跟踪等 %.0fms",
            elapsed * 1000, self.frames, self.captures, self.ipc_s * 1000 / max(1, self.captures),
            self.ipc_max * 1000, self.convert_s * 1000 / max(1, self.frames),
            self.max_gap * 1000, (elapsed - self.grab_s) * 1000,
        )


class MuMuFrameSource:
    """``grab`` 只返回新渲染的帧：连续轮询截图，画面有变化才返回，时刻取首次截到该帧的截图完成时刻。

    游戏 60fps、单次截图约 3~7ms，因此每帧会被截到 2~3 次；若都返回，重复帧的时刻会晚于真实出帧，
    让同步拟合产生偏差和噪声。画面完全静止时每隔 ``idle_s`` 仍返回一帧，保证调用方不被卡住。
    演奏时连击数监视和演奏画面检查会在各自的线程里截图，所以整个过程加锁（DLL 的截图缓冲是共用的）。
    """

    def __init__(self, ipc: MuMuIpc, idle_s: float = 0.05):
        self.ipc = ipc
        self.idle_s = idle_s
        self._prev: np.ndarray | None = None
        self._sample: np.ndarray | None = None
        self._stats: _CaptureStats | None = None
        self._last = 0.0
        self._lock = threading.Lock()

    @property
    def size(self) -> tuple[int, int]:
        return self.ipc.width, self.ipc.height

    @contextmanager
    def measure_sync(self):
        if not logger.isEnabledFor(logging.DEBUG):
            yield
            return
        self._stats = stats = _CaptureStats()
        try:
            yield
        finally:
            self._stats = None
            stats.report()

    def _changed(self, raw: np.ndarray) -> bool:
        # 两块小缓冲交替使用。不能把共享的 raw 视图留到下一次 IPC 调用。
        sample = raw[::8, ::8, :3]
        if self._sample is None or self._sample.shape != sample.shape:
            self._sample = np.empty_like(sample)
        np.copyto(self._sample, sample)
        if self._prev is not None and self._prev.shape == sample.shape and cv2.norm(
            self._prev, self._sample, cv2.NORM_INF
        ) == 0:
            return False
        self._prev, self._sample = self._sample, self._prev
        return True

    def grab(self) -> tuple[np.ndarray, float]:
        with self._lock:
            stats = self._stats
            if stats:
                begin = time.perf_counter()
            while True:
                if stats:
                    before = time.perf_counter()
                raw = self._capture()
                t = time.perf_counter()
                if stats:
                    stats.captures += 1
                    stats.ipc_s += t - before
                    stats.ipc_max = max(stats.ipc_max, t - before)
                if self._changed(raw) or t - self._last >= self.idle_s:
                    self._last = t
                    if stats:
                        converting = time.perf_counter()
                    frame = frame_bgr(raw)
                    if stats:
                        end = time.perf_counter()
                        stats.frames += 1
                        stats.grab_s += end - begin
                        stats.convert_s += end - converting
                        if stats.last_frame is not None:
                            stats.max_gap = max(stats.max_gap, t - stats.last_frame)
                        stats.last_frame = t
                    return frame, t

    def _capture(self) -> np.ndarray:
        """截一张；失败时先重试（每次按包名重新查游戏的 display），还不行就重连一次，都失败才抛 :class:`MuMuIpcError`。
        重连后分辨率变了也抛出：坐标都是按原来的分辨率算的。"""
        try:
            return self.ipc.capture_raw()
        except MuMuIpcError as e:
            logger.warning("MuMu 截图失败（%s），%.0f 秒内重试", e, RECOVER_S)
        deadline = time.monotonic() + RECOVER_S
        while time.monotonic() < deadline:
            time.sleep(RECOVER_STEP_S)
            d = self.ipc.game_display_id()
            if d >= 0 and d != self.ipc.display_id:
                logger.debug("游戏的 display_id 变了：%s → %s", self.ipc.display_id, d)
                self.ipc.display_id = d
            try:
                raw = self.ipc.capture_raw()
            except MuMuIpcError:
                continue
            logger.info("MuMu 截图恢复了")
            return raw
        size = self.size
        self.ipc.connect()  # 重新连接，重新查 display 和分辨率；连不上时抛 MuMuIpcError
        if self.size != size:
            raise MuMuIpcError(f"nemu_capture_display(分辨率从 {size[0]}x{size[1]} 变成了 {self.size[0]}x{self.size[1]})", RET_FAILED)
        raw = self.ipc.capture_raw()
        logger.info("重新连接 MuMu 后截图恢复了")
        return raw


class MuMuTouch:
    """触点编号 0~9 映射为 DLL 的 1~10；对已按下的触点再次 down 即移动。"""

    def __init__(self, ipc: MuMuIpc):
        self.ipc = ipc
        self._down: set[int] = set()

    def down(self, finger: int, x: int, y: int) -> None:
        self.ipc.finger_down(finger + 1, x, y)
        self._down.add(finger)

    def move(self, finger: int, x: int, y: int) -> None:
        self.ipc.finger_down(finger + 1, x, y)

    def up(self, finger: int) -> None:
        self.ipc.finger_up(finger + 1)
        self._down.discard(finger)

    def flush(self) -> None:
        pass

    def release_all(self) -> None:
        for f in sorted(self._down):
            self.ipc.finger_up(f + 1)
        self._down.clear()

    def tap(self, x: int, y: int, hold_s: float = 0.06) -> None:
        """界面操作用的单击（触点 9，避开演奏用的低编号触点）。"""
        self.down(9, x, y)
        time.sleep(hold_s)
        self.up(9)


def open_mumu(cfg: DeviceConfig) -> MuMuIpc:
    ipc = MuMuIpc(cfg.mumu_path, cfg.instance, package=cfg.package)
    ipc.connect()
    return ipc


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _get(d: dict, *keys: str):
    for k in keys:
        d = d.get(k) if isinstance(d, dict) else None
    return d


def describe_mumu(cfg: DeviceConfig) -> list[str]:
    """模拟器版本和这个实例的性能设置（读 MuMu 安装目录下的配置文件），反馈问题时看卡顿用；读不到的项略去。"""
    root = Path(cfg.mumu_path)
    parts = []
    version = _get(_read_json(root / "configs" / "install_config.json"), "product", "version")
    if version:
        parts.append(f"MuMu {version}")
    vm = next(iter(sorted(root.glob(f"vms/*-{cfg.instance}/configs"))), None)
    if vm is not None:
        cpu, mem = (_get(_read_json(vm / "vm_config.json"), "vm", k) for k in ("cpu", "memory"))
        fps = _get(_read_json(vm / "customer_config.json"), "setting", "frame_setting", "desired_framerate")
        parts += [f"{label} {v}{unit}" for label, v, unit in (("CPU", cpu, " 核"), ("内存", mem, " GB"), ("帧率", fps, "")) if v]
    return parts
