# -*- coding: utf-8 -*-
"""核心地图视图：原像素 1:1、整体旋转 -45 度、角色居中、沿地图轴逐格移动（画面呈 45 度斜向）。

层级与切换
----------
- 世界地图（大地图）：8 组可配置偏移；在大地图上移动会持续记录
  delta = 当前坐标 − 当前偏移点，切换偏移组时角色落在「目标偏移点 + delta」上，
  使角色相对偏移点的位置关系保持不变。
- 局部地图（小地图）：共 5 张，各有编号 id、落点 offset，以及一组自动切换规则
  auto = {"at": (x, y), "target": 编号}；角色恰好停在 at 这一格时自动切换，
  target = -1 表示切回大地图并落在第 1 组偏移上（delta 归零）。

除上述自动切换外，大小地图、局部地图、偏移组均通过按键/按钮手动切换。
"""

import os
from PySide6.QtCore import Qt, QTimer, QPointF, QRectF
from PySide6.QtGui import QImage, QPixmap, QPainter, QColor, QTransform, QPolygonF
from PySide6.QtWidgets import QWidget

import config


class MapView(QWidget):
    """level="world" / "local"；local_idx 为当前局部图下标；pos 为浮点格坐标。"""

    # 按键 -> 地图格坐标增量（沿地图自身的上/下/左/右轴走格）。
    # 画面整体旋转 -45 度，因此这些“正交”走格在屏幕上呈现 45 度斜向：
    #   ↑(0,-1) 画面左上   ↓(0,+1) 画面右下   ←(-1,0) 画面左下   →(+1,0) 画面右上
    DIR = {
        Qt.Key_Up: tuple(config.MOVE_DIRS["up"]),
        Qt.Key_Right: tuple(config.MOVE_DIRS["right"]),
        Qt.Key_Down: tuple(config.MOVE_DIRS["down"]),
        Qt.Key_Left: tuple(config.MOVE_DIRS["left"]),
    }

    def __init__(self, on_coord=None, on_state=None, parent=None):
        super().__init__(parent)
        self.setMinimumSize(360, 360)

        self.avatar_pm = QPixmap(config.AVATAR_IMAGE)
        self.world_img = QImage(config.WORLD_IMAGE)

        # 加载全部局部地图
        self.local_imgs = []
        for m in config.LOCAL_MAPS:
            path = os.path.join(config.ASSETS_DIR, m["file"])
            img = QImage(path)
            if img.isNull():
                raise FileNotFoundError("无法加载局部地图：%s" % path)
            self.local_imgs.append(img)

        # 各地图尺寸（格）
        self.world_wh = (self.world_img.width() / config.CELL,
                         self.world_img.height() / config.CELL)
        self.local_wh = [(im.width() / config.CELL, im.height() / config.CELL)
                         for im in self.local_imgs]

        self.level = "world"
        self.local_idx = config.DEFAULT_LOCAL_INDEX
        self.world_slot = 0                      # 当前使用世界地图 8 组偏移中的第几组
        self.world_delta = QPointF(0.0, 0.0)     # 大地图：角色相对当前偏移点的位移
        self._suppress = None                    # 切换落点，离开前不触发自动切换
        self.pos = QPointF(*config.WORLD_START)

        self.anim = None                         # (from, to, frame)
        self.busy = False

        self.on_coord = on_coord
        self.on_state = on_state

        self.rotate = QTransform().rotate(config.ROTATION_DEG)
        self.inverse = QTransform().rotate(-config.ROTATION_DEG)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000 // 60)

        self._update_world_delta()
        self._set_suppress()

    # ---------- 当前地图信息 ----------
    def dims(self):
        if self.level == "world":
            return self.world_wh
        return self.local_wh[self.local_idx]

    def source_image(self):
        if self.level == "world":
            return self.world_img
        return self.local_imgs[self.local_idx]

    def clamp(self, p):
        gw, gh = self.dims()
        x = max(-gw / 2, min(gw / 2, p.x()))
        y = max(-gh / 2, min(gh / 2, p.y()))
        return QPointF(x, y)

    def at_border(self, target):
        c = self.clamp(target)
        return abs(c.x() - target.x()) > 1e-6 or abs(c.y() - target.y()) > 1e-6

    def cell(self):
        """当前所在格（四舍五入到整数格）。"""
        return (round(self.pos.x()), round(self.pos.y()))

    # ---------- 切换 ----------
    def goto_world_slot(self, slot):
        """切换世界地图的角色位置（1..8 组偏移），保持相对偏移点的位移不变。"""
        slot = max(0, min(len(config.WORLD_OFFSETS) - 1, slot))
        if self.level == "world":
            self._update_world_delta()           # 先记住当前相对位移
        self.world_slot = slot
        self.level = "world"
        self.anim = None
        self.busy = False
        off = config.WORLD_OFFSETS[slot]
        self.pos = self.clamp(QPointF(off[0] + self.world_delta.x(),
                                      off[1] + self.world_delta.y()))
        self._after_change()

    def back_to_world_start(self):
        """回到世界地图的起始格（对应第 1 组偏移）。"""
        self.level = "world"
        self.world_slot = 0
        self.anim = None
        self.busy = False
        self.pos = self.clamp(QPointF(*config.WORLD_START))
        self._update_world_delta()
        self._after_change()

    def enter_world_slot0(self):
        """自动切换 target=-1：回大地图、落在第 1 组偏移上，位移量归零。"""
        self.level = "world"
        self.world_slot = 0
        self.world_delta = QPointF(0.0, 0.0)
        self.anim = None
        self.busy = False
        self.pos = self.clamp(QPointF(*config.WORLD_OFFSETS[0]))
        self._after_change()

    def show_local(self, idx):
        """切到第 idx 张局部地图，并按该图自己的 offset 定位角色。"""
        idx = max(0, min(len(self.local_imgs) - 1, idx))
        self.local_idx = idx
        self.level = "local"
        self.anim = None
        self.busy = False
        off = config.LOCAL_MAPS[idx]["offset"]
        self.pos = self.clamp(QPointF(*off))
        self._after_change()

    def cycle_local(self, delta):
        """在局部地图之间循环切换（Q/E）；仅在局部层级有效。"""
        if self.level != "local":
            return
        n = len(self.local_imgs)
        self.show_local((self.local_idx + delta) % n)

    def toggle_level(self):
        """Tab：在世界地图与当前局部地图之间切换，各自按偏移定位。"""
        if self.level == "world":
            self._update_world_delta()
            self.show_local(self.local_idx)
        else:
            self.goto_world_slot(self.world_slot)

    def _after_change(self):
        self._set_suppress()
        self.update()
        self._emit_coord()
        if self.on_state:
            self.on_state(self.level, self.local_idx, self.world_slot)

    # ---------- 大地图位移量 delta ----------
    def _update_world_delta(self):
        if self.level != "world":
            return
        off = config.WORLD_OFFSETS[self.world_slot]
        self.world_delta = QPointF(self.pos.x() - off[0], self.pos.y() - off[1])

    # ---------- 自动切换 ----------
    def _index_by_id(self, map_id):
        for i, m in enumerate(config.LOCAL_MAPS):
            if m.get("id") == map_id:
                return i
        return None

    def _set_suppress(self):
        """记录切换后的落点：未离开该格前不触发自动切换，避免落地即二次触发。"""
        self._suppress = self.cell()

    def _check_auto_trigger(self):
        cur = self.cell()
        if self._suppress is not None:
            if cur != self._suppress:
                self._suppress = None        # 已离开落点，解除抑制
            else:
                return
        rule = config.LOCAL_MAPS[self.local_idx].get("auto")
        if not rule:
            return
        at = rule["at"]
        if cur == (round(at[0]), round(at[1])):
            self._do_auto(rule["target"])

    def _do_auto(self, target):
        if target == -1:
            self.enter_world_slot0()
            return
        idx = self._index_by_id(target)
        if idx is not None:
            self.show_local(idx)

    # ---------- 移动 ----------
    def step(self, key):
        if self.busy:
            return
        d = self.DIR.get(key)
        if not d:
            return
        target = QPointF(self.pos.x() + d[0], self.pos.y() + d[1])
        if self.at_border(target):
            return
        self.anim = (QPointF(self.pos), target, 0)
        self.busy = True

    def _tick(self):
        if self.anim:
            a, b, f = self.anim
            f += 1
            t = f / config.STEP_FRAMES
            if t >= 1:
                self.pos = b
                self.anim = None
                self.busy = False
                self._on_step_done()
            else:
                t = t * t * (3 - 2 * t)  # smoothstep
                self.pos = QPointF(a.x() + (b.x() - a.x()) * t,
                                   a.y() + (b.y() - a.y()) * t)
                self.anim = (a, b, f)
            self._emit_coord()
        self.update()

    def _on_step_done(self):
        """一次走格结束：更新大地图位移量；在局部地图上检查是否停在触发格。"""
        if self.level == "world":
            self._update_world_delta()
        else:
            self._check_auto_trigger()

    def _emit_coord(self):
        if self.on_coord:
            self.on_coord(self.level, self.local_idx, self.pos.x(), self.pos.y())

    # ---------- 坐标换算 ----------
    def _grid_to_pixel(self, g):
        """地图格坐标 -> 该地图图像上的像素中心（图中心为 (0,0)）。"""
        gw, gh = self.dims()
        px = (g.x() + gw / 2) * config.CELL
        py = (g.y() + gh / 2) * config.CELL
        return QPointF(px, py)

    # ---------- 绘制 ----------
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), QColor(0, 0, 0))

        cw, ch = self.width(), self.height()
        p.translate(cw / 2, ch / 2)

        src = self.source_image()
        anchor = self._grid_to_pixel(self.pos)

        p.save()
        p.setTransform(self.rotate, True)
        # 旋转后铺满屏幕：把屏幕四角反旋转取轴对齐外接包围盒（约 1.414 倍）。
        vis = self.inverse.map(QPolygonF(QRectF(-cw / 2, -ch / 2, cw, ch))).boundingRect()
        vw, vh = vis.width(), vis.height()
        full = QRectF(anchor.x() - vw / 2, anchor.y() - vh / 2, vw, vh)
        img_rect = QRectF(0, 0, src.width(), src.height())
        src_rect = full.intersected(img_rect)
        if not src_rect.isEmpty():
            dst_rect = QRectF(src_rect.x() - anchor.x(),
                              src_rect.y() - anchor.y(),
                              src_rect.width(), src_rect.height())
            p.drawImage(dst_rect, src, src_rect)
        p.restore()

        # 角色头像：固定屏幕中心，不旋转，保持原像素大小
        aw, ah = self.avatar_pm.width(), self.avatar_pm.height()
        p.drawPixmap(int(-aw / 2), int(-ah / 2), self.avatar_pm)
        p.end()
