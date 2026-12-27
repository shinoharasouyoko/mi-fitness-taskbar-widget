"""Mi Fitness widget for Windows. Watch-only cloud data and direct BLE heart rate."""

from __future__ import annotations

import asyncio
import configparser
import ctypes
import re
from contextlib import suppress
import sys
import time
import win32api
import win32con
import win32event
import winerror
import win32gui
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QTimer, QThread, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton,
    QSlider, QSpinBox, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from mi_fitness_mcp.adapters.mi_fitness_cloud import MiFitnessCloudAdapter
from widget_account import MultipleAccounts, widget_account
from watch_data import Metrics, aggregate, read_hr


WINDOW_W, WINDOW_H = 196, 40
X_RATIO = 0.66            # default: left of the tray icons on most screens
TASKBAR_GAP = 0
MUTEX_NAME = "MiFitnessTaskbarWidgetSingleInstance"
INI_PATH = Path(__file__).resolve().with_name("widget.ini")
_mutex_handle = None   # keep alive for the process lifetime

HEART_COLOR = QColor(232, 3, 82)      # #E80352
STEP_COLOR = QColor(61, 220, 151)     # mint green
SLEEP_COLOR = QColor(132, 75, 233)    # purple
KCAL_COLOR = QColor(255, 159, 26)     # orange
LIVE_DOT = QColor(115, 185, 154, 160)
CLOUD_DOT = QColor(195, 155, 103, 155)


def is_fullscreen_active() -> bool:
    """True while a foreground window covers a whole monitor (fullscreen app)."""
    try:
        state = ctypes.c_int(0)
        hr = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
        if hr >= 0 and state.value in (3, 4):  # D3D fullscreen / presentation mode
            return True
    except Exception:
        pass
    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return False
        cls = win32gui.GetClassName(hwnd)
        if cls in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            return False
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        ww, wh = right - left, bottom - top
        if ww <= 0 or wh <= 0:
            return False
        for _hmon, _hdc, rect in win32api.EnumDisplayMonitors(None, None):
            ml, mt, mr, mb = rect[0], rect[1], rect[2], rect[3]
            mw, mh = mr - ml, mb - mt
            if mw <= 0 or mh <= 0:
                continue
            if (ww >= mw * 0.98 and wh >= mh * 0.98
                    and left <= ml + 2 and top <= mt + 2
                    and right >= mr - 2 and bottom >= mb - 2):
                return True
    except Exception:
        pass
    return False


def load_position() -> tuple[int, int] | None:
    """Saved (x, y) in logical pixels, or None to fall back to the taskbar."""
    if not INI_PATH.exists():
        return None
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(INI_PATH, encoding="utf-8")
        if not parser.has_section("widget"):
            return None
        x = parser.getint("widget", "x", fallback=None)
        y = parser.getint("widget", "y", fallback=None)
        return (x, y) if x is not None and y is not None else None
    except (configparser.Error, OSError, ValueError):
        return None


def save_position(x: int, y: int) -> None:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(INI_PATH, encoding="utf-8")
    except (configparser.Error, OSError):
        parser = configparser.ConfigParser(interpolation=None)
    if not parser.has_section("widget"):
        parser.add_section("widget")
    parser.set("widget", "x", str(int(x)))
    parser.set("widget", "y", str(int(y)))
    try:
        with INI_PATH.open("w", encoding="utf-8") as fh:
            parser.write(fh)
    except OSError:
        pass


