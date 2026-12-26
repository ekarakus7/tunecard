# -*- coding: utf-8 -*-
"""Tunecard - a small "now playing" card that lives on your desktop.

It shows whatever Windows reports as playing (browser tab, Spotify, ...).
Clicking the card opens YouTube Music in the default browser.

Power use: no animation. The card is repainted only when the track or the
play state changes.
"""
import asyncio
import json
import os
import sys
import threading
import webbrowser
from pathlib import Path

from PySide6.QtCore import (QLockFile, QObject, QPointF, QProcess, QRect, QRectF,
                            QSettings, Qt, QTimer, Signal)
from PySide6.QtGui import (QAction, QActionGroup, QColor, QFont, QFontMetricsF, QIcon,
                           QPainter, QPainterPath, QPen, QPixmap, QPolygonF)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionManager as MediaManager,
    GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status)
from winrt.windows.storage.streams import Buffer, InputStreamOptions

APP = "Tunecard"
URL = "https://music.youtube.com"
WINDOWS = sys.platform == "win32"

BG = "#2C3B29"
CHALK = "#F3F5EA"
ACCENT = "#FFE066"

W, H = 340, 108                      # card size at zoom 1
MIN_Z, MAX_Z = 0.75, 2.0
GRIP = 16                            # resize corner
BUTTONS = {"prev": QRectF(108, 68, 30, 30), "play": QRectF(146, 68, 30, 30),
           "next": QRectF(184, 68, 30, 30), "menu": QRectF(W - 30, 6, 24, 20)}


# ---------------------------------------------------------------- media session
class Media(QObject):
    """Watches the Windows media session on its own thread."""
    changed = Signal(object)          # dict, or None when there is no player

    def __init__(self):
        super().__init__()
        self.loop = asyncio.new_event_loop()
        self.wake = None
        self.session = None
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def send(self, command):
        """"prev", "play" or "next"."""
        asyncio.run_coroutine_threadsafe(self.control(command), self.loop)

    async def control(self, command):
        s = self.session
        if not s:
            return
        try:
            if command == "prev":
                await s.try_skip_previous_async()
            elif command == "next":
                await s.try_skip_next_async()
            else:
                await s.try_toggle_play_pause_async()
        except OSError:
            pass                      # the player closed in the meantime
        await asyncio.sleep(0.25)
        self.wake.set()

    def run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self.watch())

    async def watch(self):
        self.wake = asyncio.Event()
        manager, last, art, art_key, tries = None, False, b"", None, 0
        while True:
            try:
                manager = manager or await MediaManager.request_async()
                self.session = pick(manager)
                info = None
                if self.session:
                    props = await self.session.try_get_media_properties_async()
                    status = self.session.get_playback_info().playback_status
                    if props.title:
                        key = (props.title, props.artist)
                        if key != art_key:
                            art, art_key, tries = b"", key, 0
                        # Browsers often deliver the cover a moment after the title.
                        if tries < 4:
                            art = await read_art(props.thumbnail) or art
                            tries += 1
                        info = {"title": props.title, "artist": props.artist,
                                "playing": status == Status.PLAYING, "art": art}
                if info != last:
                    last = info
                    self.changed.emit(info)
            except OSError:
                manager = None        # ask for a new manager next round
            try:
                await asyncio.wait_for(self.wake.wait(), 1.5)
            except asyncio.TimeoutError:
                pass
            self.wake.clear()


def pick(manager):
    """The session that is playing; otherwise the one Windows calls current."""
    current = manager.get_current_session()
    for s in [current, *manager.get_sessions()]:
        if s and s.get_playback_info().playback_status == Status.PLAYING:
            return s
    return current


async def read_art(ref):
    """Cover image bytes, or b"" if there is none."""
    if not ref:
        return b""
    try:
        with await ref.open_read_async() as stream:
            size = stream.size
            if not 0 < size < 5_000_000:
                return b""
            buf = Buffer(size)
            out = await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
            return bytes(memoryview(out))[:out.length]
    except OSError:
        return b""


