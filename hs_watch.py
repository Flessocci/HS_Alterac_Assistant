# -*- coding: utf-8 -*-
"""炉石传说识别：平台层（窗口定位 / 截屏 / 鼠标与热键）+ 识别调度。

设计要点
--------
- 只读屏幕像素 + 只读系统鼠标/按键状态；不读取游戏内存、不注入、不向游戏发送输入。
- 游戏窗口按标题/类名查找，取其客户区矩形；识别用归一化坐标，窗口移动或改分辨率自适应。
- 走「操作状态机」：点英雄技能按钮才武装，点英雄自己取消，点金边随从才走一格；
  详见 skill_state.py —— 单看画面无法区分行走技能与手牌法术（已逐像素验证）。
- 悬浮窗与调试叠加层默认对截屏“隐形”（SetWindowDisplayAffinity），因此浮窗可以
  随意摆放而不影响识别；若系统不支持该特性，则退回“遮挡检测 + 界面提示”。
- 取帧只抓“识别真正会读到的像素”那一小块（见 client_region），对外仍自称客户区尺寸，
  于是算法层与判定结果完全不变，却省掉了整屏拷贝。抓取不可用时自动回退整屏。
"""

import math
import sys
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QImage

import hs_config as cfg
import hs_vision
from skill_state import SkillStateMachine

IS_WIN = sys.platform.startswith("win")

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    _WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
else:
    _user32 = None


# ---------------------------------------------------------------- 平台接口
def find_game_window():
    """返回 (hwnd, title, cls)；找不到返回 (None, "", "")。"""
    if not IS_WIN:
        return None, "", ""
    found = []

    def _cb(hwnd, _lparam):
        if not _user32.IsWindowVisible(hwnd):
            return True
        n = _user32.GetWindowTextLengthW(hwnd)
        title = ""
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            _user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
        cls_buf = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, cls_buf, 256)
        cls = cls_buf.value
        low = (title + " " + cls).lower()
        if ("hearthstone" in low) or ("炉石" in title) or ("unitywndclass" in low):
            found.append((hwnd, title, cls))
        return True

    _user32.EnumWindows(_WNDENUMPROC(_cb), 0)
    for hwnd, title, cls in found:
        r = _client_rect(hwnd)
        if r[2] > 200 and r[3] > 200:      # 取客户区足够大的那个
            return hwnd, title, cls
    return (found[0] if found else (None, "", ""))


def _client_rect(hwnd):
    """客户区在屏幕上的矩形 (x, y, w, h)。"""
    rc = _RECT()
    _user32.GetClientRect(hwnd, ctypes.byref(rc))
    pt = wintypes.POINT(0, 0)
    _user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return (pt.x, pt.y, rc.right - rc.left, rc.bottom - rc.top)


def cursor_pos():
    if not IS_WIN:
        return None
    pt = wintypes.POINT()
    if not _user32.GetCursorPos(ctypes.byref(pt)):
        return None
    return (pt.x, pt.y)


def key_down(vk):
    return bool(_user32.GetAsyncKeyState(vk) & 0x8000) if IS_WIN else False


def exclude_from_capture(widget, exclude=True):
    """设置 / 取消窗口对截屏、录屏“隐形”（Windows 10 2004+）。

    exclude=True  → WDA_EXCLUDEFROMCAPTURE：该窗口不出现在截图与录屏里，
                    于是悬浮窗可以随便摆放而不会污染识别取色（录屏也拍不到它）。
    exclude=False → WDA_NONE：恢复普通窗口，截图 / 录屏能正常拍到它（录教程时用）。

    两者都不影响“你自己在屏幕上看得见它”。不支持的系统返回 False，
    此时由遮挡检测兜底。可用热键 F7 在运行中随时切换。
    """
    if not IS_WIN:
        return False
    try:
        hwnd = int(widget.winId())
        WDA_NONE = 0x00000000
        WDA_EXCLUDEFROMCAPTURE = 0x00000011
        affinity = WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE
        ok = _user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), affinity)
        return bool(ok)
    except Exception:
        return False


# ---------------------------------------------------------------- 帧封装
class QImageFrame(hs_vision.Frame):
    """把一块图像（整屏或其中一小块）+ 偏移封装成 Frame。

    对外始终自称“客户区尺寸”(w, h)，px(x, y) 内部加上偏移映射到本块图像；
    ox / oy 可以为负——表示本块图像只覆盖客户区的一部分（缩区域抓取时）。
    只要区域覆盖了全部采样点，映射后取到的像素与整屏抓取逐位相同。
    落在本块图像之外的坐标返回 (0,0,0)，用于兜底（正常情况下不会发生）。
    """

    def __init__(self, img, ox, oy, w, h):
        self.data = bytes(img.constBits())
        self.stride = img.bytesPerLine()
        self.width = w
        self.height = h
        self.ox = ox
        self.oy = oy
        self.iw = img.width()
        self.ih = img.height()

    def px(self, x, y):
        lx = self.ox + x
        ly = self.oy + y
        if lx < 0 or ly < 0 or lx >= self.iw or ly >= self.ih:
            return (0, 0, 0)
        off = ly * self.stride + lx * 4
        d = self.data
        return (d[off + 2], d[off + 1], d[off])      # little-endian BGRA


