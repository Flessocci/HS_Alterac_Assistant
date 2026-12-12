# -*- coding: utf-8 -*-
"""操作状态机离线逻辑测试：不依赖 Qt / 画面，验证点击序列的判定。

断言（expect）在这里的作用
--------------------------
这些断言只服务于“离线回归”：不给任何画面，只把「点击 + 帧推进」的事件序列喂给
状态机，检查返回值和状态是否符合预期。**它不参与程序运行**，改完逻辑跑一遍，
就能立刻知道有没有把既有行为改坏。

为了让断言真正覆盖你在 hs_config.py 里填的值，下面统一从配置读取冷却与步数上限
（new_sm 默认读配置），而不是写死旧数值——否则“测试全过”只说明逻辑没坏，
并不代表你填的参数被验证过。

对应「持续行走、不设超时」的语义：
  · 先用鼠标点英雄技能按钮（且此刻绿环亮）-> ARMING -> 画面进入选目标态 -> ARMED
  · ARMED 后每点一个【有金边】的随从走一格，且【保持】行走中，可连走多格
  · 点英雄自己 -> 取消行走；点白框随从 / 技能按钮 / 手牌 / 空白 -> 无反应、保持行走中
  · 绿环重新亮起并持续 disarm_confirm 秒 -> 技能已结束，回 IDLE
  · 没有固定超时：可以长时间挂着、也可以一步不走
"""

import hs_config as cfg
from skill_state import SkillStateMachine, IDLE, ARMING, ARMED


def frame(dt, targeting):
    return ("frame", dt, targeting)


def click(target, valid=False, green_on=True):
    """target: 'skill' | 'minion' | 'hero' | 'hand' | 'none'"""
    return ("click", target, valid, green_on)


def run(seq, sm):
    """按事件序列推进状态机，返回每次点击的返回值列表。"""
    t = 0.0
    out = []
    for ev in seq:
        if ev[0] == "frame":
            t += ev[1]
            sm.on_frame(t, ev[2])
        else:
            _, target, valid, green_on = ev
            out.append(sm.on_click(t, target, valid_minion=valid, green_on=green_on))
    return out


ok = True


def expect(cond, msg):
    global ok
    print(("PASS" if cond else "FAIL"), "-", msg)
    ok = ok and cond


def new_sm(max_steps=None):
    """默认直接读运行时配置（确认窗 / 冷却 / 步数上限 / 结束确认），
    使离线测试始终覆盖当前 hs_config.py 里的值。"""
    return SkillStateMachine(
        confirm_window=cfg.ARM_CONFIRM_WINDOW,
        cooldown_ms=cfg.WALK_COOLDOWN_MS,
        max_steps=cfg.MAX_WALK_STEPS if max_steps is None else max_steps,
        disarm_confirm=cfg.DISARM_CONFIRM,
    )


# 1) 正常行走且持续：点技能 -> 确认 -> 连走两格，状态保持行走中
sm = new_sm()
r = run([
    frame(0.01, False),
    click("skill", green_on=True),      # 点英雄技能按钮 -> ARMING
    frame(0.05, False),                 # 刚点下，画面还没灭
    frame(0.05, True),                  # 绿环灭，进入选目标 -> ARMED
    click("minion", valid=True),        # 第一格
    frame(0.30, True),
    click("minion", valid=True),        # 第二格（仍行走中）
], sm)
expect(sm.state == ARMED and r == [None, "move", "move"],
       "1 持续行走：武装后可连走多格，状态保持行走中")

# 2) 法术误触（核心）：没点技能按钮，直接点有效随从（手牌法术选目标），永远不走
sm = new_sm()
r = run([
    frame(0.01, True),                  # 画面在选目标（法术）
    click("minion", valid=True),
    click("minion", valid=True),
    frame(0.10, True),
    click("minion", valid=True),
], sm)
expect(sm.state == IDLE and all(x is None for x in r),
       "2 手牌法术选目标：未武装，点随从一律不走")

# 3) 点英雄自己取消行走
sm = new_sm()
r = run([
    click("skill", green_on=True),
    frame(0.10, True),                  # -> ARMED
    click("hero"),                      # 点英雄自己 -> 取消
    frame(0.30, True),
    click("minion", valid=True),        # 已取消，不走
], sm)
expect(sm.state == IDLE and r == [None, None, None],
       "3 点英雄自己取消行走：之后点随从不再走")

# 4) 白框（无金边）随从：不走也不解除；改点有效随从才走
sm = new_sm()
r = run([
    click("skill", green_on=True),
    frame(0.10, True),
    click("minion", valid=False),       # 白框随从
    frame(0.30, True),
    click("minion", valid=True),        # 有效随从
], sm)
expect(sm.state == ARMED and r == [None, None, "move"],
       "4 白框随从不走且保持行走中，点有效随从才走")