def clear_position() -> None:
    """Drop x/y so the widget returns to its taskbar default on next launch."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(INI_PATH, encoding="utf-8")
    except (configparser.Error, OSError):
        return
    if not parser.has_section("widget"):
        return
    changed = False
    for key in ("x", "y"):
        if parser.has_option("widget", key):
            parser.remove_option("widget", key)
            changed = True
    if not changed:
        return
    try:
        with INI_PATH.open("w", encoding="utf-8") as fh:
            parser.write(fh)
    except OSError:
        pass


class Poller(QThread):
    updated = Signal(object, float)
    status = Signal(str)
    radio = Signal(str)
    pulse = Signal(int, float)
    found = Signal(object)

    def __init__(self, name=""):
        super().__init__()
        self.name = name
        self.loop = self.task = None
        self.stopping = False

    def request_refresh(self):
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(self.refresh.set)

    def select(self, name):
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(self._change, name)

    def _change(self, name):
        self.name = name
        self.bluetooth.cancel()

    def stop(self):
        self.stopping = True
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(self.task.cancel)
        self.wait()

    def run(self):
        try:
            asyncio.run(self._main())
        except asyncio.CancelledError:
            pass

    async def _main(self):
        self.refresh = asyncio.Event()
        self.task = asyncio.current_task()
        self.loop = asyncio.get_running_loop()
        if self.stopping:
            return
        self.bluetooth = asyncio.create_task(self._listen(self.name))
        cloud = asyncio.create_task(self._cloud())
        try:
            while True:
                try:
                    await asyncio.shield(self.bluetooth)
                except asyncio.CancelledError:
                    if self.task.cancelling():
                        raise
                self.pulse.emit(0, time.perf_counter())
                self.bluetooth = asyncio.create_task(self._listen(self.name))
        finally:
            self.bluetooth.cancel()
            cloud.cancel()
            await asyncio.gather(self.bluetooth, cloud, return_exceptions=True)

    async def _listen(self, target):
        try:
            from bleak import BleakClient, BleakScanner
            from bleak.uuids import normalize_uuid_16
        except ImportError:
            self.radio.emit("缺少蓝牙依赖 bleak")
            await asyncio.Future()

        if target == "off":
            self.radio.emit("心率广播已关闭")
            await asyncio.Future()
        while True:
            try:
                self.radio.emit("寻找 " + target if target else "请在托盘选择手表")
                devices = await BleakScanner.discover(timeout=4, return_adv=True)
                matches = {}
                for device, adv in devices.values():
                    name = (adv.local_name or device.name or "").strip()
                    if name and name.isprintable() and (re.search(r"watch\s*s5", name, re.I)
                                 or normalize_uuid_16(0x180D) in adv.service_uuids):
                        matches.setdefault(name, []).append(device)
                self.found.emit(sorted(n for n in matches if len(matches[n]) == 1))
                if not target or len(matches.get(target, [])) != 1:
                    if target and target in matches:
                        self.radio.emit("发现多块同名手表，未连接")
                    await asyncio.sleep(10 if target else 26)
                    continue
                self.radio.emit("正在连接 " + target)
                disconnected = asyncio.Event()
                async with BleakClient(matches[target][0], timeout=10,
                                       disconnected_callback=lambda _, e=disconnected: e.set()) as client:
                    last = time.monotonic()

                    def receive(_, data, closed=disconnected):
                        nonlocal last
                        stamp = time.perf_counter()
                        bpm = read_hr(data)
                        if bpm and not closed.is_set():
                            last = time.monotonic()
                            self.pulse.emit(bpm, stamp)

                    await client.start_notify(normalize_uuid_16(0x2A37), receive)
                    self.radio.emit("已连接 " + target)
                    try:
                        while time.monotonic() - last < 15:
                            try:
                                await asyncio.wait_for(disconnected.wait(), 3)
                                break
                            except TimeoutError:
                                pass
                    finally:
                        disconnected.set()
                        self.pulse.emit(0, time.perf_counter())
            except Exception as exc:
                self.radio.emit("蓝牙重试中 " + type(exc).__name__)
            await asyncio.sleep(5)

    async def _cloud(self):
        delay = 5
        while True:
            adapter = None
            try:
                account = await asyncio.to_thread(widget_account)
                if not account:
                    self.status.emit("请运行 login.bat 登录")
                    self.refresh.clear()
                    try:
                        await asyncio.wait_for(self.refresh.wait(), 5)
                    except TimeoutError:
                        pass
                    continue
                adapter = MiFitnessCloudAdapter(user_id=account.user_id, pass_token=account.token,
                                                region=account.region)
                if not await adapter.connect():
                    raise ConnectionError
                delay = 5
                records = {}
                due = {}
                day = None
                recheck = time.monotonic() + 30
                while True:
                    if time.monotonic() >= recheck:
                        if await asyncio.to_thread(widget_account) != account:
                            self.updated.emit(Metrics(datetime.now().date()), time.perf_counter())
                            break
                        recheck = time.monotonic() + 30
                    manual = self.refresh.is_set()
                    self.refresh.clear()
                    now = datetime.now().date()
                    if day != now:
                        records.clear()
                        due.clear()
                        day = now
                    start = time.monotonic()
                    intervals = {"steps": 10, "calories": 10, "heart_rate": 10,
                                 "single_heart_rate": 60, "sleep": 120}
                    keys = [k for k in intervals if manual or start >= due.get(k, 0)]
                    # Use the preceding day too. The cloud can omit its first time bucket.
                    since = (day - timedelta(days=1)).isoformat()
                    with adapter.bypass_cache():
                        results = await asyncio.gather(
                            *(adapter._fetch_key(k, since, day.isoformat()) for k in keys),
                            return_exceptions=True)
                    received = time.perf_counter()
                    if datetime.now().date() != day:
                        continue
                    failed = []
                    for key, rows in zip(keys, results):
                        if isinstance(rows, Exception):
                            failed.append(key)
                        else:
                            records[key] = rows
                            due[key] = start + intervals[key]
                    if len(failed) < len(keys):
                        self.updated.emit(aggregate(records, time.time()), received)
                    if failed:
                        self.status.emit("部分数据同步失败，稍后重试")
                        if not adapter.is_connected():
                            break
                        deadline = time.monotonic() + 30
                    else:
                        self.status.emit("")
                        deadline = min(due.values())
                    await asyncio.sleep(max(0, 2 - (time.monotonic() - start)))
                    try:
                        await asyncio.wait_for(self.refresh.wait(),
                                               max(0.05, deadline - time.monotonic()))
                    except TimeoutError:
                        pass
            except MultipleAccounts:
                self.updated.emit(Metrics(datetime.now().date()), time.perf_counter())
                self.status.emit("检测到多个扫码账号，请在接入页确认使用的账号")
                await asyncio.sleep(5)
            except Exception as exc:
                self.status.emit("云同步失败，重试中 " + type(exc).__name__)
                await asyncio.sleep(delay)
                delay = min(120, delay * 2)
            finally:
                if adapter:
                    with suppress(Exception):
                        await adapter.close()


class Bubble(QWidget):
    clicked = Signal()
    tooltip = Signal(str)

    def __init__(self):
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(WINDOW_W, WINDOW_H)
        self._custom_pos = load_position()
        self._user_hidden = False
        self._hidden_by_fullscreen = False
        self.metrics = Metrics(datetime.now().date())
        self.live = self.last_pulse = self.live_wall = 0
        self.display = self.pending = self.paint_ms = None
        self.tip = self.problem = ""
        self.checked = "--:--:--"
        self.radio_status = "蓝牙准备中"
        self.update_display()
        self.apply_position()
        self.keepawake = QTimer(self)
        # Only re-assert the z-order here. Re-applying move() every tick would
        # drag a custom-placed widget straight back onto the taskbar.
        self.keepawake.timeout.connect(self.ensure_topmost)
        self.keepawake.start(1500)

        # Vanish completely while any app is fullscreen (game, video, F11...).
        self.fullscreen_check = QTimer(self)
        self.fullscreen_check.timeout.connect(self.check_fullscreen)
        self.fullscreen_check.start(600)

        # Poll the mouse ourselves so the window can stay fully click-through.
        self._flash = 0.0
        self._was_down = False
        self.clickcheck = QTimer(self)
        self.clickcheck.timeout.connect(self.check_click)
        self.clickcheck.start(80)
        self.age_check = QTimer(self)
        self.age_check.timeout.connect(self.update_display)
        self.age_check.start(1000)

    def check_click(self) -> None:
        """Emit clicked when a left-click lands inside the transparent bubble area."""
        if not self.isVisible():
            return
        try:
            cx, cy = win32api.GetCursorPos()
            # Use the real physical window rect (DPI-aware), no manual scaling.
            left, top, right, bottom = win32gui.GetWindowRect(int(self.winId()))
            inside = left - 4 <= cx <= right + 4 and top - 4 <= cy <= bottom + 4
            down = win32api.GetAsyncKeyState(win32con.VK_LBUTTON) < 0
            if inside and down and not self._was_down:
                self.clicked.emit()
                self._flash = time.monotonic() + 0.5
                self.update()
                # A click passes through to the taskbar, which may repaint over
                # us; force ourselves back on top shortly after.
                QTimer.singleShot(400, self.ensure_topmost)
                QTimer.singleShot(550, self.update)
            self._was_down = down
        except Exception:
            pass

    def default_xy(self) -> tuple[int, int]:
        """Logical-pixel position of the taskbar slot just left of the tray."""
        screen = QApplication.primaryScreen()
        g = screen.geometry()
        a = screen.availableGeometry()
        top = g.bottom() + 1 - (g.height() - a.height())
        return int(g.width() * X_RATIO), top + TASKBAR_GAP

    def current_xy(self) -> tuple[int, int]:
        return self._custom_pos if self._custom_pos is not None else self.default_xy()

    def check_fullscreen(self) -> None:
        """Hide the whole bubble while a fullscreen app owns a monitor."""
        try:
            fullscreen = is_fullscreen_active()
        except Exception:
            fullscreen = False
        if fullscreen:
            if self.isVisible():
                self.hide()
                self._hidden_by_fullscreen = True
        elif self._hidden_by_fullscreen:
            self._hidden_by_fullscreen = False
            self._was_down = False
            if not self._user_hidden:
                self.show()
                self.apply_position()

    def ensure_topmost(self) -> None:
        if not self.isVisible():
            return
        try:
            win32gui.SetWindowPos(
                int(self.winId()), win32con.HWND_TOPMOST, 0, 0, 0, 0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
            )
            self.raise_()
        except Exception:
            pass

    def apply_position(self) -> None:
        self.move(*self.current_xy())
        self.ensure_topmost()

    def set_preview_position(self, pos: tuple[int, int] | None) -> None:
        """Live preview only: change where it is drawn, do not touch widget.ini."""
        self._custom_pos = pos
        self.apply_position()

    def save_current_position(self) -> None:
        if self._custom_pos is None:
            clear_position()
        else:
            save_position(*self._custom_pos)

    def reset_to_taskbar(self) -> None:
        self._custom_pos = None
        clear_position()
        self.apply_position()

    def set_values(self, values, received):
        self.metrics = values
        self.checked = datetime.now().strftime("%H:%M:%S")
        self.update_display(received)

    def on_heart(self, bpm, received):
        self.live = bpm
        self.last_pulse = received
        self.live_wall = time.time()
        self.update_display(received)

    def update_display(self, received=None):
        now = time.time()
        today = datetime.fromtimestamp(now).date()
        m = self.metrics if self.metrics.day == today else Metrics(today)
        direct = (self.live and 0 <= time.perf_counter() - self.last_pulse < 8
                  and 0 <= now - self.live_wall < 8)
        cloud_hr = m.bpm if 0 <= now - m.hr_at < 900 else None
        display = (self.live if direct else cloud_hr, m.steps, m.kcal, m.minutes,
                   bool(direct), bool(self.problem), bool(m.steps_at and now-m.steps_at > 900),
                   bool(m.kcal_at and now-m.kcal_at > 900))
        if self.display != display:
            self.display = display
            (self._bpm, self._steps, self._kcal, self._sleep,
             self.direct, self.offline, self.steps_old, self.kcal_old) = display
            self.pending = received
            self.update()

        def label(ts):
            return datetime.fromtimestamp(ts).strftime("%H:%M") if ts else "暂无"

        hr = "蓝牙直连" if direct else "云端 " + label(m.hr_at)
        if m.bpm and not direct and not cloud_hr:
            hr += " 已过期"
        if m.ambiguous:
            detail = "发现多个设备，已暂停云端显示"
        elif m.phone_only:
            detail = "仅收到手机活动，等待手表同步"
        else:
            detail = f"步数 {label(m.steps_at)}  活动千卡 {label(m.kcal_at)}"
        lines = [f"心率 {hr}", detail, f"睡眠含午睡 {label(m.sleep_at)}",
                 self.problem or f"上次查云端 {self.checked}", self.radio_status]
        tip = "\n".join(lines)
        if tip != self.tip:
            self.tip = tip
            self.tooltip.emit(tip)

    def on_status(self, problem):
        self.problem = problem
        self.update_display()

    def on_radio(self, status):
        self.radio_status = status
        self.update_display()

    def toggle(self) -> None:
        if self.isVisible():
            self._user_hidden = True
            self.hide()
        else:
            self._user_hidden = False
            self.show()
            self.apply_position()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        flashing = time.monotonic() < self._flash
        p.setBrush(QColor(16, 16, 16, 150 if flashing else 46))
        p.drawRoundedRect(self.rect().adjusted(1, 2, -1, -2), 12, 12)

        p.setBrush(QColor(255, 255, 255, 55))
        for divider_x in (48, 95, 142):
            p.drawRect(QRectF(divider_x, 11, 1, 18))

        icon_top, text_top = 7, 19
        draw_pixel_icon(p, "heart", 25, icon_top, HEART_COLOR)
        draw_pixel_icon(p, "step", 72, icon_top, STEP_COLOR)
        draw_pixel_icon(p, "flame", 119, icon_top, KCAL_COLOR)
        draw_pixel_icon(p, "moon", 166, icon_top, SLEEP_COLOR)

        # Mint marks live BLE. Amber flags cloud heart rate, delayed data or errors.
        for x, colour in ((35, LIVE_DOT if self.direct else CLOUD_DOT if self._bpm else None),
                          (82, CLOUD_DOT if self.steps_old else None),
                          (129, CLOUD_DOT if self.kcal_old else None),
                          (176, CLOUD_DOT if self.offline else None)):
            if colour:
                p.setBrush(colour)
                p.drawEllipse(QPointF(x, 11), 1.75, 1.75)
        h, m = divmod(self._sleep or 0, 60)
        sleep_text = f"{h}h{m:02d}" if self._sleep else "--"
        draw_metric_text(p, str(self._bpm) if self._bpm else "--", 25, text_top, HEART_COLOR, w=6)
        draw_metric_text(p, str(self._steps) if self._steps is not None else "--", 72, text_top, STEP_COLOR, w=6)
        draw_metric_text(p, str(self._kcal) if self._kcal is not None else "--", 119, text_top, KCAL_COLOR, w=6)
        draw_metric_text(p, sleep_text, 166, text_top, SLEEP_COLOR, w=6)
        p.end()
        if self.pending is not None:
            self.paint_ms = (time.perf_counter() - self.pending) * 1000
            self.pending = None


class PositionDialog(QWidget):
    """Tray-driven settings window: sliders + spin boxes, live preview, save/reset."""

    def __init__(self, bubble: Bubble):
        super().__init__()
        self._bubble = bubble
        self._original = bubble._custom_pos
        self._dirty = False
        self._updating = False

        self.setWindowTitle("调整组件位置")
        self.setFont(QFont("Microsoft YaHei", 9))
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)
        self.setFixedSize(410, 204)

        # Sliders span the whole virtual desktop (all monitors) plus a margin,
        # while spin boxes accept any coordinate, even far off-screen.
        screens = QApplication.screens()
        left = min(s.geometry().left() for s in screens)
        top = min(s.geometry().top() for s in screens)
        right = max(s.geometry().right() for s in screens)
        bottom = max(s.geometry().bottom() for s in screens)
        min_x, max_x = left - 500, right - WINDOW_W + 500
        min_y, max_y = top - 500, bottom - WINDOW_H + 500

        x0, y0 = bubble.current_xy()

        self._sx = QSlider(Qt.Horizontal)
        self._sx.setRange(min_x, max_x)
        self._sy = QSlider(Qt.Horizontal)
        self._sy.setRange(min_y, max_y)

        self._xspin = QSpinBox()
        self._xspin.setRange(-8000, 8000)
        self._yspin = QSpinBox()
        self._yspin.setRange(-8000, 8000)

        self._updating = True
        self._xspin.setValue(min(max(x0, -8000), 8000))
        self._yspin.setValue(min(max(y0, -8000), 8000))
        self._sx.setValue(min(max(x0, min_x), max_x))
        self._sy.setValue(min(max(y0, min_y), max_y))
        self._updating = False

        self._sx.valueChanged.connect(self._on_slider)
        self._sy.valueChanged.connect(self._on_slider)
        self._xspin.valueChanged.connect(self._on_spin)
        self._yspin.valueChanged.connect(self._on_spin)

        hint = QLabel(
            "拖动滑块或输入坐标即可预览。主屏左上角为原点。\n"
            "坐标可为负数，单位为逻辑像素。保存后开机仍生效。"
        )
        hint.setWordWrap(True)

        self._save_btn = QPushButton("保存")
        btn_reset = QPushButton("复位到任务栏")
        btn_close = QPushButton("关闭")
        btn_reset.clicked.connect(self._reset)
        self._save_btn.clicked.connect(self._save)
        btn_close.clicked.connect(self.close)

        grid = QGridLayout()
        grid.addWidget(QLabel("X（水平）"), 0, 0)
        grid.addWidget(self._sx, 0, 1)
        grid.addWidget(self._xspin, 0, 2)
        grid.addWidget(QLabel("Y（垂直）"), 1, 0)
        grid.addWidget(self._sy, 1, 1)
        grid.addWidget(self._yspin, 1, 2)

        row = QHBoxLayout()
        row.addWidget(btn_reset)
        row.addStretch(1)
        row.addWidget(self._save_btn)
        row.addWidget(btn_close)

        layout = QVBoxLayout(self)
        layout.addLayout(grid)
        layout.addWidget(hint)
        layout.addLayout(row)

    def _on_slider(self, _value=None) -> None:
        if self._updating:
            return
        self._updating = True
        self._xspin.setValue(self._sx.value())
        self._yspin.setValue(self._sy.value())
        self._updating = False
        self._apply_preview()

    def _on_spin(self, _value=None) -> None:
        if self._updating:
            return
        self._updating = True
        self._sx.setValue(min(max(self._xspin.value(), self._sx.minimum()), self._sx.maximum()))
        self._sy.setValue(min(max(self._yspin.value(), self._sy.minimum()), self._sy.maximum()))
        self._updating = False
        self._apply_preview()

    def _apply_preview(self) -> None:
        self._bubble.set_preview_position((self._xspin.value(), self._yspin.value()))
        self._dirty = True

    def _sync_sliders(self, x: int, y: int) -> None:
        self._updating = True
        self._xspin.setValue(x)
        self._yspin.setValue(y)
        self._sx.setValue(min(max(x, self._sx.minimum()), self._sx.maximum()))
        self._sy.setValue(min(max(y, self._sy.minimum()), self._sy.maximum()))
        self._updating = False

    def _reset(self) -> None:
        self._bubble.reset_to_taskbar()
        self._sync_sliders(*self._bubble.default_xy())
        self._dirty = False

    def _save(self) -> None:
        self._bubble.set_preview_position((self._xspin.value(), self._yspin.value()))
        self._bubble.save_current_position()
        self._dirty = False
        self._save_btn.setText("已保存")
        QTimer.singleShot(1500, lambda: self._save_btn.setText("保存"))

    def closeEvent(self, event) -> None:
        # Discard an unsaved preview, but never rewrite widget.ini here.
        if self._dirty:
            self._bubble.set_preview_position(self._original)
        super().closeEvent(event)


SEG_POINTS = {
    "a": ((2, 1), (12, 1), (10, 4), (4, 4)),
    "b": ((12, 2), (12, 11), (10, 10), (10, 5)),
    "c": ((12, 13), (12, 22), (10, 21), (10, 14)),
    "d": ((2, 23), (12, 23), (10, 20), (4, 20)),
    "e": ((2, 13), (2, 22), (4, 21), (4, 14)),
    "f": ((2, 2), (2, 11), (4, 10), (4, 5)),
    "g": ((2, 10.5), (12, 10.5), (10, 13.5), (4, 13.5)),
}
SEG_CHARS = {
    "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd",
    "4": "fgbc", "5": "afgcd", "6": "afgecd", "7": "abc",
    "8": "abcdefg", "9": "abfgcd", "-": "g",
}
PIXEL_ICONS = {
    "heart": (".##.##.", "#######", "#######", ".#####.", "..###..", "...#..."),
    "step": ("..##...", ".####..", ".####..", ".###...", ".###...", ".##....", ".##...."),
    "moon": ("..###..", ".##....", ".##....", ".##....", ".##....", ".##....", "..###.."),
    "flame": ("...#...", "..###..", "..###..", ".#####.", ".#####.", "#######", "..###.."),
}


def draw_digit(p: QPainter, ch: str, x: float, y: float, w: float, h: float, color: QColor) -> None:
    """Draw one seven-segment digit; unlit segments stay faintly visible."""
    lit = SEG_CHARS.get(ch, "")
    off = QColor(color.red(), color.green(), color.blue(), 34)
    for name, poly in SEG_POINTS.items():
        points = [QPointF(x + px * w / 14.0, y + py * h / 24.0) for px, py in poly]
        p.setBrush(color if name in lit else off)
        p.drawPolygon(QPolygonF(points))


def draw_metric_text(p: QPainter, text: str, center_x: float, top: float,
                     color: QColor, w: float = 7, h: float = 12) -> None:
    """Draw full-length metric text: digits, a dot, or a small unit letter."""
    gap = 2
    widths = [4 if ch == "." else (w if ch.isdigit() or ch == "-" else 5) for ch in text]
    x = center_x - (sum(widths) + gap * (len(text) - 1)) / 2
    font = QFont("Segoe UI", 7)
    font.setBold(True)
    p.setFont(font)
    for ch, cw in zip(text, widths):
        if ch.isdigit() or ch == "-":
            draw_digit(p, ch, x, top, w, h, color)
        elif ch == ".":
            p.setBrush(color)
            p.drawRect(QRectF(x + 1, top + h - 3, 2, 2))
        else:
            p.setPen(color)
            p.drawText(QRectF(x, top, cw, h), Qt.AlignCenter, ch)
            p.setPen(Qt.NoPen)
        x += cw + gap


def draw_pixel_icon(p: QPainter, name: str, center_x: float, top: float,
                    color: QColor, block: float = 1.5) -> None:
    """Draw a tiny bitmap icon centred on its column."""
    rows = PIXEL_ICONS[name]
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    left = center_x - len(rows[0]) * block / 2
    for y, row in enumerate(rows):
        for x, cell in enumerate(row):
            if cell == "#":
                p.drawRect(QRectF(left + x * block, top + y * block, block, block))


def tray_icon() -> QIcon:
    pm = QPixmap(32, 32)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 107, 61))
    p.drawEllipse(4, 4, 24, 24)
    p.setBrush(QColor(255, 255, 255))
    p.drawRect(14, 8, 4, 16)
    p.drawRect(8, 14, 16, 4)
    p.end()
    return QIcon(pm)


def acquire_lock() -> bool:
    """Windows named mutex: atomic even if two launches race."""
    global _mutex_handle
    _mutex_handle = win32event.CreateMutex(None, True, MUTEX_NAME)
    return win32api.GetLastError() != winerror.ERROR_ALREADY_EXISTS


_position_dialog = None   # keep the settings window alive while open


def open_position_dialog(bubble: Bubble) -> None:
    global _position_dialog
    if _position_dialog is not None and _position_dialog.isVisible():
        _position_dialog.raise_()
        _position_dialog.activateWindow()
        return
    _position_dialog = PositionDialog(bubble)
    _position_dialog.show()
    _position_dialog.raise_()
    _position_dialog.activateWindow()


def main() -> None:
    if not acquire_lock():
        sys.exit(0)   # another instance already owns the lock

    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    bubble = Bubble()
    bubble.show()

    tray = QSystemTrayIcon(tray_icon(), app)
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(INI_PATH, encoding="utf-8")
    target = parser.get("watch", "name", fallback="")
    poller = Poller(target)
    menu = QMenu()
    info = menu.addAction("正在同步…")
    info.setEnabled(False)
    menu.addAction("立即同步", poller.request_refresh)
    devices = menu.addMenu("心率广播 · 选择手表")
    nearby = []

    def choose(name):
        nonlocal target
        target = name
        settings = configparser.ConfigParser(interpolation=None)
        settings.read(INI_PATH, encoding="utf-8")
        settings["watch"] = {"name": name}
        with INI_PATH.open("w", encoding="utf-8") as fh:
            settings.write(fh)
        poller.select(name)

    def list_watches(names):
        nearby[:] = names

    def device_menu():
        devices.clear()
        devices.addAction("手表设置 → 运动设置 → 心率广播").setEnabled(False)
        if target and target != "off":
            devices.addAction("已选 " + target).setEnabled(False)
        for name in nearby:
            devices.addAction(name, lambda checked=False, device=name: choose(device))
        devices.addAction("重新搜索", lambda: poller.select(target if target != "off" else ""))
        devices.addAction("关闭蓝牙接收", lambda: choose("off"))

    def update_info():
        info.setText(bubble.tip + "\n绿点为直连，橙点为云端心率、延迟或异常")

    devices.aboutToShow.connect(device_menu)
    menu.aboutToShow.connect(update_info)
    poller.found.connect(list_watches)
    menu.addSeparator()
    menu.addAction("调整组件位置…", lambda: open_position_dialog(bubble))
    menu.addAction("复位到任务栏", bubble.reset_to_taskbar)
    menu.addAction("显示 / 隐藏悬浮窗", bubble.toggle)
    menu.addSeparator()
    menu.addAction("退出", app.quit)
    tray.setContextMenu(menu)
    tray.setToolTip(bubble.tip)
    bubble.tooltip.connect(tray.setToolTip)
    tray.show()

    bubble.clicked.connect(poller.request_refresh)
    poller.updated.connect(bubble.set_values)
    poller.pulse.connect(bubble.on_heart)
    poller.radio.connect(bubble.on_radio)
    poller.status.connect(bubble.on_status)
    app.aboutToQuit.connect(poller.stop)
    poller.start()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