def grab_screen():
    """截取整个屏幕，返回 (QImage(RGB32), origin_x, origin_y)。"""
    scr = QGuiApplication.primaryScreen()
    if scr is None:
        return None, 0, 0
    geo = scr.geometry()
    pm = scr.grabWindow(0)
    if pm.isNull():
        return None, 0, 0
    img = pm.toImage().convertToFormat(QImage.Format_RGB32)
    # 多屏时 grabWindow(0) 抓的是虚拟桌面，原点可能为负；这里按主屏几何校准
    return img, geo.x(), geo.y()


def grab_region(sx, sy, w, h):
    """只抓取屏幕上的一个矩形区域，返回 QImage(RGB32)；不可用返回 None。

    只拷贝识别真正需要的像素，避免每秒搬运整屏（1920x1009 约 8MB）。
    任何不确定的情况（多屏原点偏移、越界、抓取失败、尺寸不符）都返回 None，
    由调用方回退到整屏抓取，功能不受影响。
    """
    scr = QGuiApplication.primaryScreen()
    if scr is None:
        return None
    try:
        geo = scr.geometry()
        if geo.x() != 0 or geo.y() != 0:      # 桌面原点不在主屏左上角：交给整屏回退
            return None
        if w <= 0 or h <= 0:
            return None
        if sx < 0 or sy < 0 or sx + w > geo.width() or sy + h > geo.height():
            return None
        pm = scr.grabWindow(0, int(sx), int(sy), int(w), int(h))
        if pm.isNull():
            return None
        img = pm.toImage().convertToFormat(QImage.Format_RGB32)
        if img.width() != int(w) or img.height() != int(h):
            return None
        return img
    except Exception:
        return None


def client_region(rect, minions, config=None):
    """识别真正会读到的像素在【客户区坐标系】下的并集 + 余量：(x, y, w, h)。

    必须覆盖下列每一处，漏掉任何一处都会让对应判据恒为 0（等于“永远不识别”）：
      1) 四个随从的金边椭圆环（最外圈取 GOLD_SCALES 的最大值，再留 GOLD_RING_THICK）；
      2) 随从的点击判定椭圆 CLICK_AX / CLICK_AY（比金边更大，取两者较大值）；
      3) 自动校准时在随从中心附近的搜索范围 CALIB_SEARCH（外扩后仍要再加一个椭圆半径）；
      4) 技能按钮绿环的取色框 GREEN_ZONE。
    尺寸按客户区高换算，与算法层的归一化采样保持一致；坐标语义不变。
    """
    config = config or cfg
    if not rect or config is None:
        return None
    _cx, _cy, cw, ch = rect
    gs = max(config.GOLD_SCALES) if getattr(config, "GOLD_SCALES", None) else 1.0
    rx_h = max(config.CLICK_AX, config.GOLD_AX * gs,
               config.CALIB_SEARCH + config.GOLD_AX * gs)
    ry_h = max(config.CLICK_AY, config.GOLD_AY * gs,
               config.CALIB_SEARCH + config.GOLD_AY * gs)
    margin = getattr(config, "GRAB_REGION_MARGIN", 0.0)
    thick = getattr(config, "GOLD_RING_THICK", 0)
    rx = rx_h * ch + thick + margin * ch
    ry = ry_h * ch + thick + margin * ch
    boxes = []
    for m in minions:
        mx = m["pos"][0] * cw
        my = m["pos"][1] * ch
        boxes.append((mx - rx, my - ry, mx + rx, my + ry))
    z = config.GREEN_ZONE
    boxes.append((z[0] * cw, z[1] * ch, z[2] * cw, z[3] * ch))
    x0 = max(0, int(math.floor(min(b[0] for b in boxes))))
    y0 = max(0, int(math.floor(min(b[1] for b in boxes))))
    x1 = min(cw, int(math.ceil(max(b[2] for b in boxes))))
    y1 = min(ch, int(math.ceil(max(b[3] for b in boxes))))
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1 - x0, y1 - y0)


