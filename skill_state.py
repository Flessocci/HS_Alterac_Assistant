# -*- coding: utf-8 -*-
"""行走技能操作状态机（纯逻辑，不依赖 Qt / 画面，便于离线测试）。

为什么需要它
----------
行走技能“选目标”与手牌里的指向性法术“选目标”在【画面】上无法区分：
两种状态下随从都会亮金边、英雄技能按钮的绿环都会熄灭（已用真实截图逐像素验证）。
唯一可靠的区别在操作路径——用行走技能前，必然先用鼠标点一下英雄技能按钮；
而打出手牌法术从不会点这个按钮。因此改为按“点了什么”驱动状态机。

状态
----
IDLE   未武装。点任何随从都不走；点中英雄技能按钮（且此刻绿环亮着）
       -> ARMING。
ARMING 刚点技能按钮，等待画面确认进入“选目标态（绿环灭）”。
       确认 -> ARMED；超时仍未确认（点偏 / 技能不可用）-> IDLE。
ARMED  行走中（**持续状态**）：
       · 点带金边的有效随从 -> 走一格，并【保持】行走中，可连走多格；
       · 点英雄自己         -> 取消行走，回 IDLE；
       · 点白框随从 / 技能按钮 / 手牌 / 空白 -> 无反应，保持行走中；
       · 绿环重新亮起并持续 disarm_confirm 秒 -> 技能已结束，回 IDLE。
       注意：**没有固定超时**，可以长时间挂着等，也可以一步不走。

点击对象 target 取值：'skill' | 'minion' | 'hero' | 'hand' | 'none'
"""

IDLE = "idle"
ARMING = "arming"
ARMED = "armed"


class SkillStateMachine:
    def __init__(self, confirm_window=1.0, cooldown_ms=200, max_steps=0,
                 disarm_confirm=0.6):
        self.confirm_window = confirm_window
        self.cooldown = cooldown_ms / 1000.0
        self.max_steps = max_steps
        self.disarm_confirm = disarm_confirm
        self.state = IDLE
        self.arm_time = None
        self.not_targeting_since = None
        self.last_move_time = None
        self.steps = 0                      # 本次行走已走步数（调试显示用）

    def reset(self):
        self.state = IDLE
        self.arm_time = None
        self.not_targeting_since = None
        self.steps = 0

    # ---------------- 每帧推进 ----------------
    def on_frame(self, now, targeting):
        """now 为单调时间（秒）；targeting 为画面是否处于“选目标态”（绿环灭）。"""
        if self.state == ARMING:
            if targeting:
                self.state = ARMED
                self.not_targeting_since = None
            elif self.arm_time is not None and now - self.arm_time > self.confirm_window:
                # 点了技能按钮却没在短时间内进入选目标态（点偏 / 技能不可用）
                self.reset()
        elif self.state == ARMED:
            if targeting:
                self.not_targeting_since = None
            else:
                # 绿环复亮：可能是点英雄取消、选完目标、或步数上限自动结束。
                # 需持续一小段时间才判定，避免行走动画期间的瞬时抖动导致误退。
                if self.not_targeting_since is None:
                    self.not_targeting_since = now
                elif now - self.not_targeting_since >= self.disarm_confirm:
                    self.reset()

    # ---------------- 点击 ----------------
    def on_click(self, now, target, valid_minion=False, green_on=True):
        """鼠标左键【按下】瞬间调用。

        target        点击落在哪类对象上：'skill' / 'minion' / 'hero' / 'hand' / 'none'
        valid_minion  仅当 target=='minion' 时有意义：该随从是否有金边（可选中）
        green_on      仅当 target=='skill' 时有意义：按下的那一刻技能按钮绿环是否亮着
                      （绿环灭时点技能按钮，说明正在用手牌选目标，绝不能武装）

        返回 "move" 表示本次点击应放行行走一步，否则返回 None。
        """
        if self.state == IDLE:
            if target == "skill" and green_on:
                self.state = ARMING
                self.arm_time = now
                self.not_targeting_since = None
            return None

        if self.state == ARMING:
            # 确认窗口期内的点击一律忽略，等画面确认后再说
            return None

        # ---- ARMED ----
        if target == "hero":
            self.reset()                      # 点英雄自己 = 取消行走技能
            return None
        if target != "minion":
            # 技能按钮 / 手牌 / 空白：无反应，保持行走中
            return None
        if not valid_minion:
            # 白框（不可选中）随从：无反应，保持行走中
            return None
        # 有效随从：先过冷却，再看步数上限
        if self.last_move_time is not None and now - self.last_move_time < self.cooldown:
            return None
        if self.max_steps and self.steps >= self.max_steps:
            self.reset()                      # 达到步数上限，技能自动结束
            return None
        self.steps += 1
        self.last_move_time = now
        return "move"
