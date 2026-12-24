"""启动演奏子进程（``python -m ournotes_auto --json-log --stdin-stop ...``），转发日志并传递停止请求。"""

from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

logger = logging.getLogger(__name__)

WORKER_LOGGER = "ournotes_auto.worker"  # 子进程里不是 JSON 的输出（未捕获的异常等）记在这个名字下
_LEVELS = logging.getLevelNamesMapping()
# requests 按这几个环境变量走代理（小写的优先）。设在 Agent 进程里，检查更新、更新程序和演奏进程都会继承
PROXY_ENV = ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")
_ORIGINAL_PROXY = {k: os.environ.get(k) for k in PROXY_ENV}
# 子进程输出里有这些就是分配不到内存（#94：OpenBLAS 在 C 里直接 exit(1)，Python 接不住）；大小写照原样
OOM_MARKS = (
    b"Memory allocation",  # OpenBLAS error: Memory allocation still failed after 10 retries, giving up.
    b"MemoryError",  # Python、numpy（_ArrayMemoryError）、OpenCV（OutOfMemoryError）
    b"Insufficient memory",  # OpenCV
    b"bad_alloc",  # C++
    b"bad allocation",  # MSVC 的 std::bad_alloc
    b"[WinError 1455]",  # 页面文件太小，无法完成操作
    b"[WinError 8]",  # 内存资源不足，无法处理此命令
)


@dataclass
class WorkerResult:
    returncode: int
    stopped: bool  # 是否发出过停止请求
    killed: bool  # 停止请求后没有按时退出、被强制结束
    out_of_memory: bool = False  # 输出里有分配不到内存的报错（见 OOM_MARKS）
    refill_left: int | None = None  # -1 不限，0 不再补，None 未收到交接
    server: str | None = None  # 自动识别的服，重跑时沿用


def apply_proxy(value: object, environ=None, original: dict[str, str | None] | None = None) -> str:
    """界面选项「网络代理」（如 ``127.0.0.1:7890``，#64）设到环境变量里；空时恢复成 Agent 启动时的样子
    （没设过就用系统代理）。返回用的代理地址，空为没设。"""
    env = os.environ if environ is None else environ
    original = _ORIGINAL_PROXY if original is None else original
    proxy = str(value or "").strip()
    if proxy and "://" not in proxy:
        proxy = "http://" + proxy
    for key in PROXY_ENV:
        new = proxy or original.get(key)
        if new:
            env[key] = new
        else:
            env.pop(key, None)
    return proxy


def parse_line(raw: bytes) -> tuple[int, str, str] | None:
    """子进程的一行输出 → (级别, 日志名, 消息)；空行返回 None。"""
    text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
    if not text.strip():
        return None
    try:
        obj = json.loads(text)
    except ValueError:
        obj = None
    if isinstance(obj, dict) and isinstance(obj.get("msg"), str):
        level = _LEVELS.get(str(obj.get("level", "")), logging.INFO)
        return level, str(obj.get("name") or WORKER_LOGGER), obj["msg"]
    return logging.WARNING, WORKER_LOGGER, text


def relay(raw: bytes) -> None:
    """按子进程里的日志名与级别重新记一遍，由本进程的处理器输出到界面和文件。"""
    parsed = parse_line(raw)
    if parsed is not None:
        level, name, msg = parsed
        logging.getLogger(name).log(level, "%s", msg)


def _pump(stream: IO[bytes], q: queue.Queue) -> None:
    try:
        for raw in stream:
            q.put(raw)
    except (OSError, ValueError):
        pass
    finally:
        q.put(None)


def _send(proc: subprocess.Popen, line: bytes) -> None:
    try:
        proc.stdin.write(line)
        proc.stdin.flush()
    except (OSError, ValueError):
        pass  # 子进程已经退出


def run_worker(
    cmd: Sequence[str],
    *,
    cwd: str | Path,
    should_stop: Callable[[], bool],
    should_update: Callable[[], bool] = lambda: False,
    on_line: Callable[[bytes], None] = relay,
    poll_s: float = 0.2,
    grace_s: float = 20.0,
    exit_drain_s: float = 1.0,
    finish_s: float = 0.0,
) -> WorkerResult:
    """运行子进程直到结束。在调用线程里轮询 ``should_stop``（Agent 的 context 只能在回调线程里用）；
    返回真时经标准输入发送 stop，``grace_s`` 秒内没退出就强制结束。``should_update`` 返回真时发送一次 update
    （新版本已下载，挂机到安全的时机以退出码 ``release.EXIT_UPDATE`` 退出）。
    ``finish_s`` 大于 0 时（开着「停止时打完当前这首」）先发 finish：正在打歌就打完这首再退出；
    ``finish_s`` 秒后还没退出再发 stop，照常计 ``grace_s``。"""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    proc = subprocess.Popen(
        list(cmd),
        cwd=cwd,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    q: queue.Queue[bytes | None] = queue.Queue()
    threading.Thread(target=_pump, args=(proc.stdout, q), name="worker-output", daemon=True).start()
    stop_at: float | None = None
    finish_at: float | None = None  # 发 finish 的时刻
    exited_at: float | None = None
    killed = False
    update_sent = False
    oom = False
    refill_left = None
    server = None
    try:
        while True:
            try:
                raw = q.get(timeout=poll_s)
            except queue.Empty:
                raw = b""
            if raw is None:
                break
            if raw:
                if raw.strip() in (b"OURNOTES_SERVER=intl", b"OURNOTES_SERVER=jp"):
                    server = raw.partition(b"=")[2].strip().decode("ascii")
                elif raw.startswith(b"OURNOTES_REFILL="):
                    try:
                        refill_left = int(raw.partition(b"=")[2])
                    except ValueError:
                        refill_left = None
                else:
                    on_line(raw)
                oom = oom or any(m in raw for m in OOM_MARKS)
            now = time.monotonic()
            if proc.poll() is not None:
                # 子进程启动的程序（如 adb 服务）可能继承了输出管道，退出后不一定读得到 EOF
                exited_at = exited_at or now
                if q.empty() and now - exited_at > exit_drain_s:
                    break
            elif stop_at is None and finish_at is None:
                if should_stop():
                    if finish_s > 0:
                        logger.info(
                            "正在停止：开着「停止时打完当前这首」，正在打歌就打完这首歌再停（最多等 %.0f 分钟）；"
                            "要立即停止请退出界面",
                            finish_s / 60,
                        )
                        finish_at = now
                        _send(proc, b"finish\n")
                    else:
                        logger.info("正在停止…")
                        stop_at = now
                        _send(proc, b"stop\n")
                elif not update_sent and should_update():
                    update_sent = True
                    _send(proc, b"update\n")
            elif stop_at is None:
                if now - finish_at > finish_s:
                    logger.warning("打完这首歌等了 %.0f 分钟还没结束，立即停止", finish_s / 60)
                    stop_at = now
                    _send(proc, b"stop\n")
            elif not killed and now - stop_at > grace_s:
                logger.warning("演奏进程 %.0f 秒内没有退出，强制结束", grace_s)
                proc.kill()
                killed = True
        return WorkerResult(proc.wait(), stop_at is not None or finish_at is not None, killed, oom, refill_left, server)
    finally:
        if proc.poll() is None:  # on_line / should_stop 出错
            proc.kill()
            proc.wait()
        try:
            proc.stdin.close()
        except OSError:
            pass
        # 输出管道留给读取线程：它可能还阻塞在 read 上，这时 close 会等它的锁