# ---------------------------------------------------------------- 调度器
class HsController(QObject):
    """定时扫描画面 + 检测鼠标点击，命中则发出方向信号。"""

    moved = Signal(str)                       # 参数：up/down/left/right
    status = Signal(dict)                     # 参数：状态字典，供界面显示
    debug_toggled = Signal(bool)              # F10：调试叠加层开关
    capture_requested = Signal(bool)          # F7：请求切换“对录屏隐身”状态（True=隐身）
    game_rect_changed = Signal(int, int, int, int)   # 客户区屏幕矩形 (x, y, w, h)

    def __init__(self, detector=None, parent=None):
        super().__init__(parent)
        self.detector = detector or hs_vision.Detector(cfg)
        self.enabled = True
        self.debug = False
        self.hwnd = None
        self.rect = None                 # (x, y, w, h) 客户区屏幕矩形
        self.last = None                 # 最近一次判定结果
        self.frame = None                # 最近一帧画面（校准用）
        self.last_region = None          # 最近一帧的抓取区域尺寸 (w, h)；None = 整屏抓取
        self._mouse_prev = False
        self._f7_prev = False
        self._f8_prev = False
        self._f9_prev = False
        self._f10_prev = False
        self.obstructed = False
        self.capture_excluded = False    # 悬浮窗已对截屏隐形，无需再判遮挡
        self.overlay_rect = None         # 浮窗屏幕矩形，用于点击归属判断
        self.sm = SkillStateMachine(cfg.ARM_CONFIRM_WINDOW, cfg.WALK_COOLDOWN_MS,
                                    cfg.MAX_WALK_STEPS, cfg.DISARM_CONFIRM)

        self.scan_timer = QTimer(self)
        # 常态扫描间隔：只用于刷新状态显示与“绿圈复亮兜底”的时序判定；
        # 点击判定不走它——鼠标按下那一瞬会同步重抓一帧再判（见 _poll）。
        self.scan_timer.setInterval(int(getattr(cfg, "SCAN_INTERVAL_MS", 100)))
        self.scan_timer.timeout.connect(self._scan)
        self.click_timer = QTimer(self)
        self.click_timer.setInterval(30)         # 33Hz 轮询点击/热键
        self.click_timer.timeout.connect(self._poll)
        self.scan_timer.start()
        self.click_timer.start()

    # ---------- 对外 ----------
    def set_overlay_rect(self, rect):
        self.overlay_rect = rect

    def set_capture_excluded(self, flag):
        self.capture_excluded = bool(flag)

    def set_enabled(self, on):
        self.enabled = bool(on)
        if not self.enabled:
            self.sm.reset()
        self._emit_status()

    def set_debug(self, on):
        self.debug = bool(on)
        self.debug_toggled.emit(self.debug)

    def calibrate(self):
        """按当前帧自动定位四个随从，成功则写入存档。"""
        if self.frame is None:
            return False, "尚未取到画面"
        ok, msg = self.detector.calibrate(self.frame)
        if ok:
            self.detector.save_calibration()
        return ok, msg

    # ---------- 内部 ----------
    def _find_window(self):
        hwnd, title, cls = find_game_window()
        self.hwnd = hwnd
        new = _client_rect(hwnd) if hwnd else None
        if new != self.rect:
            self.rect = new
            if new:
                self.game_rect_changed.emit(*new)

    def _grab(self):
        if self.rect is None:
            return None
        self.last_region = None
        cx, cy, cw, ch = self.rect
        reg = client_region(self.rect, self.detector.minions)
        if reg is not None:
            rx, ry, rw, rh = reg
            img = grab_region(cx + rx, cy + ry, rw, rh)
            if img is not None:
                # 本块图像从客户区 (rx, ry) 起，对外的帧尺寸仍是客户区尺寸，
                # 于是 px(x, y) 映射到局部的 (x - rx, y - ry)，偏移取 -rx / -ry。
                self.last_region = (rw, rh)
                return QImageFrame(img, -rx, -ry, cw, ch)
        # 回退：抓整屏（多屏原点偏移 / 区域抓取不可用时），行为与改造前一致
        img, gx, gy = grab_screen()
        if img is None:
            return None
        ox = cx - gx
        oy = cy - gy
        if ox < 0 or oy < 0 or ox + cw > img.width() or oy + ch > img.height():
            return None
        return QImageFrame(img, ox, oy, cw, ch)

    def _zone_rects(self):
        """识别所依赖的屏幕区域（随从圈 / 技能按钮 / 绿环 / 英雄头像）。"""
        if not self.rect:
            return []
        cx, cy, cw, ch = self.rect
        zones = []
        for m in self.detector.minions:
            px = cx + m["pos"][0] * cw
            py = cy + m["pos"][1] * ch
            rx = cfg.CLICK_AX * ch
            ry = cfg.CLICK_AY * ch
            zones.append((px - rx, py - ry, px + rx, py + ry))
        sx, sy = self.detector.skill_pos
        sr = cfg.SKILL_RADIUS * ch
        zones.append((cx + sx * cw - sr, cy + sy * ch - sr,
                      cx + sx * cw + sr, cy + sy * ch + sr))
        z = cfg.GREEN_ZONE
        zones.append((cx + z[0] * cw, cy + z[1] * ch, cx + z[2] * cw, cy + z[3] * ch))
        hx, hy = self.detector.hero_pos
        hr = cfg.HERO_RADIUS * ch
        zones.append((cx + hx * cw - hr, cy + hy * ch - hr,
                      cx + hx * cw + hr, cy + hy * ch + hr))
        return zones

    def _check_obstruct(self):
        """浮窗是否压住识别关注区。已对截屏隐形时无需再判。"""
        self.obstructed = False
        if self.capture_excluded or not self.overlay_rect or not self.rect:
            return
        ox, oy, ow, oh = self.overlay_rect
        for zx0, zy0, zx1, zy1 in self._zone_rects():
            if not (ox + ow <= zx0 or ox >= zx1 or oy + oh <= zy0 or oy >= zy1):
                self.obstructed = True
                return

    def _cursor_over_panel(self):
        """光标是否落在本程序悬浮窗上（那种点击属于操作界面，不应当成游戏点击）。"""
        if not self.overlay_rect:
            return False
        p = cursor_pos()
        if p is None:
            return False
        ox, oy, ow, oh = self.overlay_rect
        return ox <= p[0] < ox + ow and oy <= p[1] < oy + oh

    def _scan(self):
        if not self.enabled:
            return
        self._find_window()
        if self.rect is None:
            self.sm.reset()
            self.last = {"active": False, "armed": False, "no_window": True, "edges": [0, 0, 0, 0],
                         "direction": None, "valid": False, "cursor_minion": None,
                         "target_kind": "none", "steps": 0}
            self._emit_status()
            return
        frame = self._grab()
        if frame is None:
            self.sm.reset()
            self.last = {"active": False, "armed": False, "no_frame": True, "edges": [0, 0, 0, 0],
                         "direction": None, "valid": False, "cursor_minion": None,
                         "target_kind": "none", "steps": 0}
            self._emit_status()
            return
        self.frame = frame
        self._check_obstruct()
        cur = self._cursor_norm()
        res = self.detector.analyze(frame, cursor=cur)
        res["obstructed"] = self.obstructed
        # 画面被浮窗遮挡时绿环判定不可信，暂停状态机推进（避免误解除）
        if not self.obstructed:
            self.sm.on_frame(time.monotonic(), bool(res.get("targeting")))
        res["armed"] = self.sm.state == "armed"
        res["arming"] = self.sm.state == "arming"
        res["steps"] = self.sm.steps
        res["region"] = self.last_region
        self.last = res
        self._emit_status()

    def _cursor_norm(self):
        p = cursor_pos()
        if p is None or self.rect is None:
            return None
        cx, cy, cw, ch = self.rect
        nx = (p[0] - cx) / cw
        ny = (p[1] - cy) / ch
        if not (0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0):
            return None
        return (nx, ny)

    def _poll(self):
        # F7（录屏隐身切换）与识别是否启用无关，任何时候都可用
        f7 = key_down(cfg.VK_CAPTURE_TOGGLE)
        if f7 and not self._f7_prev:
            # 请求“与当前状态相反”的目标：当前对录屏隐身 → 请求恢复可录制，反之亦然。
            self.capture_requested.emit(not self.capture_excluded)
        self._f7_prev = f7
        if not self.enabled:
            return
        # 热键（上升沿）
        f8 = key_down(cfg.VK_CALIBRATE)
        if f8 and not self._f8_prev:
            ok, msg = self.calibrate()
            self.status.emit({"calibrate": (ok, msg)})
        self._f8_prev = f8
        f9 = key_down(cfg.VK_TOGGLE)
        if f9 and not self._f9_prev:
            self.set_enabled(not self.enabled)
        self._f9_prev = f9
        f10 = key_down(cfg.VK_DEBUG)
        if f10 and not self._f10_prev:
            self.set_debug(not self.debug)
        self._f10_prev = f10

        # 左键点击（按下沿）
        down = key_down(0x01)
        rising = down and not self._mouse_prev
        self._mouse_prev = down
        if rising:
            if self._cursor_over_panel():
                return                       # 点的是本程序窗口上的控件，不算游戏点击
            self._scan()                     # 点击瞬间重新取画面，避免用旧结果判定
            last = self.last or {}
            if last.get("obstructed"):
                return                       # 取色区被浮窗挡住，本次点击一律忽略
            now = time.monotonic()
            target = last.get("target_kind", "none")
            green_on = float(last.get("green_pct", 0.0)) >= cfg.GREEN_MAX
            action = self.sm.on_click(
                now,
                target,
                valid_minion=bool(last.get("valid")),
                green_on=green_on,
            )
            if action == "move" and last.get("direction"):
                self.moved.emit(last["direction"])
            self._emit_status()

    def _emit_status(self):
        self.status.emit(dict(self.last or {}))
