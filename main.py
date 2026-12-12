# -*- coding: utf-8 -*-
"""地图悬浮窗入口：无边框置顶；方向键 / 点击方向区移动，手动切换大小地图与偏移组，
并可通过识别炉石传说中的「行走技能」操作来驱动地图行走。

按键
----
方向键 ↑ ↓ ← →：沿地图上/下/左/右轴逐格移动，画面上呈 45 度斜向（地图滚动，角色居中）
Tab          ：在世界地图与当前局部地图之间切换（各自按偏移定位）
Q / E        ：上一张 / 下一张局部地图（每张按自己的 offset 定位）
1 .. 8       ：切换世界地图 8 组偏移（角色相对大地图的位置）
Esc          ：关闭
（以下为全局热键，炉石在前台时同样生效）
F7           ：切换浮窗“对录屏隐身 / 可被正常录制”（录教程时切成可录制）
F8           ：重新校准四个随从的位置
F9           ：启用 / 停用炉石识别
F10          ：调试叠加层开关（把各判定区画在游戏画面上，供目视核对）

炉石识别（操作状态机，详见 skill_state.py）
--------
点一下英雄技能按钮 -> 进入「行走中」，此后每点一个【有金边】的随从走一格，
可连续走多格；点英雄自己 -> 取消行走；点白框随从 / 技能按钮 / 手牌 / 空处 -> 无反应。
没先点过技能按钮时，点任何随从都不走——因此打出手牌法术选目标不会误触。
  左上随从=上   右上随从=右   右下随从=下   左下随从=左
程序只读屏幕像素与系统鼠标状态，不读游戏内存、不注入、不向游戏发送任何输入。
"""

import os
import sys

# 免安装包用的是嵌入式 Python：存在 ._pth 文件时，解释器只按该文件列出的目录
# 搜索模块，不会自动把「脚本所在目录」加进来，导致同目录的 config.py 等无法导入
# （表现为 ModuleNotFoundError: No module named 'config'）。
# 因此在导入任何本地模块之前，先把本文件所在目录放到搜索路径最前面。
_APP_DIR = os.path.dirname(os.path.abspath(__file__))
if _APP_DIR not in sys.path:
    sys.path.insert(0, _APP_DIR)

# 免安装包双保险：嵌入式 Python 靠 runtime/python*._pth 决定模块搜索路径。
# 旧版打包脚本只补了 ".."（找得到同目录 config.py），漏写了 Lib\site-packages，
# 于是报 ModuleNotFoundError: No module named 'PySide6'。
# 这里在导入界面库之前主动检测内置 runtime，把它的 site-packages 挂进搜索路径，
# 并预注册 PySide6 / shiboken6 的 DLL 目录；正常 pip 安装时该目录不存在，本段无害。
_SP = os.path.join(_APP_DIR, "runtime", "Lib", "site-packages")
if os.path.isdir(_SP):
    if _SP not in sys.path:
        sys.path.append(_SP)
    if os.name == "nt" and hasattr(os, "add_dll_directory"):
        for _sub in ("PySide6", "shiboken6"):
            _dll_dir = os.path.join(_SP, _sub)
            if os.path.isdir(_dll_dir):
                os.add_dll_directory(_dll_dir)

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QGridLayout, QSizeGrip, QFrame
)

import config
import hs_config
import hs_watch
from debug_overlay import DebugOverlay
from mapview import MapView

BTN_QSS = (
    "QPushButton{color:#fff;background:#3a455c;border:none;border-radius:6px;font-size:12px;}"
    "QPushButton:pressed{background:#5a6cff;}"
    "QPushButton:checked{background:#5a6cff;}"
)
CHIP_QSS = (
    "QPushButton{color:#dfe6ff;background:#333b4d;border:none;border-radius:4px;font-size:11px;}"
    "QPushButton:pressed,QPushButton:checked{background:#5a6cff;color:#fff;}"
)

DIR_TO_KEY = {
    "up": Qt.Key_Up,
    "right": Qt.Key_Right,
    "down": Qt.Key_Down,
    "left": Qt.Key_Left,
}


