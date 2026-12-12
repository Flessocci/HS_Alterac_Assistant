# -*- coding: utf-8 -*-
"""trim_pyside.py —— 按依赖闭包精简 PySide6。

程序实际只用到 QtCore / QtGui / QtWidgets 三个绑定模块，加上必需的插件目录与 shiboken6。
从这几个入口出发，用 PE 导入表逐层追出"必须保留"的闭包；闭包之外的顶层 dll/pyd/exe
以及用不到的插件目录、翻译、QML 目录一律删除。

用法：
    python trim_pyside.py --pkg <分享包目录>
    python trim_pyside.py --pkg <分享包目录> --dry-run   # 只报告可删项

注意：删完必须再跑 verify_pkg.py 做全量依赖校验。
"""
import argparse
import os
import shutil
import sys
from collections import deque

# 运行时会用到的插件目录（其余插件目录连同其依赖一起删除）
KEEP_PLUGIN_DIRS = {"generic", "iconengines", "imageformats",
                    "platforminputcontexts", "platforms", "styles"}

# 顶层额外保留：Qt 在没有可用 OpenGL 驱动时兜底加载的软件渲染库
EXTRA_KEEP = {"opengl32sw.dll"}

SYS_DLLS = {
    "kernel32.dll", "user32.dll", "gdi32.dll", "advapi32.dll", "shell32.dll", "ole32.dll",
    "oleaut32.dll", "opengl32.dll", "dwmapi.dll", "comdlg32.dll", "comctl32.dll", "winmm.dll",
    "ws2_32.dll", "imm32.dll", "uxtheme.dll", "version.dll", "netapi32.dll", "userenv.dll",
    "d3d11.dll", "d3d12.dll", "d3d9.dll", "dxgi.dll", "d2d1.dll", "dwrite.dll", "secur32.dll",
    "crypt32.dll", "bcrypt.dll", "shlwapi.dll", "msvcrt.dll", "rpcrt4.dll", "setupapi.dll",
    "winspool.drv", "wtsapi32.dll", "iphlpapi.dll", "dnsapi.dll", "credui.dll", "authz.dll",
    "wldap32.dll", "mpr.dll", "winhttp.dll", "ntdll.dll", "mscms.dll", "ncrypt.dll",
    "uiautomationcore.dll", "icuuc.dll", "icuin.dll", "icu.dll", "odbc32.dll", "mimapi64.dll",
    "sechost.dll", "powrprof.dll", "dbghelp.dll", "psapi.dll", "wininet.dll", "urlmon.dll",
    "msimg32.dll", "dcomp.dll", "dxcore.dll", "cfgmgr32.dll",
}


def load_pefile():
    try:
        import pefile  # noqa
        return pefile
    except ImportError:
        sys.exit("缺少依赖 pefile，请先安装：pip install pefile")


def scan(root):
    out = {}
    for dirpath, _, files in os.walk(root):
        for f in files:
            if f.lower().endswith((".dll", ".pyd")):
                out.setdefault(f.lower(), []).append(os.path.join(dirpath, f))
    return out


def run(pkg, dry_run=False, quiet=False):
    pefile = load_pefile()
    pkg = os.path.abspath(pkg)
    sp = os.path.join(pkg, "runtime", "Lib", "site-packages")
    ps = os.path.join(sp, "PySide6")
    sh = os.path.join(sp, "shiboken6")
    if not os.path.isdir(ps):
        sys.exit("包内没找到 PySide6：%s" % ps)

    def say(*a):
        if not quiet:
            print(*a)

    avail = {}
    avail.update(scan(ps))
    avail.update(scan(sh))

    def norm(x):
        if isinstance(x, (bytes, bytearray)):
            return x.decode("ascii", "ignore").lower()
        return str(x).lower()

    def hard_imports(path):
        pe = pefile.PE(path, fast_load=True)
        pe.parse_data_directories(directories=[
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
        ])
        r = [norm(e.dll) for e in getattr(pe, "DIRECTORY_ENTRY_IMPORT", [])]
        r += [norm(e.dll) for e in getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", [])]
        pe.close()
        return r

    # ---- 从入口出发求闭包 ----
    entries = ["qtcore.pyd", "qtgui.pyd", "qtwidgets.pyd"]
    for d in KEEP_PLUGIN_DIRS:
        for dp, _, fs in os.walk(os.path.join(ps, "plugins", d)):
            for f in fs:
                if f.lower().endswith(".dll"):
                    entries.append(f.lower())
    for dp, _, fs in os.walk(sh):
        for f in fs:
            if f.lower().endswith(".pyd"):
                entries.append(f.lower())

    closure = set()
    queue = deque(entries)
    while queue:
        name = queue.popleft()
        if name in closure:
            continue
        closure.add(name)
        paths = avail.get(name)
        if not paths:
            continue
        for d in hard_imports(paths[0]):
            if d not in closure:
                queue.append(d)
    closure |= EXTRA_KEEP
    say("保留闭包：%d 项 dll/pyd" % len(closure))

    # ---- 删除 PySide6 顶层闭包外的文件 ----
    removed = 0
    removed_files = []
    for f in sorted(os.listdir(ps)):
        p = os.path.join(ps, f)
        if not os.path.isfile(p):
            continue
        if not f.lower().endswith((".dll", ".pyd", ".exe")):
            continue
        if f.lower() in closure:
            continue
        removed += os.path.getsize(p)
        removed_files.append(f)
        if not dry_run:
            os.remove(p)

    # ---- 删除未保留的插件目录 ----
    plugins_root = os.path.join(ps, "plugins")
    if os.path.isdir(plugins_root):
        for d in sorted(set(os.listdir(plugins_root)) - KEEP_PLUGIN_DIRS):
            p = os.path.join(plugins_root, d)
            if os.path.isdir(p):
                for dp, _, fs in os.walk(p):
                    for f in fs:
                        removed += os.path.getsize(os.path.join(dp, f))
                removed_files.append("plugins/%s/" % d)
                if not dry_run:
                    shutil.rmtree(p)

    # ---- 删除用不到的子目录 ----
    for d in ("qml", "translations"):
        p = os.path.join(ps, d)
        if os.path.isdir(p):
            for dp, _, fs in os.walk(p):
                for f in fs:
                    removed += os.path.getsize(os.path.join(dp, f))
            removed_files.append("%s/" % d)
            if not dry_run:
                shutil.rmtree(p)

    say("删除条目：%d 项，释放 %.1f MB" % (len(removed_files), removed / 1048576))
    stay = [f for f in os.listdir(ps) if f.lower().endswith((".dll", ".pyd"))]
    say("保留的 PySide6 顶层 dll/pyd：%d 个" % len(stay))
    return removed


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    default_pkg = os.path.join(os.path.dirname(here), "dist", "map_floating_tool_portable_win64")
    ap = argparse.ArgumentParser(description="按闭包精简 PySide6")
    ap.add_argument("--pkg", default=default_pkg, help="分享包目录")
    ap.add_argument("--dry-run", action="store_true", help="只报告，不删除")
    args = ap.parse_args()
    run(args.pkg, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
