# -*- coding: utf-8 -*-
"""炉石传说「行走技能」识别的纯算法部分。

输入一帧画面（任意提供 px(x,y) 取像素能力的对象）+ 当前光标位置，
输出：是否处于行走技能中、光标指向哪个随从、该随从是否可选中（有金边）。

只读像素，不读游戏内存、不注入、不向游戏发送任何输入。
位置全部用归一化坐标（0..1），与分辨率、窗口大小无关，便于离线测试。
"""

import json
import math
import os

import hs_config as cfg


def is_gold(r, g, b):
    """金色/橙黄发光（较宽松，用于技能面板的金色横带）。"""
    return r > 150 and (r - b) > 55 and g > 80 and b < 185


def is_ring_gold(r, g, b):
    """严格金色（用于随从边缘金边）。

    用纯整数比较，等价于 HSV 色相约 24~55°、亮度足够、饱和度足够：
      - 白衬衫/灰框：R≈G≈B，被 R-G、G-B 下限排除；
      - 肤色：G-B 很小，被 GOLD_GM_B 排除；
      - 红色指向箭头：G 很低，被 GOLD_G_MIN 排除。
    """
    return (r >= cfg.GOLD_R_MIN and g >= cfg.GOLD_G_MIN
            and (r - g) >= cfg.GOLD_RM_G and (g - b) >= cfg.GOLD_GM_B
            and (r - b) >= cfg.GOLD_RM_B)


def is_green(r, g, b):
    """技能按钮的绿色光环。"""
    return g > r + 18 and g > b + 18 and g > 110


class Frame:
    """画面抽象：子类只需实现 width / height / px(x, y) -> (r, g, b)。"""

    width = 0
    height = 0

    def px(self, x, y):
        raise NotImplementedError


