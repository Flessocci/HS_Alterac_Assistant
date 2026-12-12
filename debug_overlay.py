# -*- coding: utf-8 -*-
"""调试叠加层：把识别用到的判定区画在游戏画面上，供目视核对位置是否合适。

- 顶层无边框、半透明、鼠标穿透（WindowTransparentForInput），不会挡住游戏操作。
- 只有 F10 打开时才显示；默认对截屏“隐形”（SetWindowDisplayAffinity），
  不会污染识别取色。
- 显示内容：四个随从判定圈（含金边百分比与方向）、英雄头像判定圈、英雄技能按钮
  判定圈、绿环取色框、手牌区、以及当前操作状态与已走步数。
"""

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

import hs_config

C_VALID = QColor(255, 213, 74, 235)      # 金边有效
C_INVALID = QColor(150, 160, 175, 235)   # 不可选中
C_SKILL = QColor(255, 112, 67, 235)      # 技能按钮
C_HERO = QColor(79, 195, 247, 235)       # 英雄头像
C_HAND = QColor(171, 71, 188, 235)       # 手牌区
C_GREEN = QColor(76, 217, 100, 235)      # 绿环取色框


class DebugOverlay(QWidget):
    def __init__(self, parent=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.Tool | Qt.WindowTransparentForInput
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.data = {}
        self.setWindowTitle("识别调试叠加层")

    def set_data(self, data):
        self.data = dict(data or {})
        self.update()

    def _px(self, nx, ny):
        """归一化坐标 -> 本控件像素坐标。"""
        return QRectF(0, 0, self.width(), self.height()).width() * nx, \
            QRectF(0, 0, self.width(), self.height()).height() * ny

    def paintEvent(self, _e):
        d = self.data
        if not d:
            return
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        def circle(nx, ny, nr, color, label=None, pen_px=2):
            x, y = nx * w, ny * h
            r = nr * h
            p.setPen(QPen(color, pen_px))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QRectF(x - r, y - r, 2 * r, 2 * r))
            if label:
                p.setFont(QFont("Microsoft YaHei", 9))
                p.drawText(QRectF(x - r, y - r - 20, 2 * r + 80, 20),
                           Qt.AlignLeft | Qt.AlignVCenter, label)

        def ellipse(nx, ny, axr, ayr, color, label=None, pen_px=2):
            """椭圆判定区：水平/竖直半轴均以控件高度为基准，与识别用的是同一套几何。"""
            x, y = nx * w, ny * h
            rx, ry = axr * h, ayr * h
            p.setPen(QPen(color, pen_px))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QRectF(x - rx, y - ry, 2 * rx, 2 * ry))
            if label:
                p.setFont(QFont("Microsoft YaHei", 9))
                p.drawText(QRectF(x - rx, y - ry - 20, 2 * rx + 90, 20),
                           Qt.AlignLeft | Qt.AlignVCenter, label)

        edges = d.get("edges") or [0, 0, 0, 0]

        # 四个随从：与头像同形的椭圆判定区
        axr = d.get("click_ax", hs_config.CLICK_AX)
        ayr = d.get("click_ay", hs_config.CLICK_AY)
        for i, m in enumerate(d.get("minions", [])):
            val = edges[i] if i < len(edges) else 0
            ok = val >= d.get("gold_min", hs_config.GOLD_RATIO_MIN)
            ellipse(m["pos"][0], m["pos"][1], axr, ayr,
                    C_VALID if ok else C_INVALID,
                    "%s→%s 金边%.1f%%" % (m["name"], d.get("dir_name", {}).get(m["dir"], m["dir"]), val))

        # 英雄技能按钮
        sp = d.get("skill_pos")
        if sp:
            circle(sp[0], sp[1], d.get("skill_radius", 0.058), C_SKILL,
                   "技能按钮 绿环%.1f%%" % d.get("green_pct", 0.0))

        # 英雄头像（点自己=取消行走）
        hp = d.get("hero_pos")
        if hp:
            circle(hp[0], hp[1], d.get("hero_radius", 0.08), C_HERO, "英雄自己(取消)")

        # 绿环取色框
        gz = d.get("green_zone")
        if gz:
            p.setPen(QPen(C_GREEN, 2, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(gz[0] * w, gz[1] * h, (gz[2] - gz[0]) * w, (gz[3] - gz[1]) * h))

        # 手牌区
        hz = d.get("hand_zone")
        if hz:
            p.setPen(QPen(C_HAND, 2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(hz[0] * w, hz[1] * h, (hz[2] - hz[0]) * w, (hz[3] - hz[1]) * h))
            p.setFont(QFont("Microsoft YaHei", 9))
            p.drawText(QRectF(hz[0] * w + 4, hz[1] * h + 2, 200, 18),
                       Qt.AlignLeft | Qt.AlignVCenter, "手牌区")

        # 状态说明板
        lines = [
            "调试叠加层（F10 关闭）",
            "操作状态：%s" % d.get("state_text", "-"),
            "已走步数：%s" % d.get("steps", 0),
            "光标指向：%s" % d.get("target_text", "-"),
            "技能按钮绿环：%.1f%%（<%.1f%% 视为已进入选目标）" % (
                d.get("green_pct", 0.0), d.get("green_max", 5.0)),
            "金边阈值：%.1f%%" % d.get("gold_min", 4.0),
            "抓屏区域：%s" % (("%dx%d（仅识别区）" % tuple(d["region"]))
                              if d.get("region") else "整屏"),
            "录屏：%s（F7 切换）" % ("浮窗隐身" if d.get("capture_excluded") else "可被录制"),
        ]
        if d.get("obstructed"):
            lines.append("⚠ 悬浮窗压住了识别区，请移开")
        box_w, line_h = 330, 19
        box_h = line_h * len(lines) + 12
        p.setPen(QPen(QColor(255, 255, 255, 60), 1))
        p.setBrush(QColor(0, 0, 0, 175))
        p.drawRoundedRect(QRectF(10, 10, box_w, box_h), 6, 6)
        p.setPen(QColor(235, 240, 255))
        p.setFont(QFont("Microsoft YaHei", 9))
        for i, s in enumerate(lines):
            p.drawText(QRectF(20, 14 + i * line_h, box_w - 20, line_h),
                       Qt.AlignLeft | Qt.AlignVCenter, s)
        p.end()
