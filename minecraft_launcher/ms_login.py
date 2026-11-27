"""微软浏览器登录（PCL2 式：自动打开浏览器 + 监听窗口标题抓取授权码）。

登录完成后，微软会把浏览器跳转到
    https://login.live.com/oauth20_desktop.srf?code=XXXX&lc=1033
此时浏览器窗口标题会包含该 URL。本模块通过轮询窗口标题来抓取 code，
无需用户手动复制粘贴：

    Windows  -> Win32 EnumWindows
    X11      -> wmctrl / xdotool（装了才用）
    Wayland 等 -> 无法读取窗口标题，提示用户手动粘贴授权码（extract_code 兼容
                 整段地址栏 URL 和纯 code 两种粘贴方式）
"""

import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import webbrowser

try:
    import ctypes
    from ctypes import wintypes

    _HAS_WINFUNCTYPE = hasattr(ctypes, "WINFUNCTYPE")
except Exception:  # noqa: BLE001
    ctypes = None
    wintypes = None
    _HAS_WINFUNCTYPE = False

# 注意：Linux 上 import ctypes / ctypes.wintypes 也能成功，
# 判断必须以平台 + WINFUNCTYPE 是否存在为准，否则会在 EnumWindows 处崩溃。
_WINDOWS = sys.platform == "win32" and _HAS_WINFUNCTYPE


def _auto_capture_supported():
    """当前环境能否自动读取浏览器窗口标题。"""
    if _WINDOWS:
        return True
    if (os.environ.get("XDG_SESSION_TYPE") or "").lower() == "wayland":
        return False
    return bool(shutil.which("wmctrl") or shutil.which("xdotool"))


def _window_titles():
    """返回所有可见窗口标题；拿不到时返回空列表，绝不抛异常。"""
    try:
        if _WINDOWS:
            return _window_titles_win()
        return _window_titles_x11()
    except Exception:  # noqa: BLE001
        return []


def _window_titles_win():
    """Win32 枚举可见窗口标题。"""
    titles = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, lparam):
        if not ctypes.windll.user32.IsWindowVisible(hwnd):
            return True
        length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
        if length:
            buf = ctypes.create_unicode_buffer(length + 1)
            ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
            t = buf.value or ""
            if t:
                titles.append(t)
        return True

    ctypes.windll.user32.EnumWindows(EnumWindowsProc(_cb), 0)
    return titles


def _window_titles_x11():
    """X11 下用 wmctrl / xdotool 读窗口标题（都没装则返回空）。"""
    titles = []
    if shutil.which("wmctrl"):
        out = subprocess.run(["wmctrl", "-l"], capture_output=True,
                             text=True, timeout=3)
        for line in (out.stdout or "").splitlines():
            # <id> <desktop> <x> <y> <w> <h> <host> <title...>
            parts = line.split(None, 7)
            if len(parts) == 8 and parts[7]:
                titles.append(parts[7])
    elif shutil.which("xdotool"):
        ids = subprocess.run(["xdotool", "search", "--onlyvisible", "--name",
                              "oauth20_desktop"], capture_output=True,
                             text=True, timeout=3)
        for wid in (ids.stdout or "").split():
            name = subprocess.run(["xdotool", "getwindowname", wid],
                                  capture_output=True, text=True, timeout=3)
            t = (name.stdout or "").strip()
            if t:
                titles.append(t)
    return titles


def extract_code(text):
    """从手动粘贴的内容里提取授权码。

    兼容三种粘贴方式：整段跳转 URL、含 code= 的片段、以及纯授权码本身。
    """
    if not text:
        return None
    m = re.search(r"[?&]code=([^&\s\"'#]+)", text)
    if m:
        return urllib.parse.unquote(m.group(1))
    t = text.strip()
    if t and "://" not in t and "=" not in t and " " not in t:
        return t
    return None


def _extract_code(title: str):
    """从窗口标题形如 '...oauth20_desktop.srf?code=XXX&lc=1033' 中提取 code。"""
    if "oauth20_desktop.srf" not in title:
        return None
    return extract_code(title)


def get_code_from_browser(
    auth_url: str,
    cancel_event=None,
    timeout: float = 300.0,
    poll_interval: float = 0.5,
    on_status=None,
    open_browser: bool = True,
) -> str:
    """打开系统浏览器登录，自动等待并返回授权码。

    返回授权码；超时或用户取消返回 None。
    cancel_event: threading.Event，调用 cancel_login() 时被设置。
    on_status: 可选回调(文本) 用于更新进度提示。
    open_browser: 是否自动打开浏览器（调用方已打开时可传 False）。
    """
    if open_browser:
        try:
            webbrowser.open(auth_url)
        except Exception:  # noqa: BLE001
            pass
        if on_status:
            on_status("已在浏览器中打开登录页，请完成登录...")

    if not _auto_capture_supported() and on_status:
        on_status("此系统无法自动读取浏览器窗口：登录后请把地址栏中 code= 后面的内容"
                  "（或整段地址）粘贴到「授权码」输入框，再点完成")

    deadline = time.time() + timeout
    while time.time() < deadline:
        if cancel_event and cancel_event.is_set():
            return None
        for title in _window_titles():
            if "oauth20_desktop.srf" in title and "code=" in title:
                code = _extract_code(title)
                if code:
                    if on_status:
                        on_status("已检测到授权码，正在登录...")
                    time.sleep(0.3)  # 确保浏览器先保存
                    return code
        time.sleep(poll_interval)
    return None
