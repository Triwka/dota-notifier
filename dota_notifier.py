#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dota 2 match-found notifier for Windows.

Listens for the shell "taskbar flash" event (HSHELL_FLASH) emitted by the Dota 2
window. When Dota is in the background and a match is found, the game flashes
its taskbar button - we catch that and push a notification to your phone
(ntfy / Telegram / MAX) with a screenshot of the game and two action buttons
(Accept / Requeue), plus an optional on-screen alarm on the PC.

No game memory is read and nothing is injected into Dota: only public Windows
APIs (window flashes, screen capture, synthetic mouse clicks after calibration).
"""

import argparse
import array
import ctypes
import math
import os
import secrets
import signal
import sys
import tempfile
import time
import subprocess
import wave
import json
import threading
import urllib.error
import urllib.request
from ctypes import wintypes

import winsound

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)

HSHELL_FLASH = 0x8006
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

WM_DESTROY = 0x0002
WM_PAINT = 0x000F
WM_CLOSE = 0x0010
WM_KEYDOWN = 0x0100
WM_TIMER = 0x0113
WM_ERASEBKGND = 0x0014
WM_LBUTTONDOWN = 0x0201
VK_ESCAPE = 0x1B

DT_CENTER = 0x0001
DT_VCENTER = 0x0004
DT_SINGLELINE = 0x0020
TRANSPARENT = 1

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SPI_GETWORKAREA = 0x0030
IDC_ARROW = 32512
WS_POPUP = 0x80000000
WS_OVERLAPPED = 0x00000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
ERROR_CLASS_ALREADY_EXISTS = 1410


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wintypes.HDC),
        ("fErase", wintypes.BOOL),
        ("rcPaint", wintypes.RECT),
        ("fRestore", wintypes.BOOL),
        ("fIncUpdate", wintypes.BOOL),
        ("rgbReserved", ctypes.c_byte * 32),
    ]


user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.RegisterShellHookWindow.argtypes = [wintypes.HWND]
user32.RegisterShellHookWindow.restype = wintypes.BOOL
user32.DeregisterShellHookWindow.argtypes = [wintypes.HWND]
user32.DeregisterShellHookWindow.restype = wintypes.BOOL
user32.DefWindowProcW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wintypes.WORD
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.TranslateMessage.restype = wintypes.BOOL
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.PostQuitMessage.restype = None
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
user32.KillTimer.restype = wintypes.BOOL
user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
user32.InvalidateRect.restype = wintypes.BOOL
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetClientRect.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wintypes.HANDLE
user32.SetProcessDPIAware.argtypes = []
user32.SetProcessDPIAware.restype = wintypes.BOOL
user32.SystemParametersInfoW.argtypes = [
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(wintypes.RECT), wintypes.UINT,
]
user32.SystemParametersInfoW.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.BeginPaint.restype = wintypes.HDC
user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.EndPaint.restype = wintypes.BOOL
user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
user32.FillRect.restype = ctypes.c_int
user32.DrawTextW.argtypes = [
    wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT,
]
user32.DrawTextW.restype = ctypes.c_int

gdi32.CreateSolidBrush.argtypes = [wintypes.DWORD]
gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetBkMode.restype = ctypes.c_int
gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.DWORD]
gdi32.SetTextColor.restype = wintypes.DWORD
gdi32.CreateFontW.argtypes = [
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.LPCWSTR,
]
gdi32.CreateFontW.restype = wintypes.HFONT

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.ClientToScreen.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
user32.mouse_event.restype = None
user32.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, wintypes.DWORD, ctypes.c_size_t]
user32.keybd_event.restype = None

SW_RESTORE = 9
SW_SHOWMINNOACTIVE = 7
VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.GetProcessTimes.argtypes = [
    wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
    ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
]
kernel32.GetProcessTimes.restype = wintypes.BOOL


def rgb(r, g, b):
    return r | (g << 8) | (b << 16)


def build_alarm_wav(path=None):
    rate = 44100
    segments = [
        (880.0, 0.16), (0, 0.05), (880.0, 0.16), (0, 0.05),
        (1318.5, 0.16), (0, 0.05), (1318.5, 0.16), (0, 0.12),
        (1760.0, 0.42), (0, 0.32),
    ]
    fade = max(1, int(rate * 0.006))
    samples = array.array("h")
    for freq, dur in segments:
        n = int(rate * dur)
        if freq <= 0:
            samples.extend(array.array("h", [0]) * n)
            continue
        for i in range(n):
            env = min(1.0, i / fade, (n - 1 - i) / fade)
            t = i / rate
            w = 2 * math.pi * freq * t
            val = 0.62 * math.sin(w) + 0.24 * math.sin(2 * w) + 0.10 * math.sin(3 * w)
            samples.append(int(32767 * 0.82 * env * val))
    if path is None:
        path = os.path.join(tempfile.gettempdir(), "dota_notifier_alarm.wav")
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(samples.tobytes())
    return path


def now_str():
    return time.strftime("%H:%M:%S")


APP_NAME = "Dota 2 Notifier"
TITLE = "Dota 2"
HERE = os.path.dirname(os.path.abspath(__file__))
STARTUP_LNK_NAME = "DotaNotifier.lnk"
TASK_NAME = "DotaNotifier"


MAX_API = "https://platform-api2.max.ru"
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")


def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def max_request(token, method, path, body=None, timeout=40):
    data = None
    headers = {"Authorization": token}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(MAX_API + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        raise RuntimeError(f"HTTP {e.code}: {raw}") from None


def max_send(token, user_id, text):
    return max_request(token, "POST", f"/messages?user_id={int(user_id)}", {"text": text})


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


DEFAULT_POINTS = {
    "accept": [0.50, 0.50],
    "decline": [0.50, 0.58],
    "requeue": [0.92, 0.93],
}


def ntfy_send(topic, text, server="https://ntfy.sh", actions=None, alert=True):
    body = {
        "topic": topic,
        "title": TITLE,
        "message": text,
        "priority": 5 if alert else 3,
        "tags": ["video_game", "rotating_light"] if alert else ["video_game"],
    }
    if actions:
        body["actions"] = actions
    req = urllib.request.Request(
        server.rstrip("/") + "/",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return _ntfy_id(resp.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')}") from None


def _ntfy_id(raw):
    try:
        return json.loads(raw.decode("utf-8")).get("id")
    except Exception:
        return None


def ntfy_delete(topic, msg_id, server="https://ntfy.sh"):
    req = urllib.request.Request(
        server.rstrip("/") + "/" + topic + "/" + msg_id, method="DELETE")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            resp.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')}") from None


_VP = ctypes.c_void_p
user32.GetWindowDC.argtypes = [_VP]
user32.GetWindowDC.restype = _VP
user32.GetDC.argtypes = [_VP]
user32.GetDC.restype = _VP
user32.ReleaseDC.argtypes = [_VP, _VP]
user32.ReleaseDC.restype = ctypes.c_int
user32.GetWindowRect.argtypes = [_VP, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.PrintWindow.argtypes = [_VP, _VP, wintypes.UINT]
user32.PrintWindow.restype = wintypes.BOOL
gdi32.CreateCompatibleDC.argtypes = [_VP]
gdi32.CreateCompatibleDC.restype = _VP
gdi32.CreateCompatibleBitmap.argtypes = [_VP, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = _VP
gdi32.DeleteDC.argtypes = [_VP]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.BitBlt.argtypes = [_VP, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         _VP, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
gdi32.BitBlt.restype = wintypes.BOOL
gdi32.StretchBlt.argtypes = [_VP, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             _VP, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
gdi32.StretchBlt.restype = wintypes.BOOL
gdi32.SetStretchBltMode.argtypes = [_VP, ctypes.c_int]
gdi32.SetStretchBltMode.restype = ctypes.c_int
gdi32.SetBrushOrgEx.argtypes = [_VP, ctypes.c_int, ctypes.c_int, _VP]
gdi32.SetBrushOrgEx.restype = wintypes.BOOL
gdi32.GetDIBits.argtypes = [_VP, _VP, wintypes.UINT, wintypes.UINT, _VP, _VP, wintypes.UINT]
gdi32.GetDIBits.restype = ctypes.c_int


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def _jpeg_bytes(width, height, bgra, quality=72):
    import io
    from PIL import Image
    img = Image.frombuffer("RGBA", (width, height), bytes(bgra), "raw", "BGRA", 0, 1).convert("RGB")
    out = io.BytesIO()
    img.save(out, "JPEG", quality=quality)
    return out.getvalue()


def _grab(hwnd, max_width):
    if hwnd:
        rc = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rc))
        w, h = rc.right - rc.left, rc.bottom - rc.top
        if w < 100 or h < 100 or rc.left <= -30000:
            return None
        src = user32.GetWindowDC(hwnd)
    else:
        w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        src = user32.GetDC(None)
    if not src:
        return None
    tw = min(w, max_width)
    th = max(1, int(h * tw / w))
    full_dc = gdi32.CreateCompatibleDC(src)
    full_bmp = gdi32.CreateCompatibleBitmap(src, w, h)
    small_dc = gdi32.CreateCompatibleDC(src)
    small_bmp = gdi32.CreateCompatibleBitmap(src, tw, th)
    old_full = gdi32.SelectObject(full_dc, full_bmp)
    old_small = gdi32.SelectObject(small_dc, small_bmp)
    try:
        if hwnd:
            ok = user32.PrintWindow(hwnd, full_dc, 2)
        else:
            ok = gdi32.BitBlt(full_dc, 0, 0, w, h, src, 0, 0, 0x00CC0020)
        if not ok:
            return None
        gdi32.SetStretchBltMode(small_dc, 4)
        gdi32.SetBrushOrgEx(small_dc, 0, 0, None)
        gdi32.StretchBlt(small_dc, 0, 0, tw, th, full_dc, 0, 0, w, h, 0x00CC0020)
        bih = BITMAPINFOHEADER()
        bih.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bih.biWidth, bih.biHeight = tw, -th
        bih.biPlanes, bih.biBitCount = 1, 32
        buf = ctypes.create_string_buffer(tw * th * 4)
        got = gdi32.GetDIBits(small_dc, small_bmp, 0, th, buf, ctypes.byref(bih), 0)
        if got != th:
            return None
        data = bytes(buf)
        if max(data[0::997]) < 8 and max(data[1::1009]) < 8 and max(data[2::1013]) < 8:
            return None
        return _jpeg_bytes(tw, th, data)
    finally:
        gdi32.SelectObject(full_dc, old_full)
        gdi32.SelectObject(small_dc, old_small)
        gdi32.DeleteObject(full_bmp)
        gdi32.DeleteObject(small_bmp)
        gdi32.DeleteDC(full_dc)
        gdi32.DeleteDC(small_dc)
        user32.ReleaseDC(hwnd if hwnd else None, src)


def capture_jpeg(hwnd=None, max_width=1280):
    shot = _grab(hwnd, max_width) if hwnd else None
    kind = "Dota window"
    if shot is None:
        shot = _grab(None, max_width)
        kind = "full screen"
    if shot is None:
        raise RuntimeError("could not capture a screenshot")
    return shot, kind


def _hdr(value):
    import base64
    try:
        value.encode("ascii")
        return value
    except UnicodeEncodeError:
        return "=?UTF-8?B?" + base64.b64encode(value.encode("utf-8")).decode("ascii") + "?="


def ntfy_send_image(topic, text, jpeg, server="https://ntfy.sh", actions=None):
    headers = {
        "Content-Type": "image/jpeg",
        "Filename": "dota.jpg",
        "Title": TITLE,
        "Priority": "5",
        "Tags": "video_game,rotating_light",
        "Message": _hdr(text),
    }
    if actions:
        headers["Actions"] = _hdr(json.dumps(actions, ensure_ascii=False))
    req = urllib.request.Request(
        server.rstrip("/") + "/" + topic, data=jpeg, headers=headers, method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return _ntfy_id(resp.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')}") from None


def tg_request(token, method, body=None, timeout=40):
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(body or {}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')}") from None


def tg_setup(token):
    print("Send /start to your Telegram bot. Waiting...", flush=True)
    offset = None
    while True:
        body = {"timeout": 30}
        if offset is not None:
            body["offset"] = offset
        res = tg_request(token, "getUpdates", body, timeout=60)
        for upd in res.get("result", []):
            offset = upd["update_id"] + 1
            chat = (upd.get("message") or {}).get("chat") or {}
            if chat.get("id"):
                cfg = load_config()
                cfg["tg_token"] = token
                cfg["tg_chat_id"] = chat["id"]
                with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
                tg_request(token, "sendMessage", {
                    "chat_id": chat["id"],
                    "text": "Dota Notifier connected. A message will arrive here when a match is found.",
                })
                print("Saved to config.json, test message sent.", flush=True)
                return 0


def max_setup(token):
    print("Send any message to your MAX bot (or press Start). Waiting...", flush=True)
    marker = None
    while True:
        path = "/updates?timeout=30&types=bot_started,message_created"
        if marker is not None:
            path += f"&marker={marker}"
        res = max_request(token, "GET", path, timeout=60)
        marker = res.get("marker", marker)
        for upd in res.get("updates", []):
            user = upd.get("user") or (upd.get("message") or {}).get("sender") or {}
            uid = user.get("user_id")
            if uid and not user.get("is_bot"):
                cfg = load_config()
                cfg["max_token"] = token
                cfg["max_user_id"] = uid
                with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
                print(f"Found: {user.get('name') or user.get('first_name')} (user_id={uid}). Saved to config.json", flush=True)
                max_send(token, uid, "Dota Notifier connected. A message will arrive here when a match is found.")
                print("Test message sent.", flush=True)
                return 0


class DotaNotifier:
    CLASS_LISTENER = "DotaNotifierListener"
    CLASS_POPUP = "DotaNotifierPopup"
    TIMER_ANIM = 1
    TIMER_AUTOCLOSE = 2
    TIMER_TEST = 3
    TIMER_WAKE = 4

    def __init__(self, processes, cooldown=12.0, timeout=45.0, sound=True,
                 sound_file=None, test=False, debug=False, local_alert=None,
                 screenshot=None, screenshot_delay=None):
        self.processes = {p.strip().lower() for p in processes if p.strip()}
        self.cooldown = cooldown
        self.timeout = timeout
        self.sound_enabled = sound
        self.sound_file = sound_file
        self.test = test
        self.debug = debug
        cfg = load_config()
        self.max_token = os.environ.get("MAX_BOT_TOKEN") or cfg.get("max_token")
        self.max_user_id = os.environ.get("MAX_USER_ID") or cfg.get("max_user_id")
        if local_alert is None:
            self.local_alert = bool(cfg.get("local_alert", False))
        else:
            self.local_alert = local_alert
        if "NTFY_TOPIC" in os.environ:
            self.ntfy_topic = os.environ["NTFY_TOPIC"].strip()
        else:
            self.ntfy_topic = cfg.get("ntfy_topic")
        self.ntfy_server = cfg.get("ntfy_server", "https://ntfy.sh")
        self.tg_token = cfg.get("tg_token")
        self.tg_chat_id = cfg.get("tg_chat_id")
        self.cmd_topic = cfg.get("ntfy_cmd_topic")
        if self.ntfy_topic and not self.cmd_topic and "NTFY_TOPIC" not in os.environ:
            self.cmd_topic = f"{self.ntfy_topic}_cmd_{secrets.token_hex(8)}"
            cfg["ntfy_cmd_topic"] = self.cmd_topic
            try:
                save_config(cfg)
            except OSError:
                pass
        self.points = dict(DEFAULT_POINTS)
        for k, v in (cfg.get("points") or {}).items():
            if k in self.points and isinstance(v, list) and len(v) == 2:
                self.points[k] = [float(v[0]), float(v[1])]
        self.cmd_window = float(cfg.get("cmd_window", 90))
        self.startup_grace = float(cfg.get("startup_grace", 120))
        if screenshot is None:
            self.screenshot = bool(cfg.get("screenshot", True))
        else:
            self.screenshot = screenshot
        if screenshot_delay is None:
            self.screenshot_delay = max(0.0, float(cfg.get("screenshot_delay", 6.0)))
        else:
            self.screenshot_delay = max(0.0, float(screenshot_delay))
        self.click_lock = threading.Lock()
        self.last_click = None

        self.wm_shellhook = user32.RegisterWindowMessageW("SHELLHOOK")
        self.hinst = kernel32.GetModuleHandleW(None)
        self.listener = None
        self.popup = None
        self.popup_visible = False
        self.last_trigger = -1e9
        self.ntfy_msg_id = None
        self.flash_state = 0
        self.fonts = None
        self.wav_path = None

        self._listener_proc = WNDPROC(self._listener_wndproc)
        self._popup_proc = WNDPROC(self._popup_wndproc)

    # ---------- logging ----------

    def _log(self, text):
        if sys.stdout is None:
            return
        try:
            print(f"[{now_str()}] {text}", flush=True)
        except Exception:
            pass

    # ---------- setup ----------

    def _register_class(self, name, proc):
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0x0003
        wc.lpfnWndProc = proc
        wc.hInstance = self.hinst
        wc.hCursor = user32.LoadCursorW(None, IDC_ARROW)
        wc.lpszClassName = name
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err != ERROR_CLASS_ALREADY_EXISTS:
                raise ctypes.WinError(err)

    def _create_windows(self):
        self._register_class(self.CLASS_LISTENER, self._listener_proc)
        self._register_class(self.CLASS_POPUP, self._popup_proc)

        self.listener = user32.CreateWindowExW(
            0, self.CLASS_LISTENER, "DotaNotifierListener", WS_OVERLAPPED,
            0, 0, 0, 0, None, None, self.hinst, None,
        )
        if not self.listener:
            raise ctypes.WinError(ctypes.get_last_error())

        self.popup = user32.CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            self.CLASS_POPUP, "Dota 2", WS_POPUP,
            0, 0, 800, 230, None, None, self.hinst, None,
        )
        if not self.popup:
            raise ctypes.WinError(ctypes.get_last_error())

    def _prepare_sound(self):
        if not self.sound_enabled:
            return
        if self.sound_file:
            if os.path.isfile(self.sound_file):
                self.wav_path = self.sound_file
            else:
                self._log(f"Sound file not found: {self.sound_file} - sound disabled")
                self.sound_enabled = False
            return
        try:
            self.wav_path = build_alarm_wav()
        except Exception as e:
            self._log(f"Could not prepare sound ({e!r}) - sound disabled")
            self.sound_enabled = False

    # ---------- window geometry / fonts ----------

    def _compute_popup_rect(self):
        wa = wintypes.RECT()
        if not user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(wa), 0):
            wa.left, wa.top = 0, 0
            wa.right = user32.GetSystemMetrics(0)
            wa.bottom = user32.GetSystemMetrics(1)
        wa_w = max(1, wa.right - wa.left)
        wa_h = max(1, wa.bottom - wa.top)
        scale = max(0.75, min(2.0, wa_w / 1920.0))
        w = min(int(820 * scale), wa_w - 40)
        h = int(232 * scale)
        x = wa.left + (wa_w - w) // 2
        y = wa.top + int(wa_h * 0.10)
        return x, y, w, h, scale

    def _make_font(self, px, weight):
        return gdi32.CreateFontW(
            -int(px), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI"
        )

    def _ensure_fonts(self, scale):
        if self.fonts:
            return
        self.fonts = {
            "big": self._make_font(66 * scale, 800),
            "mid": self._make_font(27 * scale, 600),
            "small": self._make_font(19 * scale, 400),
        }

    # ---------- sound ----------

    def _start_sound(self):
        if not self.sound_enabled or not self.wav_path:
            return
        try:
            winsound.PlaySound(
                self.wav_path,
                winsound.SND_FILENAME | winsound.SND_ASYNC
                | winsound.SND_LOOP | winsound.SND_NODEFAULT,
            )
        except RuntimeError as e:
            self._log(f"Sound did not start: {e}")
            try:
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            except Exception:
                pass

    def _stop_sound(self):
        if not self.sound_enabled:
            return
        try:
            winsound.PlaySound(None, 0)
        except Exception:
            pass

    # ---------- process lookup ----------

    def _process_name(self, hwnd):
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value).lower()
            return ""
        finally:
            kernel32.CloseHandle(h)

    def _process_start_epoch(self, hwnd):
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return None
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not h:
            return None
        try:
            ct, et, kt, ut = (wintypes.FILETIME(), wintypes.FILETIME(),
                              wintypes.FILETIME(), wintypes.FILETIME())
            if not kernel32.GetProcessTimes(
                h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)
            ):
                return None
            ft = (ct.dwHighDateTime << 32) | ct.dwLowDateTime
            return ft / 1e7 - 11644473600.0
        finally:
            kernel32.CloseHandle(h)

    # ---------- notification flow ----------

    def _on_flash(self, hwnd):
        exe = self._process_name(hwnd)
        if exe not in self.processes:
            if self.debug:
                self._log(f"flash: {exe or '?'} (hwnd=0x{hwnd & 0xFFFFFFFFFFFFFFFF:X}) - not watched")
            return
        started = self._process_start_epoch(hwnd)
        if started is not None and time.time() - started < self.startup_grace:
            self._log(
                f"flash from {exe} {time.time() - started:.0f} s after launch "
                f"(grace {self.startup_grace:g} s) - startup flash, ignoring"
            )
            return
        if user32.GetForegroundWindow() == hwnd:
            self._log("Dota is already in the foreground - no notification needed")
            return
        self._trigger(f"window flash {exe}")

    def _trigger(self, source):
        now = time.monotonic()
        if self.popup_visible:
            self._log(f"Signal ({source}), but the popup is already visible - skipping")
            return
        if now - self.last_trigger < self.cooldown:
            self._log(
                f"Signal ({source}), but only {now - self.last_trigger:.1f} s "
                "since the last notification - skipping"
            )
            return
        self.last_trigger = now
        self._log(f"MATCH FOUND ({source}) - sending notification and starting the alarm")
        self._send_remote()
        if self.local_alert:
            self._show_popup()

    def _ntfy_actions(self):
        if not self.cmd_topic:
            return None
        url = self.ntfy_server.rstrip("/") + "/" + self.cmd_topic
        return [
            {"action": "http", "label": "Accept", "url": url, "body": "accept", "clear": True},
            {"action": "http", "label": "Requeue", "url": url, "body": "requeue", "clear": True},
        ]

    def _find_dota_window(self):
        found = []

        def cb(hwnd, _lparam):
            if user32.IsWindowVisible(hwnd) and self._process_name(hwnd) in self.processes:
                rc = wintypes.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(rc))
                found.append((rc.right * rc.bottom, hwnd))
            return True

        user32.EnumWindows(WNDENUMPROC(cb), 0)
        if not found:
            return None
        found.sort(reverse=True)
        return found[0][1]

    def _focus(self, hwnd):
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.keybd_event(VK_MENU, 0, 0, 0)
        user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        user32.SetForegroundWindow(hwnd)
        for _ in range(20):
            if user32.GetForegroundWindow() == hwnd:
                return True
            time.sleep(0.05)
        return False

    def _click(self, name):
        prev = user32.GetForegroundWindow()
        hwnd = self._find_dota_window()
        was_iconic = bool(hwnd and user32.IsIconic(hwnd))
        try:
            return self._click_inner(name, hwnd)
        finally:
            if hwnd:
                self._restore_focus(hwnd, prev, was_iconic)

    def _restore_focus(self, hwnd, prev, was_iconic):
        time.sleep(0.4)
        if user32.GetForegroundWindow() != hwnd:
            return
        if was_iconic:
            user32.ShowWindow(hwnd, SW_SHOWMINNOACTIVE)
            self._log("Dota minimized again so its flashes keep reaching us")
        elif prev and prev != hwnd and user32.IsWindow(prev):
            user32.keybd_event(VK_MENU, 0, 0, 0)
            user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
            user32.SetForegroundWindow(prev)
            self._log("Focus restored to the previous window so flashes keep reaching us")

    def _click_inner(self, name, hwnd):
        self.last_click = None
        if not hwnd:
            return "Dota window not found"
        if not self._focus(hwnd):
            return "Could not bring Dota to the foreground"
        time.sleep(0.5)
        rc = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(rc))
        fx, fy = self.points[name]
        pt = wintypes.POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        x = pt.x + int(rc.right * fx)
        y = pt.y + int(rc.bottom * fy)
        user32.SetCursorPos(x, y)
        time.sleep(0.15)
        user32.SetCursorPos(x + 1, y)
        time.sleep(0.05)
        user32.SetCursorPos(x, y)
        time.sleep(0.1)
        user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.08)
        user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        self.last_click = (x, y)
        self._log(f"Click '{name}' at ({x}, {y})")
        return None

    def _handle_command(self, cmd):
        cmd = (cmd or "").strip().lower()
        labels = {"accept": "Accept", "decline": "Decline", "requeue": "Requeue"}
        if cmd not in labels:
            self._log(f"Unknown command: {cmd!r}")
            return
        if cmd in ("accept", "decline") and time.monotonic() - self.last_trigger > self.cmd_window:
            self._log(f"Command '{labels[cmd]}' ignored: no match found or more than "
                      f"{self.cmd_window:g} s have passed.")
            return
        with self.click_lock:
            try:
                err = self._click(cmd)
            except Exception as e:
                err = repr(e)
        if err:
            self._log(f"Error '{labels[cmd]}': {err}")
        elif self.last_click:
            x, y = self.last_click
            self._log(f"'{labels[cmd]}': click at ({x}, {y}) sent")
        else:
            self._log(f"'{labels[cmd]}': click sent")
        self._delete_last()

    def _delete_last(self):
        msg_id = self.ntfy_msg_id
        if not msg_id or not self.ntfy_topic:
            return
        self.ntfy_msg_id = None
        try:
            ntfy_delete(self.ntfy_topic, msg_id, self.ntfy_server)
            self._log(f"Notification {msg_id} deleted from ntfy")
        except Exception as e:
            self._log(f"Could not delete notification {msg_id}: {e}")

    def _cmd_loop(self):
        url = self.ntfy_server.rstrip("/") + "/" + self.cmd_topic + "/json"
        self._log("Listening for phone commands (ntfy)")
        while True:
            try:
                with urllib.request.urlopen(url, timeout=120) as resp:
                    for raw in resp:
                        try:
                            data = json.loads(raw.decode("utf-8"))
                        except ValueError:
                            continue
                        if data.get("event") == "message":
                            threading.Thread(
                                target=self._handle_command,
                                args=(data.get("message"),), daemon=True,
                            ).start()
            except Exception as e:
                if self.debug:
                    self._log(f"Command stream: {e!r}")
            time.sleep(3)

    def _send_ntfy(self):
        self._delete_last()
        text = f"Match found! ({now_str()}) Press ACCEPT."
        actions = self._ntfy_actions()
        if self.screenshot:
            delay = self.screenshot_delay - (time.monotonic() - self.last_trigger)
            if delay > 0:
                self._log(f"ntfy: waiting {delay:.1f} s for the Dota screen to load")
                time.sleep(delay)
            try:
                jpeg, kind = capture_jpeg(self._find_dota_window())
            except Exception as e:
                self._log(f"ntfy: screenshot failed ({e}), sending without it")
            else:
                self._log(f"ntfy: screenshot ({kind}, {len(jpeg) // 1024} KB)")
                msg_id = ntfy_send_image(self.ntfy_topic, text, jpeg, self.ntfy_server, actions=actions)
                self.ntfy_msg_id = msg_id
                return
        msg_id = ntfy_send(self.ntfy_topic, text, self.ntfy_server, actions=actions)
        self.ntfy_msg_id = msg_id

    def _send_remote(self):
        text = f"Match found! ({now_str()}) Press ACCEPT."
        channels = []
        if self.ntfy_topic:
            channels.append(("ntfy", self._send_ntfy))
        if self.tg_token and self.tg_chat_id:
            channels.append(("Telegram", lambda: tg_request(
                self.tg_token, "sendMessage", {"chat_id": self.tg_chat_id, "text": "Dota 2: " + text})))
        if self.max_token and self.max_user_id:
            channels.append(("MAX", lambda: max_send(self.max_token, self.max_user_id, "Dota 2: " + text)))

        def work(name, fn):
            for attempt in range(3):
                try:
                    fn()
                    self._log(f"{name}: notification sent")
                    return
                except Exception as e:
                    self._log(f"{name}: send error (attempt {attempt + 1}): {e}")
                    time.sleep(1.5)

        for name, fn in channels:
            threading.Thread(target=work, args=(name, fn), daemon=True).start()

    def _show_popup(self):
        x, y, w, h, scale = self._compute_popup_rect()
        self._ensure_fonts(scale)
        self.flash_state = 0
        user32.SetWindowPos(
            self.popup, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW
        )
        user32.InvalidateRect(self.popup, None, False)
        self.popup_visible = True
        user32.SetTimer(self.popup, self.TIMER_ANIM, 380, None)
        user32.SetTimer(self.popup, self.TIMER_AUTOCLOSE, int(self.timeout * 1000), None)
        self._start_sound()

    def _dismiss(self):
        if not self.popup_visible:
            return
        self.popup_visible = False
        user32.KillTimer(self.popup, self.TIMER_ANIM)
        user32.KillTimer(self.popup, self.TIMER_AUTOCLOSE)
        user32.ShowWindow(self.popup, SW_HIDE)
        self._stop_sound()
        self._log("Popup dismissed")

    def _paint_popup(self, hwnd):
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        try:
            rc = wintypes.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rc))
            w, h = rc.right, rc.bottom
            if self.flash_state == 0:
                bg = rgb(196, 22, 22)
            else:
                bg = rgb(24, 24, 24)
            brush = gdi32.CreateSolidBrush(bg)
            user32.FillRect(hdc, ctypes.byref(rc), brush)
            gdi32.DeleteObject(brush)

            gdi32.SetBkMode(hdc, TRANSPARENT)
            gdi32.SetTextColor(hdc, rgb(255, 255, 255))

            lines = (
                ("MATCH FOUND!", "big", 0.05, 0.56),
                ("Dota 2  -  press ACCEPT in game", "mid", 0.57, 0.79),
                ("Click here to silence the alarm", "small", 0.80, 0.96),
            )
            for text, key, top, bottom in lines:
                r = wintypes.RECT(0, int(h * top), w, int(h * bottom))
                old = gdi32.SelectObject(hdc, self.fonts[key])
                user32.DrawTextW(
                    hdc, text, -1, ctypes.byref(r),
                    DT_CENTER | DT_VCENTER | DT_SINGLELINE,
                )
                gdi32.SelectObject(hdc, old)
        finally:
            user32.EndPaint(hwnd, ctypes.byref(ps))

    # ---------- window procedures ----------

    def _listener_wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == self.wm_shellhook and wparam == HSHELL_FLASH:
                self._on_flash(lparam)
                return 0
            if msg == WM_TIMER:
                if wparam == self.TIMER_WAKE:
                    return 0
                if wparam == self.TIMER_TEST:
                    user32.KillTimer(hwnd, self.TIMER_TEST)
                    self._trigger("test")
                    return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception as e:
            self._log(f"Error in event handler: {e!r}")
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _popup_wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_PAINT:
                self._paint_popup(hwnd)
                return 0
            if msg == WM_ERASEBKGND:
                return 1
            if msg == WM_TIMER:
                if wparam == self.TIMER_ANIM:
                    self.flash_state ^= 1
                    user32.InvalidateRect(hwnd, None, False)
                    return 0
                if wparam == self.TIMER_AUTOCLOSE:
                    self._dismiss()
                    return 0
            if msg == WM_LBUTTONDOWN:
                self._dismiss()
                return 0
            if msg == WM_KEYDOWN and wparam == VK_ESCAPE:
                self._dismiss()
                return 0
            if msg == WM_CLOSE:
                self._dismiss()
                return 0
        except Exception as e:
            self._log(f"Error in popup window: {e!r}")
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # ---------- main loop ----------

    def _on_sigint(self, signum, frame):
        user32.PostQuitMessage(0)

    def run(self):
        self._create_windows()
        if not user32.RegisterShellHookWindow(self.listener):
            err = ctypes.get_last_error()
            self._log(f"RegisterShellHookWindow failed: {ctypes.WinError(err)}")
            return 2
        self._prepare_sound()
        if self.cmd_topic:
            threading.Thread(target=self._cmd_loop, daemon=True).start()

        signal.signal(signal.SIGINT, self._on_sigint)
        signal.signal(signal.SIGTERM, self._on_sigint)
        user32.SetTimer(self.listener, self.TIMER_WAKE, 400, None)

        self._log(
            f"{APP_NAME} started. Watching window flashes of: "
            + ", ".join(sorted(self.processes))
        )
        self._log(
            "Works while Dota 2 is in the background (the game flashes its taskbar button). "
            "No notification? Run with --debug and check whether dota2.exe flashes at all."
        )
        self._log(
            f"Sound: {'on' if self.sound_enabled else 'off'}, "
            f"cooldown: {self.cooldown:g} s, "
            f"popup autoclose: {self.timeout:g} s"
            f"{'' if self.local_alert else ' (popup disabled, phone only)'}. "
            "Press Ctrl+C to exit."
        )
        if self.test:
            user32.SetTimer(self.listener, self.TIMER_TEST, 1200, None)
            self._log("Test mode: notification in a couple of seconds")

        msg = wintypes.MSG()
        try:
            while True:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret == 0 or ret == -1:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            self._cleanup()
        self._log("Bye.")
        return 0

    def _cleanup(self):
        self._stop_sound()
        try:
            if self.listener:
                user32.DeregisterShellHookWindow(self.listener)
            if self.popup:
                user32.DestroyWindow(self.popup)
            if self.listener:
                user32.DestroyWindow(self.listener)
        except Exception:
            pass
        if self.fonts:
            for f in self.fonts.values():
                try:
                    gdi32.DeleteObject(f)
                except Exception:
                    pass
            self.fonts = None


def _pythonw():
    exe = sys.executable
    w = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return w if os.path.isfile(w) else exe


def _startup_lnk():
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(appdata, "Microsoft", "Windows", "Start Menu",
                        "Programs", "Startup", STARTUP_LNK_NAME)


def install_autostart(elevated=False):
    script = os.path.join(HERE, "dota_notifier.py")
    lnk = _startup_lnk()
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('" + lnk.replace("'", "''") + "');"
        "$s.TargetPath='" + _pythonw().replace("'", "''") + "';"
        "$s.Arguments='-X utf8 \"" + script + "\"';"
        "$s.WorkingDirectory='" + HERE.replace("'", "''") + "';"
        "$s.WindowStyle=7;"
        "$s.Description='Dota 2 Notifier';"
        "$s.Save()"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True,
                       creationflags=0x08000000)
    except Exception as e:
        print(f"Could not create the Startup shortcut: {e}", flush=True)
        return 1
    print(f"Autostart installed: {lnk}", flush=True)
    if elevated:
        cmd = f'"{_pythonw()}" -X utf8 "{script}"'
        r = subprocess.run(["schtasks", "/Create", "/TN", TASK_NAME, "/TR", cmd,
                            "/SC", "ONLOGON", "/RL", "HIGHEST", "/F"],
                           capture_output=True, text=True)
        if r.returncode == 0:
            try:
                os.remove(lnk)
            except OSError:
                pass
            print(f"Scheduled task '{TASK_NAME}' created (runs elevated at logon); "
                  "shortcut removed.", flush=True)
        else:
            print("Could not create the elevated task (needs an admin console): "
                  + (r.stderr or r.stdout).strip(), flush=True)
            return 1
    return 0


def uninstall_autostart():
    lnk = _startup_lnk()
    try:
        if os.path.isfile(lnk):
            os.remove(lnk)
            print(f"Removed: {lnk}", flush=True)
        else:
            print("Startup shortcut not found.", flush=True)
    except OSError as e:
        print(f"Could not remove the shortcut: {e}", flush=True)
    r = subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
                       capture_output=True, text=True)
    if r.returncode == 0:
        print(f"Scheduled task '{TASK_NAME}' removed.", flush=True)
    return 0


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Dota 2 match-found notifier: catches the Dota 2 taskbar flash "
                    "and pushes a phone notification (with screenshot and action buttons)."
    )
    p.add_argument(
        "--process", default="dota2.exe",
        help="process name(s), comma-separated, default dota2.exe",
    )
    p.add_argument(
        "--cooldown", type=float, default=12.0,
        help="minimum seconds between notifications (default 12)",
    )
    p.add_argument(
        "--timeout", type=float, default=45.0,
        help="seconds before the local popup closes itself (default 45)",
    )
    p.add_argument("--no-sound", action="store_true", help="no alarm sound")
    p.add_argument("--sound-file", default=None, help="custom WAV file for the alarm")
    p.add_argument("--test", action="store_true", help="send a test notification right after start")
    p.add_argument("--ntfy-setup", metavar="TOPIC", default=None,
                   help="save the ntfy topic to config.json and send a test push")
    p.add_argument("--tg-setup", metavar="TOKEN", default=None,
                   help="Telegram bot token: find chat_id (after sending /start) and save it")
    p.add_argument("--max-setup", metavar="TOKEN", default=None,
                   help="MAX bot token: find your user_id (after messaging the bot) and save it")
    p.add_argument("--debug", action="store_true", help="log flashes of all windows")
    p.add_argument("--calibrate", choices=["accept", "decline", "requeue"], default=None,
                   help="remember a button position: hover it in Dota within --delay seconds")
    p.add_argument("--delay", type=float, default=6.0, help="seconds before calibration")
    p.add_argument("--press", choices=["accept", "decline", "requeue"], default=None,
                   help="test: click a game button once and exit")
    p.add_argument("--no-ntfy", action="store_true", help="disable phone push (PC alarm only)")
    p.add_argument("--local-alert", action="store_true", help="also show the flashing PC popup")
    p.add_argument("--no-screenshot", action="store_true", help="send ntfy push without a screenshot")
    p.add_argument("--screenshot-delay", type=float, default=None, metavar="SECONDS",
                   help="seconds to wait after the match is found before taking the screenshot (default 6)")
    p.add_argument("--install-autostart", action="store_true",
                   help="start automatically at logon (Startup shortcut + optional scheduled task)")
    p.add_argument("--uninstall-autostart", action="store_true", help="remove autostart entries")
    p.add_argument("--elevated-task", action="store_true", help="with --install-autostart: make the logon task run as highest privileges")
    args = p.parse_args(argv)
    if args.no_ntfy:
        os.environ["NTFY_TOPIC"] = ""
    return args


def main(argv=None):
    args = parse_args(argv)
    if args.ntfy_setup:
        topic = args.ntfy_setup.strip()
        cfg = load_config()
        cfg["ntfy_topic"] = topic
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        try:
            ntfy_send(topic, "Dota Notifier connected. A notification will arrive here when a match is found.")
        except Exception as e:
            print(f"Send error: {e}", flush=True)
            return 1
        print("Saved to config.json, test notification sent.", flush=True)
        return 0
    if args.tg_setup:
        try:
            return tg_setup(args.tg_setup.strip())
        except KeyboardInterrupt:
            return 1
        except Exception as e:
            print(f"Error: {e}", flush=True)
            return 1
    if args.max_setup:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(errors="replace")
        try:
            return max_setup(args.max_setup.strip())
        except KeyboardInterrupt:
            return 1
        except Exception as e:
            print(f"Error: {e}", flush=True)
            return 1
    if args.install_autostart:
        return install_autostart(elevated=args.elevated_task)
    if args.uninstall_autostart:
        return uninstall_autostart()
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(errors="replace")
        except Exception:
            pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass
    notifier = DotaNotifier(
        processes=args.process.split(","),
        cooldown=args.cooldown,
        timeout=args.timeout,
        sound=not args.no_sound,
        sound_file=args.sound_file,
        test=args.test,
        debug=args.debug,
        local_alert=True if args.local_alert else None,
        screenshot=False if args.no_screenshot else None,
        screenshot_delay=args.screenshot_delay,
    )
    if args.calibrate:
        hwnd = notifier._find_dota_window()
        if not hwnd:
            print("Dota window not found", flush=True)
            return 1
        print(f"Hover over the '{args.calibrate}' button in Dota. Waiting {args.delay:g} s...", flush=True)
        time.sleep(args.delay)
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        org = wintypes.POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(org))
        rc = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(rc))
        fx = round((pt.x - org.x) / rc.right, 4)
        fy = round((pt.y - org.y) / rc.bottom, 4)
        if not (0 <= fx <= 1 and 0 <= fy <= 1):
            print(f"Cursor ({pt.x}, {pt.y}) is outside the Dota window, not saving", flush=True)
            return 1
        cfg = load_config()
        cfg.setdefault("points", {})[args.calibrate] = [fx, fy]
        save_config(cfg)
        print(f"Saved: {args.calibrate} = [{fx}, {fy}]", flush=True)
        return 0
    if args.press:
        err = notifier._click(args.press)
        print(err or "Click sent", flush=True)
        return 1 if err else 0
    try:
        return notifier.run()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
