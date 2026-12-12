# -*- coding: utf-8 -*-
"""assemble.py —— 组装免安装包。

把源码、素材、启动脚本、使用说明、README 放进包目录，并给嵌入式 Python 补上
模块搜索路径补丁（._pth 加一行 ".."）。

用法：
    python assemble.py --src <源码目录> --pkg <分享包目录>

默认：源码目录为 pack/ 的上一级，包目录为 <工程>/dist/map_floating_tool_portable_win64
"""
import argparse
import os
import shutil
import sys

SOURCES = [
    "main.py", "config.py", "hs_config.py", "hs_vision.py", "hs_watch.py",
    "skill_state.py", "mapview.py", "debug_overlay.py",
]

# 启动脚本用 GBK 写，中文 Windows 下双击才不乱码
LAUNCH_BAT = """@echo off
rem 地图悬浮窗 免安装版启动脚本
rem 双击本文件启动；包内自带 Python 与全部依赖，无需安装 Python、无需联网
cd /d "%~dp0"
start "" "%~dp0runtime\\pythonw.exe" "%~dp0main.py"
"""

DIAG_BAT = """@echo off
rem 诊断启动：保留控制台窗口，显示报错信息
cd /d "%~dp0"
echo 正在启动地图悬浮窗（保留控制台，便于查看报错并截图反馈）
echo.
"%~dp0runtime\\python.exe" "%~dp0main.py"
echo.
echo ------------------------------------------------------------
echo 程序已退出。若上方有红色/英文报错信息，请截图反馈；
echo 若一切正常但看不到窗口，请检查是否被安全软件拦截。
echo ------------------------------------------------------------
pause
"""

# README 里「运行」一节的替换（源码版是 pip 安装说明，分享版换成免安装说明）
README_OLD = """## 运行

```bash
pip install -r requirements.txt
python main.py
```

打包成 exe（可选）：

```bash
pyinstaller --noconsole --name 地图悬浮窗 --add-data "assets;assets" main.py
```
"""

README_NEW = """## 运行（免安装）

1. 把整个文件夹解压到任意位置（不要直接在压缩包里运行）。
2. 双击「启动地图悬浮窗.bat」。已内置 Python 运行环境与全部依赖，**无需安装 Python、无需联网**。
3. 若启动异常，双击「诊断启动.bat」，它保留控制台窗口显示报错信息，便于反馈。

> 本目录内的 `runtime/` 是内置的 Python 运行环境，请勿删除或单独搬移。
"""


def write_text(path, text, encoding="utf-8", newline="\n"):
    with open(path, "w", encoding=encoding, newline=newline) as fh:
        fh.write(text)


def run(src, pkg, quiet=False):
    src = os.path.abspath(src)
    pkg = os.path.abspath(pkg)
    os.makedirs(pkg, exist_ok=True)

    def say(*a):
        if not quiet:
            print(*a)

    # 1) 程序源码
    n = 0
    for f in SOURCES:
        shutil.copy2(os.path.join(src, f), os.path.join(pkg, f))
        n += 1
    say("源码已复制：%d 个" % n)

    # 2) 素材
    dst = os.path.join(pkg, "assets")
    os.makedirs(dst, exist_ok=True)
    for f in os.listdir(os.path.join(src, "assets")):
        shutil.copy2(os.path.join(src, "assets", f), os.path.join(dst, f))
    say("素材已复制：%d 个" % len(os.listdir(dst)))

    # 3) 启动脚本（GBK + CRLF：GBK 防中文乱码，CRLF 防 cmd 错切 echo 文本）
    write_text(os.path.join(pkg, "启动地图悬浮窗.bat"), LAUNCH_BAT,
               encoding="gbk", newline="\r\n")
    write_text(os.path.join(pkg, "诊断启动.bat"), DIAG_BAT,
               encoding="gbk", newline="\r\n")
    # 写完立即回读校验：编码或换行不对就当场中止，避免把坏 bat 发给使用者
    for name in ("启动地图悬浮窗.bat", "诊断启动.bat"):
        raw = open(os.path.join(pkg, name), "rb").read()
        raw.decode("gbk")  # 非 GBK 会抛 UnicodeDecodeError
        if raw.count(b"\n") != raw.count(b"\r\n"):
            raise RuntimeError("%s 含裸 LF 换行，bat 必须全部使用 CRLF" % name)
    say("启动脚本已写入（GBK + CRLF，回读校验通过）")

    # 4) 使用说明：优先用 pack/使用说明.txt 模板，其次用源码目录里的同名文件
    here = os.path.dirname(os.path.abspath(__file__))
    src_txt = os.path.join(here, "使用说明.txt")
    if not os.path.exists(src_txt):
        src_txt = os.path.join(src, "使用说明.txt")
    if os.path.exists(src_txt):
        raw = open(src_txt, encoding="utf-8-sig").read()
        write_text(os.path.join(pkg, "使用说明.txt"), raw, encoding="utf-8-sig")
        say("使用说明已写入")
    else:
        say("提示：没找到 使用说明.txt 模板，已跳过")

    # 5) README：把「运行」一节换成免安装说明
    readme = open(os.path.join(src, "README.md"), encoding="utf-8").read()
    if README_OLD in readme:
        write_text(os.path.join(pkg, "README.md"), readme.replace(README_OLD, README_NEW))
        say("README 已改写为免安装说明")
    else:
        write_text(os.path.join(pkg, "README.md"), readme)
        say("提示：README 里没找到 pip 安装段落，已原样复制")

    # 6) 嵌入式 Python 路径补丁
    # 官方嵌入式发行版的 ._pth 默认只有 python313.zip 与 "." 两行，且把 import site
    # 注释掉了；这会导致两件事：
    #   - 没有 ".."：找不到脚本所在包根目录的本机模块（报 No module named 'config'）
    #   - 没有 Lib\site-packages 且不启用 site：找不到装在那里的 PySide6
    # 这里不依赖原始清单内容，直接重写成一份确定的四行清单，任何小版本结果都一致。
    PTH_BODY = (
        "python313.zip\n"
        ".\n"
        "..\n"
        r"Lib\site-packages" + "\n"
        "\n"
        "import site\n"
    )
    patched = []
    runtime = os.path.join(pkg, "runtime")
    if os.path.isdir(runtime):
        for name in os.listdir(runtime):
            if name.endswith("._pth"):
                write_text(os.path.join(runtime, name), PTH_BODY)
                patched.append(name)
    say("路径补丁已写入 ._pth（含 . / .. / Lib\\site-packages / import site）：%s"
        % (", ".join(patched) or "(未找到 ._pth)"))
    return pkg


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    proj = os.path.dirname(here)
    ap = argparse.ArgumentParser(description="组装免安装包")
    ap.add_argument("--src", default=proj, help="源码目录（含 main.py 与 assets/）")
    ap.add_argument("--pkg", default=os.path.join(proj, "dist", "map_floating_tool_portable_win64"),
                    help="输出包目录")
    args = ap.parse_args()
    run(args.src, args.pkg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