# 5) 不设超时：挂着很久仍保持行走中，随时可走
sm = new_sm()
r = run([
    click("skill", green_on=True),
    frame(0.10, True),
    frame(120.0, True),                 # 挂 2 分钟不动
    click("minion", valid=True),        # 仍能走
], sm)
expect(sm.state == ARMED and r == [None, "move"],
       "5 不设超时：长时间挂着仍保持行走中，可随时继续走")

# 6) 行走冷却：两次点击间隔不足冷却，第二次不走
sm = new_sm()
r = run([
    click("skill", green_on=True),
    frame(0.10, True),
    click("minion", valid=True),        # 第一格
    click("minion", valid=True),        # 立刻再点，未过冷却，不走
    frame(0.30, True),
    click("minion", valid=True),        # 过了冷却，走
], sm)
expect(sm.state == ARMED and r == [None, "move", None, "move"],
       "6 行走冷却：冷却窗口内的二次点击不走")

# 7) 行走中点技能按钮 / 手牌：无反应，保持行走中
sm = new_sm()
r = run([
    click("skill", green_on=True),
    frame(0.10, True),
    click("minion", valid=True),        # 走一格，保持
    frame(0.30, True),
    click("skill", green_on=False),     # 行走中点技能按钮
    click("hand"),                      # 点手牌
    frame(0.30, True),
    click("minion", valid=True),
], sm)
expect(sm.state == ARMED and r == [None, "move", None, None, "move"],
       "7 行走中点技能按钮 / 手牌无反应，保持行走中")

# 8) 绿环复亮并持续 disarm_confirm 秒 -> 技能结束，回 IDLE
sm = new_sm()
r = run([
    click("skill", green_on=True),
    frame(0.10, True),
    frame(0.10, False),                 # 绿环亮起，开始计时
    frame(0.70, False),                 # 持续超过 0.6s -> 技能结束
    click("minion", valid=True),
], sm)
expect(sm.state == IDLE and r[-1] is None,
       "8 绿环复亮持续确认后自动结束，之后点随从不再走")

# 9) 点技能后确认窗内未进入选目标态 -> 回 IDLE（点偏 / 技能不可用）
sm = new_sm()
r = run([
    click("skill", green_on=True),
    frame(0.50, False),
    frame(0.60, False),                 # 超过 1.0s 仍非选目标态
    frame(0.10, True),                  # 之后即使进入选目标也不武装
    click("minion", valid=True),
], sm)
expect(sm.state == IDLE and r[-1] is None,
       "9 点技能后未进入选目标态，确认窗超时不武装")

# 10) 绿环熄灭时点技能按钮：不武装（正在用手牌选目标）
sm = new_sm()
r = run([
    frame(0.01, True),
    click("skill", green_on=False),     # 绿环灭时点技能按钮
], sm)
expect(sm.state == IDLE and r == [None],
       "10 绿环灭时点技能按钮不武装（疑似手牌法术选目标）")

# 11) 冷却边界：按 hs_config 当前的冷却值验证（不写死旧数字）
cd = cfg.WALK_COOLDOWN_MS / 1000.0
sm = new_sm()
r = run([
    click("skill", green_on=True),
    frame(0.10, True),
    click("minion", valid=True),            # 第一格
    frame(cd * 0.6, True),                  # 间隔只到冷却的 60%，不走
    click("minion", valid=True),
    frame(cd * 0.6, True),                  # 累计超过冷却，走
    click("minion", valid=True),
], sm)
expect(sm.state == ARMED and r == [None, "move", None, "move"],
       "11 冷却边界按配置值（%.0fms）：冷却内不走、冷却后走" % cfg.WALK_COOLDOWN_MS)

# 12) 步数上限分支（代码保底逻辑，用一个小的上限验证）：走满上限后自动结束，再多点也不走
sm = new_sm(max_steps=3)
t = 0.0
sm.on_click(t, "skill", green_on=True)
t += 0.10
sm.on_frame(t, True)                        # -> ARMED
moves = []
for _ in range(3):
    t += 0.30
    moves.append(sm.on_click(t, "minion", valid_minion=True))
t += 0.30
after_cap = sm.on_click(t, "minion", valid_minion=True)   # 第 4 格：上限已到
expect(moves == ["move", "move", "move"] and after_cap is None and sm.state == IDLE,
       "12 步数上限分支（设成 3 验证）：走满上限后自动结束，第 4 格不走")

print()
print("当前配置：冷却 %.0fms，步数上限 %s" % (
    cfg.WALK_COOLDOWN_MS,
    "不限" if not cfg.MAX_WALK_STEPS else "%d 格" % cfg.MAX_WALK_STEPS))
print("ALL PASS" if ok else "SOME FAILED")
