"""仅在明确要求时启动指定的本地 MuMu 实例，等 Android 和包管理器就绪。"""

from __future__ import annotations

import json
import logging
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from ..config import DeviceConfig
from ..context import SetupError
from . import adb

logger = logging.getLogger(__name__)


def _run(*args: str, timeout: float = 8) -> bytes:
    return subprocess.run(
        args, capture_output=True, check=True, timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout.strip()


def manager(cfg: DeviceConfig) -> str:
    if cfg.backend != "mumu" or type(cfg.instance) is not int or not 0 <= cfg.instance <= 1535:
        raise SetupError("自动启动只支持本地 MuMu，请检查 device.instance")
    port = 16384 + 32 * cfg.instance
    if adb.adb_serial(cfg) not in (f"127.0.0.1:{port}", f"localhost:{port}"):
        raise SetupError("自动启动要求 device.adb_serial 和 MuMu 实例编号一致")
    for folder in ("nx_main", "shell"):
        path = Path(cfg.mumu_path) / folder / "MuMuManager.exe"
        if path.is_file():
            return str(path)
    raise SetupError(f"在 {cfg.mumu_path} 下找不到 MuMuManager.exe")


def running(cfg: DeviceConfig) -> bool:
    exe = manager(cfg)
    try:
        info = json.loads(_run(exe, "info", "-v", str(cfg.instance), timeout=20))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise SetupError(f"查询 MuMu 实例 {cfg.instance} 失败：{exc}") from exc
    if (not isinstance(info, dict) or info.get("error_code") != 0
            or str(info.get("index")) != str(cfg.instance) or type(info.get("is_process_started")) is not bool):
        raise SetupError(f"无法确认 MuMu 实例 {cfg.instance} 的状态，请检查多开器")
    return info["is_process_started"]


def ensure_started(cfg: DeviceConfig, cancelled: Callable[[], bool], timeout: float = 180) -> bool:
    """正在启动的实例只等待，取消时返回 False，不关闭或重启模拟器。"""
    path, serial = adb.adb_path(cfg), adb.adb_serial(cfg)
    active = running(cfg)
    if cancelled():
        return False
    if not active:
        logger.info("启动 MuMu 实例 %s", cfg.instance)
        try:
            _run(manager(cfg), "control", "-v", str(cfg.instance), "launch", timeout=30)
        except (OSError, subprocess.SubprocessError) as exc:
            raise SetupError(f"启动 MuMu 实例 {cfg.instance} 失败：{exc}") from exc
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cancelled():
            return False
        try:
            _run(path, "connect", serial)
            shell = (path, "-s", serial, "shell")
            if (_run(*shell, "getprop", "sys.boot_completed") == b"1"
                    and _run(*shell, "pm", "path", "android").startswith(b"package:")):
                logger.info("MuMu 实例 %s 已就绪（%s）", cfg.instance, serial)
                return not cancelled()
        except subprocess.SubprocessError as exc:
            logger.debug("等待 MuMu 的 ADB 就绪：%s", exc)
        time.sleep(2)
    raise SetupError(f"等待 MuMu 实例 {cfg.instance}（{serial}）就绪超时，请检查模拟器和 ADB")