class HoldButton(QPushButton):
    """按下立即走一格，按住按间隔连续走。"""

    def __init__(self, text, key, view):
        super().__init__(text)
        self.key = key
        self.view = view
        self.setFixedSize(46, 38)
        self.setFocusPolicy(Qt.NoFocus)
        self.timer = QTimer(self)
        self.timer.setInterval(config.MOVE_INTERVAL_MS)
        self.timer.timeout.connect(self._step)
        self.pressed.connect(self._start)
        self.released.connect(self._stop)

    def _start(self):
        self._step()
        self.timer.start()

    def _step(self):
        self.view.step(self.key)

    def _stop(self):
        self.timer.stop()


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setWindowOpacity(config.WINDOW_OPACITY)
        self.setFocusPolicy(Qt.StrongFocus)
        self.resize(580, 780)
        self.drag_pos = None

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(4)

        # ---- 标题栏 ----
        bar = QFrame()
        bar.setStyleSheet("background:#1f2430;border-radius:6px;")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(8, 4, 8, 4)
        self.title = QLabel("")
        self.title.setStyleSheet("color:#e6e6e6;font-size:13px;")
        bl.addWidget(self.title)
        bl.addStretch(1)
        grip = QSizeGrip(self)
        grip.setFixedSize(16, 16)
        grip.setStyleSheet("background:transparent;")
        bl.addWidget(grip)
        btn_min = QPushButton("—")
        btn_min.setFixedSize(26, 22)
        btn_min.setFocusPolicy(Qt.NoFocus)
        btn_min.clicked.connect(self.showMinimized)
        btn_close = QPushButton("×")
        btn_close.setFixedSize(26, 22)
        btn_close.setFocusPolicy(Qt.NoFocus)
        btn_close.clicked.connect(QApplication.quit)
        for b in (btn_min, btn_close):
            b.setStyleSheet("color:#eee;background:#333b4d;border:none;border-radius:4px;")
            bl.addWidget(b)
        root.addWidget(bar)

        # ---- 炉石识别状态 ----
        hs_row = QFrame()
        hs_row.setStyleSheet("background:#1f2430;border-radius:6px;")
        hl = QHBoxLayout(hs_row)
        hl.setContentsMargins(8, 5, 8, 5)
        hl.setSpacing(6)
        self.hs_label = QLabel("炉石识别：准备中…")
        self.hs_label.setStyleSheet("color:#9fb0d8;font-size:11px;")
        self.hs_label.setWordWrap(True)
        hl.addWidget(self.hs_label, 1)
        self.btn_hs = QPushButton("识别 ON")
        self.btn_hs.setCheckable(True)
        self.btn_hs.setChecked(True)
        self.btn_hs.setFixedSize(64, 26)
        self.btn_hs.setFocusPolicy(Qt.NoFocus)
        self.btn_hs.setStyleSheet(CHIP_QSS)
        self.btn_hs.toggled.connect(self._on_hs_toggle)
        hl.addWidget(self.btn_hs)
        self.btn_cal = QPushButton("校准 F8")
        self.btn_cal.setFixedSize(64, 26)
        self.btn_cal.setFocusPolicy(Qt.NoFocus)
        self.btn_cal.setStyleSheet(CHIP_QSS)
        self.btn_cal.clicked.connect(self._on_calibrate)
        hl.addWidget(self.btn_cal)
        self.btn_dbg = QPushButton("调试 F10")
        self.btn_dbg.setCheckable(True)
        self.btn_dbg.setFixedSize(70, 26)
        self.btn_dbg.setFocusPolicy(Qt.NoFocus)
        self.btn_dbg.setStyleSheet(CHIP_QSS)
        self.btn_dbg.toggled.connect(self._on_debug_toggle)
        hl.addWidget(self.btn_dbg)
        # 录屏隐身开关：勾选=浮窗不出现在截图/录屏中；与热键 F7 双向同步
        self.btn_cap = QPushButton("隐身 F7")
        self.btn_cap.setCheckable(True)
        self.btn_cap.setFixedSize(70, 26)
        self.btn_cap.setFocusPolicy(Qt.NoFocus)
        self.btn_cap.setStyleSheet(CHIP_QSS)
        self.btn_cap.setToolTip("勾选＝浮窗对录屏/截图隐形；取消＝可以被正常录制")
        self.btn_cap.blockSignals(True)
        self.btn_cap.setChecked(bool(hs_config.EXCLUDE_FROM_CAPTURE))
        self.btn_cap.blockSignals(False)
        self.btn_cap.toggled.connect(self._on_capture_toggle)
        hl.addWidget(self.btn_cap)
        root.addWidget(hs_row)

        # ---- 地图视图 ----
        self.view = MapView(on_coord=self._on_coord, on_state=self._on_state)
        self.view.setStyleSheet("background:#000;border-radius:6px;")
        root.addWidget(self.view, 1)

        # ---- 方向区 + 切换按钮 ----
        pad = QFrame()
        pad.setStyleSheet("background:#1f2430;border-radius:6px;")
        gl = QGridLayout(pad)
        gl.setContentsMargins(8, 6, 8, 6)
        self.btn_up = HoldButton("↖", Qt.Key_Up, self.view)
        self.btn_right = HoldButton("↗", Qt.Key_Right, self.view)
        self.btn_left = HoldButton("↙", Qt.Key_Left, self.view)
        self.btn_down = HoldButton("↘", Qt.Key_Down, self.view)
        # 四宫格：位置对应游戏里四个随从的方位（左上=上、右上=右、右下=下、左下=左）；
        # 箭头图形跟随地图的 -45° 旋转，指的就是按下后角色在画面上实际的斜向。
        gl.addWidget(self.btn_up, 0, 0)
        gl.addWidget(self.btn_right, 0, 1)
        gl.addWidget(self.btn_left, 1, 0)
        gl.addWidget(self.btn_down, 1, 1)
        for b in (self.btn_up, self.btn_left, self.btn_down, self.btn_right):
            b.setStyleSheet(
                "QPushButton{color:#fff;background:#3a455c;font-size:15px;border-radius:6px;}"
                "QPushButton:pressed{background:#5a6cff;}")

        func = QVBoxLayout()
        func.setSpacing(4)
        self.btn_tab = QPushButton("切换大/小(Tab)")
        self.btn_prev = QPushButton("◀ 局部(Q)")
        self.btn_next = QPushButton("局部(E) ▶")
        self.btn_home = QPushButton("回世界起点")
        self.btn_tab.setFocusPolicy(Qt.NoFocus)
        self.btn_prev.setFocusPolicy(Qt.NoFocus)
        self.btn_next.setFocusPolicy(Qt.NoFocus)
        self.btn_home.setFocusPolicy(Qt.NoFocus)
        self.btn_tab.clicked.connect(self.view.toggle_level)
        self.btn_prev.clicked.connect(lambda: self.view.cycle_local(-1))
        self.btn_next.clicked.connect(lambda: self.view.cycle_local(1))
        self.btn_home.clicked.connect(self.view.back_to_world_start)
        for b in (self.btn_tab, self.btn_prev, self.btn_next, self.btn_home):
            b.setStyleSheet(BTN_QSS)
            b.setFixedHeight(26)
            func.addWidget(b)
        gl.addLayout(func, 0, 2, 2, 1)
        root.addWidget(pad)

        # ---- 世界地图 8 组偏移（数字键 1..8）----
        world_row = QFrame()
        world_row.setStyleSheet("background:#1f2430;border-radius:6px;")
        wl = QHBoxLayout(world_row)
        wl.setContentsMargins(8, 5, 8, 5)
        wl.setSpacing(4)
        cap = QLabel("大地图位置")
        cap.setStyleSheet("color:#9fb0d8;font-size:11px;")
        wl.addWidget(cap)
        self.world_btns = []
        for i in range(len(config.WORLD_OFFSETS)):
            b = QPushButton(str(i + 1))
            b.setFixedSize(30, 26)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=i: self.view.goto_world_slot(k))
            b.setStyleSheet(CHIP_QSS)
            self.world_btns.append(b)
            wl.addWidget(b)
        root.addWidget(world_row)

        # ---- 5 张局部地图（Q/E 也可切换）----
        local_row = QFrame()
        local_row.setStyleSheet("background:#1f2430;border-radius:6px;")
        ll = QHBoxLayout(local_row)
        ll.setContentsMargins(8, 5, 8, 5)
        ll.setSpacing(4)
        cap2 = QLabel("局部地图")
        cap2.setStyleSheet("color:#9fb0d8;font-size:11px;")
        ll.addWidget(cap2)
        self.local_btns = []
        for i, m in enumerate(config.LOCAL_MAPS):
            b = QPushButton(m["name"])
            b.setFixedHeight(26)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=i: self.view.show_local(k))
            b.setStyleSheet(CHIP_QSS)
            self.local_btns.append(b)
            ll.addWidget(b)
        root.addWidget(local_row)

        self._refresh_highlight()
        self._refresh_title()

        # ---- 炉石识别调度 ----
        self.hs = hs_watch.HsController()
        self.hs.moved.connect(self._on_hs_move)
        self.hs.status.connect(self._on_hs_status)
        self.hs.debug_toggled.connect(self._on_debug_toggled)
        self.hs.capture_requested.connect(self._on_capture_requested)
        self.hs.game_rect_changed.connect(self._on_game_rect)
        self.dbg = DebugOverlay()
        self._game_rect = None
        self._exclude_mode = bool(hs_config.EXCLUDE_FROM_CAPTURE)  # 用户选定的录屏隐身模式
        self._excluded = False            # 本窗口当前是否真的已对截屏隐形
        self._sync_overlay()

    # ---------- 地图回调 ----------
    def _on_coord(self, level, local_idx, x, y):
        self._refresh_title()

    def _on_state(self, level, local_idx, world_slot):
        self._refresh_highlight()
        self._refresh_title()

    def _refresh_title(self):
        cap = "录屏隐身" if getattr(self, "_exclude_mode",
                                   hs_config.EXCLUDE_FROM_CAPTURE) else "可被录制"
        if self.view.level == "world":
            d = self.view.world_delta
            text = "世界地图｜位置组%d  Δ(%+d,%+d)｜(%d, %d)" % (
                self.view.world_slot + 1, round(d.x()), round(d.y()),
                round(self.view.pos.x()), round(self.view.pos.y()))
        else:
            m = config.LOCAL_MAPS[self.view.local_idx]
            text = "%s（编号%d）｜(%d, %d)" % (
                m["name"], m.get("id", self.view.local_idx + 1),
                round(self.view.pos.x()), round(self.view.pos.y()))
        self.title.setText(text + "｜" + cap)

    def _refresh_highlight(self):
        for i, b in enumerate(self.world_btns):
            b.setChecked(self.view.level == "world" and i == self.view.world_slot)
        for i, b in enumerate(self.local_btns):
            b.setChecked(self.view.level == "local" and i == self.view.local_idx)

    # ---------- 炉石识别 ----------
    def _on_hs_move(self, direction):
        key = DIR_TO_KEY.get(direction)
        if key is not None:
            self.view.step(key)

    def _on_hs_toggle(self, on):
        self.hs.set_enabled(on)
        self.btn_hs.setText("识别 ON" if on else "识别 OFF")

    def _on_calibrate(self):
        ok, msg = self.hs.calibrate()
        self._show_calib(ok, msg)

    def _show_calib(self, ok, msg):
        self.hs_label.setText(("校准成功：" if ok else "校准失败：") + msg)
        self.hs_label.setStyleSheet(
            "color:%s;font-size:11px;" % ("#7ee787" if ok else "#ff9c9c"))

    def _on_hs_status(self, st):
        st = st or {}
        if st.get("calibrate"):
            ok, msg = st["calibrate"]
            self._show_calib(ok, msg)
            return
        self._update_debug(st)
        if not self.hs.enabled:
            self.hs_label.setText("炉石识别：已停用（点按钮或按 F9 启用）")
            self.hs_label.setStyleSheet("color:#9fb0d8;font-size:11px;")
            return
        if st.get("no_window"):
            self.hs_label.setText("炉石识别：未找到炉石窗口（需窗口化或无边框窗口运行）")
            self.hs_label.setStyleSheet("color:#9fb0d8;font-size:11px;")
            return
        if st.get("no_frame"):
            self.hs_label.setText("炉石识别：暂时无法读取画面")
            self.hs_label.setStyleSheet("color:#9fb0d8;font-size:11px;")
            return
        if st.get("obstructed"):
            self.hs_label.setText("⚠ 浮窗挡住了识别区域，请把本窗口拖到屏幕角落")
            self.hs_label.setStyleSheet("color:#ffb454;font-size:11px;")
            return
        targeting = st.get("targeting")
        armed = st.get("armed")
        arming = st.get("arming")
        steps = st.get("steps", 0)
        arrow = {"up": "↑上", "down": "↓下", "left": "←左", "right": "→右"}
        edges = st.get("edges") or [0, 0, 0, 0]
        names = ["左上", "右上", "右下", "左下"]
        edge_txt = "  ".join("%s%.0f%%" % (n, v) for n, v in zip(names, edges))
        if not armed:
            if arming:
                tip = "已点技能，确认中…"
                color = "#ffd479"
            elif targeting:
                # 画面在选目标，却没经过“点英雄技能按钮”——典型是手牌法术选目标
                tip = "选目标中但未行走武装（疑似手牌法术）→ 不走"
                color = "#ffb454"
            else:
                tip = "未行走（先点一下英雄技能按钮）"
                color = "#9fb0d8"
            self.hs_label.setText("炉石识别：%s｜金边: %s" % (tip, edge_txt))
            self.hs_label.setStyleSheet("color:%s;font-size:11px;" % color)
            return
        head = "行走中（已走%d步）" % steps
        if st.get("valid"):
            txt = "%s｜指向 %s %s（点则走一格，可连走）" % (
                head, st.get("cursor_minion"), arrow.get(st.get("direction"), ""))
            self.hs_label.setStyleSheet("color:#7ee787;font-size:11px;")
        else:
            txt = "%s｜指向 %s（无金边/非随从，不走；点英雄自己取消）" % (
                head, st.get("cursor_minion") or self._target_text(st))
            self.hs_label.setStyleSheet("color:#9fb0d8;font-size:11px;")
        self.hs_label.setText(txt + "｜金边: " + edge_txt)

    @staticmethod
    def _target_text(st):
        return {"skill": "技能按钮", "hero": "英雄自己", "hand": "手牌"}.get(
            st.get("target_kind"), "空处")

    # ---------- 录屏隐身（热键 F7 / 面板按钮）----------
    def _on_capture_requested(self, want_exclude):
        """全局热键 F7 请求切换：与当前状态相反的“对录屏隐身”状态。"""
        self._apply_capture_exclude(want_exclude)

    def _on_capture_toggle(self, on):
        """面板「隐身 F7」按钮：勾选 = 对录屏隐身。"""
        self._apply_capture_exclude(on)

    def _apply_capture_exclude(self, exclude):
        """把“对录屏隐身 / 可被录制”同时应用到主浮窗与调试叠加层。

        隐身（True）：录屏、截图都拍不到浮窗，也就不必担心它压住识别区；
        可录制（False）：浮窗正常出现在录屏里，代价是压住识别区会被遮挡检测拦下。
        """
        self._exclude_mode = bool(exclude)
        ok = hs_watch.exclude_from_capture(self, self._exclude_mode)
        if self.dbg.isVisible():
            hs_watch.exclude_from_capture(self.dbg, self._exclude_mode)
        self._excluded = bool(ok and self._exclude_mode)
        self.hs.set_capture_excluded(self._excluded)   # 通知识别层：隐身时不必再判遮挡
        if self.btn_cap.isChecked() != self._exclude_mode:
            self.btn_cap.blockSignals(True)
            self.btn_cap.setChecked(self._exclude_mode)
            self.btn_cap.blockSignals(False)
        self._refresh_title()

    # ---------- 调试叠加层 ----------
    def _on_debug_toggle(self, on):
        self.hs.set_debug(on)

    def _on_debug_toggled(self, on):
        # 全局热键 F10 与面板按钮保持同步（避免互相触发）
        if self.btn_dbg.isChecked() != on:
            self.btn_dbg.blockSignals(True)
            self.btn_dbg.setChecked(on)
            self.btn_dbg.blockSignals(False)
        if on:
            if self._game_rect:
                self.dbg.setGeometry(*self._game_rect)
            hs_watch.exclude_from_capture(self.dbg, self._exclude_mode)
            self.dbg.show()
        else:
            self.dbg.hide()

    def _on_game_rect(self, x, y, w, h):
        self._game_rect = (x, y, w, h)
        if self.btn_dbg.isChecked():
            self.dbg.setGeometry(x, y, w, h)

    def _update_debug(self, st):
        if not self.btn_dbg.isChecked():
            return
        st = st or {}
        state_text = {"armed": "行走中（可连走）", "arming": "确认中",
                      "idle": "未武装"}.get(
            "armed" if st.get("armed") else ("arming" if st.get("arming") else "idle"), "-")
        tip = st.get("cursor_minion")
        if tip:
            tip = "%s（金边 %.1f%%，%s）" % (
                tip, self._edge_of(st, tip),
                "有效" if st.get("valid") else "无效")
        else:
            tip = self._target_text(st)
        self.dbg.set_data({
            "minions": self.hs.detector.minions,
            "edges": st.get("edges") or [0, 0, 0, 0],
            "dir_name": {"up": "上", "down": "下", "left": "左", "right": "右"},
            "click_ax": hs_config.CLICK_AX,
            "click_ay": hs_config.CLICK_AY,
            "skill_pos": self.hs.detector.skill_pos,
            "skill_radius": hs_config.SKILL_RADIUS,
            "green_zone": hs_config.GREEN_ZONE,
            "hero_pos": self.hs.detector.hero_pos,
            "hero_radius": hs_config.HERO_RADIUS,
            "hand_zone": self.hs.detector.hand_zone,
            "gold_min": hs_config.GOLD_RATIO_MIN,
            "green_max": hs_config.GREEN_MAX,
            "green_pct": st.get("green_pct", 0.0),
            "state_text": state_text,
            "steps": st.get("steps", 0),
            "target_text": tip,
            "obstructed": st.get("obstructed", False),
            "capture_excluded": getattr(self, "_exclude_mode", False),
            "region": st.get("region"),
        })

    def _edge_of(self, st, name):
        names = ["左上", "右上", "右下", "左下"]
        edges = st.get("edges") or []
        for i, n in enumerate(names):
            if n == name and i < len(edges):
                return edges[i]
        return 0.0

    def _sync_overlay(self):
        g = self.frameGeometry()
        self.hs.set_overlay_rect((g.x(), g.y(), g.width(), g.height()))

    def showEvent(self, e):
        super().showEvent(e)
        if self._exclude_mode and not self._excluded:
            # 让悬浮窗不出现在截屏/录屏里，于是它压住游戏画面也不会影响识别取色
            self._excluded = hs_watch.exclude_from_capture(self, True)
            self.hs.set_capture_excluded(self._excluded)

    def moveEvent(self, e):
        super().moveEvent(e)
        self._sync_overlay()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._sync_overlay()

    # ---------- 键盘 ----------
    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right):
            self.view.step(k)
        elif k == Qt.Key_Tab:
            self.view.toggle_level()
        elif k == Qt.Key_Q:
            self.view.cycle_local(-1)
        elif k == Qt.Key_E:
            self.view.cycle_local(1)
        elif Qt.Key_1 <= k <= Qt.Key_8:
            self.view.goto_world_slot(k - Qt.Key_1)
        elif k == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(e)

    # ---------- 拖动窗口（点标题栏）----------
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.position().y() < 40:
            self.drag_pos = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self.drag_pos is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self.drag_pos)

    def mouseReleaseEvent(self, e):
        self.drag_pos = None


def main():
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