# ---------------------------------------------------------------- settings
class Settings(dict):
    def __init__(self, folder):
        super().__init__()
        self.path = Path(folder) / "settings.json"
        try:
            self.update(json.loads(self.path.read_text("utf-8")))
        except (OSError, ValueError, TypeError):
            pass

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self), "utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass


# ---------------------------------------------------------------- card
def font(px, bold=False):
    f = QFont()
    f.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
    f.setPixelSize(px)
    f.setWeight(QFont.DemiBold if bold else QFont.Normal)
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


class Card(QWidget):
    def __init__(self, settings, media):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnBottomHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setWindowTitle(APP)
        self.settings, self.media = settings, media
        self.info, self.art = None, QPixmap()
        self.hover, self.press, self.resizing = None, None, False
        self.hwnd = 0
        self.z = 1.0
        self.geo_timer = QTimer(self, singleShot=True, interval=600)
        self.geo_timer.timeout.connect(self.save_geometry)
        self.watchdog = QTimer(self, interval=60_000)
        self.watchdog.setTimerType(Qt.VeryCoarseTimer)
        self.watchdog.timeout.connect(self.check_window)
        self.watchdog.start()
        media.changed.connect(self.show_info)
        self.restore_geometry()

    # ---- window
    def zoom(self, z):
        self.z = max(MIN_Z, min(MAX_Z, z))
        self.setFixedSize(round(W * self.z), round(H * self.z))
        self.update()

    def restore_geometry(self):
        try:
            self.zoom(float(self.settings.get("zoom", 1.0)))
            x, y = (int(v) for v in self.settings["position"])
            r = QRect(x, y, self.width(), self.height())
            if any(s.availableGeometry().intersects(r.adjusted(40, 20, -40, -20))
                   for s in QApplication.screens()):
                self.move(x, y)
                return
        except (KeyError, ValueError, TypeError):
            pass
        area = QApplication.primaryScreen().availableGeometry()
        self.move(area.right() - self.width() - 24, area.top() + 24)

    def save_geometry(self):
        self.settings["position"] = [self.x(), self.y()]
        self.settings["zoom"] = round(self.z, 3)
        self.settings.save()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.pin_to_desktop)

    def pin_to_desktop(self):
        """Attach the window to the desktop so Win+D doesn't hide it."""
        if not WINDOWS or self.hwnd:
            return
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        u.FindWindowW.restype = wintypes.HWND
        u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.IsWindow.argtypes = [wintypes.HWND]
        setter = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
        setter.restype = ctypes.c_ssize_t
        setter.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        progman = u.FindWindowW("Progman", None)
        if progman:
            self.hwnd = int(self.winId())
            setter(self.hwnd, -8, progman)      # GWLP_HWNDPARENT

    def check_window(self):
        if WINDOWS and self.hwnd:
            import ctypes
            if not ctypes.windll.user32.IsWindow(self.hwnd):
                restart()             # Explorer restarted and closed the window

    def moveEvent(self, e):
        self.geo_timer.start()

    def closeEvent(self, e):
        e.accept()
        QApplication.quit()

    # ---- content
    def show_info(self, info):
        old = self.info.get("art") if self.info else None
        self.info = info
        new = info.get("art") if info else None
        if new != old:
            self.art = QPixmap()
            if new:
                self.art.loadFromData(new)
        self.setToolTip(f"{info['title']}\n{info['artist']}".strip() if info else "")
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.scale(self.z, self.z)
        p.setPen(Qt.NoPen)
        bg = QColor(BG)
        bg.setAlphaF(self.settings.get("opacity", 92) / 100)
        p.setBrush(bg)
        p.drawRoundedRect(QRectF(0, 0, W, H), 14, 14)
        self.paint_cover(p, QRectF(10, 10, 88, 88))

        info = self.info
        title = info["title"] if info else "Nothing playing"
        artist = info["artist"] if info else "Click to open YouTube Music"
        self.line(p, QRectF(110, 14, W - 146, 22), title, font(15, True), 1.0)
        self.line(p, QRectF(110, 38, W - 122, 20), artist, font(13), .7)

        for name, r in BUTTONS.items():
            if name != "menu" and not info:
                continue
            if self.hover == name:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 40))
                p.drawRoundedRect(r, 8, 8)
            self.paint_icon(p, name, r.center())

        if self.hover and not self.settings.get("locked"):      # resize corner
            p.setPen(QPen(QColor(255, 255, 255, 90), 1.5))
            for d in (6, 10):
                p.drawLine(QPointF(W - d - 2, H - 4), QPointF(W - 4, H - d - 2))

    def paint_cover(self, p, r):
        clip = QPainterPath()
        clip.addRoundedRect(r, 9, 9)
        p.save()
        p.setClipPath(clip)
        p.fillRect(r, QColor(0, 0, 0, 70))
        if not self.art.isNull():
            # fill the square, cropping wide video thumbnails in the middle
            side = min(self.art.width(), self.art.height())
            src = QRectF((self.art.width() - side) / 2, (self.art.height() - side) / 2,
                         side, side)
            p.drawPixmap(r, self.art, src)
        else:
            p.setPen(QColor(ACCENT))
            p.setFont(font(42))
            p.drawText(r, Qt.AlignCenter, "♫")
        p.restore()

    def line(self, p, r, text, f, alpha):
        color = QColor(CHALK)
        color.setAlphaF(alpha)
        p.setPen(color)
        p.setFont(f)
        p.drawText(r, Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetricsF(f).elidedText(text, Qt.ElideRight, r.width()))

    def paint_icon(self, p, name, c):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(CHALK))

        def triangle(x, direction):
            p.drawPolygon(QPolygonF([QPointF(x - 4 * direction, c.y() - 6),
                                     QPointF(x + 5 * direction, c.y()),
                                     QPointF(x - 4 * direction, c.y() + 6)]))

        if name == "menu":
            for dx in (-6, 0, 6):
                p.drawEllipse(QPointF(c.x() + dx, c.y()), 1.7, 1.7)
        elif name == "play":
            if self.info["playing"]:
                p.drawRect(QRectF(c.x() - 5, c.y() - 7, 3.5, 14))
                p.drawRect(QRectF(c.x() + 1.5, c.y() - 7, 3.5, 14))
            else:
                triangle(c.x(), 1)
        else:
            d = 1 if name == "next" else -1
            triangle(c.x() - 2 * d, d)
            p.drawRect(QRectF(c.x() + 4 * d - 1.2, c.y() - 6, 2.4, 12))

    # ---- mouse
    def hit(self, pos):
        q = pos / self.z
        for name, r in BUTTONS.items():
            if r.contains(q) and (name == "menu" or self.info):
                return name
        if (not self.settings.get("locked")
                and q.x() > W - GRIP and q.y() > H - GRIP):
            return "grip"
        return "card"

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        kind = self.hit(e.position())
        self.press = (e.globalPosition(), kind)
        self.resizing = kind == "grip"

    def mouseMoveEvent(self, e):
        if self.resizing:
            self.zoom((e.globalPosition().x() - self.x()) / W)
            self.geo_timer.start()
            return
        if self.press:
            start, kind = self.press
            moved = (e.globalPosition() - start).manhattanLength()
            if (kind == "card" and moved > QApplication.startDragDistance()
                    and not self.settings.get("locked")):
                self.press = None
                self.windowHandle().startSystemMove()
            return
        kind = self.hit(e.position())
        self.setCursor(Qt.SizeFDiagCursor if kind == "grip" else Qt.PointingHandCursor)
        if kind != self.hover:
            self.hover = kind
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        press, self.press, self.resizing = self.press, None, False
        if not press or press[1] != self.hit(e.position()):
            return
        kind = press[1]
        if kind == "card":
            webbrowser.open(URL)
        elif kind == "menu":
            self.main_menu().exec(e.globalPosition().toPoint())
        elif kind != "grip":
            self.media.send(kind)

    def leaveEvent(self, e):
        self.hover = None
        self.update()

    def contextMenuEvent(self, e):
        self.main_menu().exec(e.globalPos())

    # ---- menu
    def main_menu(self):
        m = QMenu(self)
        self.fill_menu(m)
        return m

    def fill_menu(self, m):
        m.clear()
        m.addAction("Open YouTube Music", lambda: webbrowser.open(URL))
        if self.isVisible():
            m.addAction("Hide card", self.hide)
        else:
            m.addAction("Show card", self.show)
        m.addSeparator()
        lock = m.addAction("Lock position and size")
        lock.setCheckable(True)
        lock.setChecked(bool(self.settings.get("locked")))
        lock.toggled.connect(lambda on: self.set_option("locked", on))
        op = m.addMenu("Card opacity")
        group = QActionGroup(op)
        for name, v in (("Solid", 100), ("Slightly clear", 92), ("Half clear", 75),
                        ("Very clear", 55)):
            a = QAction(name, op, checkable=True)
            a.setChecked(self.settings.get("opacity", 92) == v)
            a.triggered.connect(lambda _=False, v=v: self.set_option("opacity", v))
            group.addAction(a)
            op.addAction(a)
        if WINDOWS:
            auto = m.addAction("Start with Windows")
            auto.setCheckable(True)
            auto.setChecked(autostart())
            auto.toggled.connect(autostart)
        m.addSeparator()
        m.addAction("Exit", QApplication.quit)

    def set_option(self, key, value):
        self.settings[key] = value
        self.settings.save()
        self.update()