class Detector:
    """按配置判定技能状态与随从可选中性。"""

    def __init__(self, config=cfg):
        self.cfg = config
        self.minions = [dict(m) for m in config.MINIONS]
        self.skill_pos = tuple(getattr(config, "SKILL_POS", (0.57, 0.742)))
        self.hero_pos = tuple(getattr(config, "HERO_POS", (0.5016, 0.7631)))
        self.hand_zone = tuple(getattr(config, "HAND_ZONE", (0.30, 0.86, 0.68, 1.0)))
        self.load_calibration()

    # ---------- 校准存档 ----------
    def load_calibration(self):
        path = self.cfg.CALIB_FILE
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                saved = data.get("minions")
                if isinstance(saved, list) and len(saved) == len(self.minions):
                    for m, rec in zip(self.minions, saved):
                        if isinstance(rec, dict) and len(rec.get("pos", [])) == 2:
                            m["pos"] = (float(rec["pos"][0]), float(rec["pos"][1]))
                sp = data.get("skill_pos")
                if isinstance(sp, list) and len(sp) == 2:
                    self.skill_pos = (float(sp[0]), float(sp[1]))
                hp = data.get("hero_pos")
                if isinstance(hp, list) and len(hp) == 2:
                    self.hero_pos = (float(hp[0]), float(hp[1]))
                hz = data.get("hand_zone")
                if isinstance(hz, list) and len(hz) == 4:
                    self.hand_zone = tuple(float(v) for v in hz)
            except Exception:
                pass  # 存档损坏时退回默认位置

    def save_calibration(self):
        data = {
            "minions": [
                {"name": m["name"], "pos": [round(m["pos"][0], 5), round(m["pos"][1], 5)]}
                for m in self.minions
            ],
            "skill_pos": [round(self.skill_pos[0], 5), round(self.skill_pos[1], 5)],
            "hero_pos": [round(self.hero_pos[0], 5), round(self.hero_pos[1], 5)],
            "hand_zone": [round(v, 5) for v in self.hand_zone],
            "说明": "位置均为相对游戏窗口客户区的归一化坐标(0..1)；可直接编辑本文件后重启程序生效。",
        }
        with open(self.cfg.CALIB_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return self.cfg.CALIB_FILE

    def reset_calibration(self):
        self.minions = [dict(m) for m in self.cfg.MINIONS]

    # ---------- 像素采样 ----------
    def _zone_ratio(self, frame, zone, test):
        """区域内满足 test 的像素占比（0..1）。按步长抽样，兼顾速度。"""
        if zone is None:
            return 0.0
        W, H = frame.width, frame.height
        x0 = max(0, int(zone[0] * W))
        y0 = max(0, int(zone[1] * H))
        x1 = min(W, int(zone[2] * W))
        y1 = min(H, int(zone[3] * H))
        step = max(1, int(self.cfg.SAMPLE_STEP * H))
        hit = tot = 0
        for y in range(y0, y1, step):
            for x in range(x0, x1, step):
                r, g, b = frame.px(x, y)
                tot += 1
                if test(r, g, b):
                    hit += 1
        return hit / tot if tot else 0.0

    def gold_ratio_at(self, frame, cx, cy, scales=None, angles=None, thick=None):
        """以 (cx, cy) 为中心，按几个缩放比各采一圈【椭圆】，返回各圈严格金色占比列表。

        椭圆半轴取 GOLD_AX / GOLD_AY（相对客户区高度），与随从头像的竖长椭圆外形一致；
        scales 是相对基准椭圆的内外缩放比。只采头像最外缘，不进入头像内部，
        因此白衬衫、肤色与红色指向箭头都不会抬高该值。
        """
        W, H = frame.width, frame.height
        scales = scales if scales is not None else self.cfg.GOLD_SCALES
        angles = angles if angles is not None else self.cfg.GOLD_ANGLES
        thick = thick if thick is not None else self.cfg.GOLD_RING_THICK
        ax0 = self.cfg.GOLD_AX * H
        ay0 = self.cfg.GOLD_AY * H
        ratios = []
        for s in scales:
            ax, ay = ax0 * s, ay0 * s
            hit = tot = 0
            for k in range(angles):
                th = 2.0 * math.pi * k / angles
                co, si = math.cos(th), math.sin(th)
                for d in range(-thick, thick + 1):
                    x = int(round(cx * W + (ax + d) * co))
                    y = int(round(cy * H + (ay + d) * si))
                    if 0 <= x < W and 0 <= y < H:
                        r, g, b = frame.px(x, y)
                        tot += 1
                        if is_ring_gold(r, g, b):
                            hit += 1
            ratios.append(hit / tot if tot else 0.0)
        return ratios

    def gold_ratio(self, frame, cx, cy, scales=None, angles=None, thick=None):
        """几圈边缘椭圆环中最大的严格金色占比（0..1）。"""
        vals = self.gold_ratio_at(frame, cx, cy, scales, angles, thick)
        return max(vals) if vals else 0.0

    # ---------- 主判定 ----------
    def green_ratio(self, frame):
        return self._zone_ratio(frame, self.cfg.GREEN_ZONE, is_green)

    def edge_values(self, frame):
        """四个随从的边缘金边占比（百分比），越大越可能可选中。"""
        return [self.gold_ratio(frame, m["pos"][0], m["pos"][1]) * 100.0
                for m in self.minions]

    def skill_active(self, frame):
        """是否处于「行走技能」激活中：唯一判据是英雄技能按钮绿环熄灭。

        描述弹窗不常驻，不能作为判据；手牌指向性法术选目标时英雄技能按钮
        的绿环仍亮，也不会被这里判成激活。
        返回 (是否激活, 绿色像素占比)。
        """
        green = self.green_ratio(frame) * 100.0
        return green < self.cfg.GREEN_MAX, green

    def hit_minion(self, cursor, aspect):
        """光标（归一化）落在哪个随从上；不在任何随从上则返回 None。

        判定区是与头像同形的【椭圆】（半轴 CLICK_AX / CLICK_AY，相对客户区高度）。
        aspect = 客户区宽 / 高，用于把归一化坐标折算成与高度同基准的距离。
        """
        if cursor is None:
            return None
        cx, cy = cursor
        best_i = None
        best_r = None
        for i, m in enumerate(self.minions):
            mx, my = m["pos"]
            # 归一化到“单位椭圆”后的距离：<= 1 即在椭圆内
            ex = (cx - mx) * aspect / self.cfg.CLICK_AX
            ey = (cy - my) / self.cfg.CLICK_AY
            r = math.hypot(ex, ey)
            if best_r is None or r < best_r:
                best_r = r
                best_i = i
        if best_r is not None and best_r <= 1.0:
            return best_i
        return None

    def hit_skill(self, cursor, aspect):
        """光标（归一化）是否落在英雄技能按钮上。"""
        if cursor is None:
            return False
        cx, cy = cursor
        sx, sy = self.skill_pos
        d = math.hypot((cx - sx) * aspect, cy - sy)
        return d <= self.cfg.SKILL_RADIUS

    def hit_hero(self, cursor, aspect):
        """光标（归一化）是否落在英雄自己（最下方中央头像）上。"""
        if cursor is None:
            return False
        cx, cy = cursor
        hx, hy = self.hero_pos
        d = math.hypot((cx - hx) * aspect, cy - hy)
        return d <= self.cfg.HERO_RADIUS

    def hit_hand(self, cursor):
        """光标（归一化）是否落在底部手牌区。"""
        if cursor is None:
            return False
        z = self.hand_zone
        return z[0] <= cursor[0] <= z[2] and z[1] <= cursor[1] <= z[3]

    def click_target(self, cursor, aspect):
        """把一次点击归类为四类对象之一：skill / minion / hero / hand / none。

        这是操作状态机的输入：点技能按钮才可能武装，点英雄才取消，点随从才可能走。
        """
        if cursor is None:
            return "none"
        if self.hit_skill(cursor, aspect):
            return "skill"
        if self.hit_minion(cursor, aspect) is not None:
            return "minion"
        if self.hit_hero(cursor, aspect):
            return "hero"
        if self.hit_hand(cursor):
            return "hand"
        return "none"

    def target_mode(self, frame):
        """画面上是否处于“正在选择目标”（技能绿环熄灭）。

        技能态与手牌法术态都会为 True，因此只用于就绪后的保持/解除，
        不能单独放行行走。返回 (是否, 绿色占比%)。
        """
        green = self.green_ratio(frame) * 100.0
        return green < self.cfg.GREEN_MAX, green

    def analyze(self, frame, cursor=None):
        """返回画面判定结果字典（不含操作状态机的 armed，由 watch 层补充）。"""
        aspect = frame.width / frame.height if frame.height else 1.0
        targeting, green = self.target_mode(frame)
        edges = self.edge_values(frame)
        res = {
            "active": targeting,           # 画面上正在选目标（技能/法术都算）
            "targeting": targeting,
            "green_pct": round(green, 2),
            "edges": [round(v, 1) for v in edges],
            "cursor_minion": None,
            "cursor_skill": self.hit_skill(cursor, aspect),
            "cursor_hero": self.hit_hero(cursor, aspect),
            "cursor_hand": self.hit_hand(cursor),
            "target_kind": "none",
            "direction": None,
            "valid": False,
        }
        idx = self.hit_minion(cursor, aspect)
        if idx is not None:
            res["cursor_minion"] = self.minions[idx]["name"]
            if edges[idx] >= self.cfg.GOLD_RATIO_MIN:
                res["direction"] = self.minions[idx]["dir"]
                res["valid"] = True
        res["target_kind"] = self.click_target(cursor, aspect)
        return res

    # ---------- 自动校准 ----------
    def _best_pos(self, frame, base, scales, angles):
        """在 base 附近搜索边缘金边占比最大的位置。"""
        H = frame.height
        span = self.cfg.CALIB_SEARCH
        step = self.cfg.CALIB_STEP
        n = max(1, int(round(span / step)))
        best = None
        best_v = None
        for iy in range(-n, n + 1):
            for ix in range(-n, n + 1):
                cx = base[0] + ix * step * (H / frame.width)
                cy = base[1] + iy * step
                if not (0.0 < cx < 1.0 and 0.0 < cy < 1.0):
                    continue
                v = self.gold_ratio(frame, cx, cy, scales=scales, angles=angles) * 100.0
                if best_v is None or v > best_v:
                    best_v = v
                    best = (cx, cy)
        return best, (best_v or 0.0)

    def calibrate(self, frame, min_edge=None):
        """在当前帧（应处于行走技能状态）自动定位四个随从。

        返回 (成功?, 说明)。用较少的采样点做粗搜索以保证速度。
        """
        min_edge = self.cfg.CALIB_GOLD_MIN if min_edge is None else min_edge
        # 校准时只取中间一圈、降低方向数，保证搜索速度；定位后由对称约束修正
        scales = (1.0,)
        angles = 90
        found = []
        for m in self.minions:
            pos, val = self._best_pos(frame, m["pos"], scales, angles)
            found.append({"name": m["name"], "pos": pos, "val": val})
        # 只有至少 2 个位置找到明显金边，才认为校准可信（避免整帧乱搜）
        strong = [f for f in found if f["val"] >= min_edge]
        if len(strong) < 2:
            return False, "未能在画面中找到足够多的金边随从，请确认已进入行走技能且四个随从可见"
        # 用对称性约束：左右两列各取平均 x，上下两排各取平均 y
        for i, m in enumerate(self.minions):
            if found[i]["pos"] is not None:
                m["pos"] = found[i]["pos"]
        self.symmetrize()
        return True, "已定位四个随从：" + "、".join(
            "%s(%d,%d)" % (f["name"], f["pos"][0] * frame.width, f["pos"][1] * frame.height)
            for f in found
        )

    def symmetrize(self):
        """把四个位置约束成对称的 2x2（左列/右列各一个 x，上排/下排各一个 y）。"""
        xs_left = [self.minions[0]["pos"][0], self.minions[3]["pos"][0]]
        xs_right = [self.minions[1]["pos"][0], self.minions[2]["pos"][0]]
        ys_top = [self.minions[0]["pos"][1], self.minions[1]["pos"][1]]
        ys_bot = [self.minions[2]["pos"][1], self.minions[3]["pos"][1]]
        xl = sum(xs_left) / 2.0
        xr = sum(xs_right) / 2.0
        yt = sum(ys_top) / 2.0
        yb = sum(ys_bot) / 2.0
        self.minions[0]["pos"] = (xl, yt)
        self.minions[1]["pos"] = (xr, yt)
        self.minions[2]["pos"] = (xr, yb)
        self.minions[3]["pos"] = (xl, yb)