# ---------------------------------------------------------------- application
def launch_command():
    """(program, arguments) - also works when packaged as an .exe."""
    if getattr(sys, "frozen", False):
        return sys.executable, []
    exe = Path(sys.executable)
    quiet = exe.with_name("pythonw.exe")
    return str(quiet if quiet.exists() else exe), [str(Path(__file__).resolve())]


def autostart(on=None):
    """Read (on=None) or change the start-with-Windows setting."""
    reg = QSettings(r"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run",
                    QSettings.NativeFormat)
    if on is None:
        return reg.contains(APP)
    if on:
        exe, args = launch_command()
        reg.setValue(APP, " ".join(f'"{a}"' for a in [exe, *args]))
    else:
        reg.remove(APP)
    reg.sync()
    return on


def restart():
    app = QApplication.instance()
    app.lock.unlock()
    exe, args = launch_command()
    QProcess.startDetached(exe, args)
    app.quit()


def app_icon():
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(BG))
    p.drawRoundedRect(2, 2, 60, 60, 12, 12)
    p.setPen(QColor(ACCENT))
    p.setFont(font(46, True))
    p.drawText(pm.rect(), Qt.AlignCenter, "♫")
    p.end()
    return QIcon(pm)


def main():
    if "--autostart" in sys.argv:       # the installer calls this once
        autostart(True)
        return 0
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())
    base = Path(os.environ.get("APPDATA") or Path.home() / ".local/share") / APP
    base.mkdir(parents=True, exist_ok=True)
    app.lock = QLockFile(str(base / "running.lock"))
    app.lock.setStaleLockTime(0)
    if not app.lock.tryLock(1500):     # already running: ask it to show itself
        call = QLocalSocket()
        call.connectToServer(APP)
        call.waitForConnected(1000)
        return 0
    media = Media()
    card = Card(Settings(base), media)
    app.aboutToQuit.connect(card.save_geometry)
    tray = QSystemTrayIcon(app.windowIcon(), app)
    tray.setToolTip(APP)
    menu = QMenu()
    menu.aboutToShow.connect(lambda: card.fill_menu(menu))
    card.fill_menu(menu)
    tray.setContextMenu(menu)
    tray.activated.connect(lambda why: card.setVisible(not card.isVisible())
                           if why == QSystemTrayIcon.Trigger else None)
    tray.show()
    QLocalServer.removeServer(APP)
    server = QLocalServer(app)
    server.newConnection.connect(
        lambda: (server.nextPendingConnection().deleteLater(), card.show()))
    server.listen(APP)
    card.show()
    media.start()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
