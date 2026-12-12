# -*- coding: utf-8 -*-
"""analyze_deps.py —— 只分析不删除：算出 PySide6 运行时真正需要的 dll/pyd 闭包，
并列出"闭包之外、可以安全删掉"的顶层文件。

用法：
    python analyze_deps.py --pkg <分享包目录>
它与 trim_pyside.py 用的是同一套判据，用来在动手删除前先看一眼。
"""
import argparse
import os
import sys
from collections import deque


def load_pefile():
    try:
        import pefile  # noqa
        return pefile
    except ImportError:
        sys.exit("缺少依赖 pefile，请先安装：pip install pefile")


SYS_DLLS = {
    "kernel32.dll", "user32.dll", "gdi32.dll", "advapi32.dll", "shell32.dll", "ole32.dll",
    "oleaut32.dll", "opengl32.dll", "dwmapi.dll", "comdlg32.dll", "comctl32.dll", "winmm.dll",
    "ws2_32.dll", "imm32.dll", "uxtheme.dll", "version.dll", "netapi32.dll", "userenv.dll",
    "d3d11.dll", "dxgi.dll", "d2d1.dll", "dwrite.dll", "secur32.dll", "crypt32.dll", "bcrypt.dll",
    "shlwapi.dll", "msvcrt.dll", "rpcrt4.dll", "setupapi.dll", "winspool.drv", "wtsapi32.dll",
    "iphlpapi.dll", "dnsapi.dll", "credui.dll", "authz.dll", "wldap32.dll", "sspicli.dll",
    "normaliz.dll", "propsys.dll", "mpr.dll", "winhttp.dll",
}

KEEP_PLUGIN_DIRS = {"generic", "iconengines", "imageformats",
                    "platforminputcontexts", "platforms", "styles"}


def main():
    pefile = load_pefile()
    here = os.path.dirname(os.path.abspath(__file__))
    default_pkg = os.path.join(os.path.dirname(here), "dist", "map_floating_tool_portable_win64")
    ap = argparse.ArgumentParser(description="分析依赖闭包")
    ap.add_argument("--pkg", default=default_pkg, help="分享包目录")
    args = ap.parse_args()

    sp = os.path.join(os.path.abspath(args.pkg), "runtime", "Lib", "site-packages")
    ps = os.path.join(sp, "PySide6")
    sh = os.path.join(sp, "shiboken6")
    if not os.path.isdir(ps):
        sys.exit("包内没找到 PySide6：%s" % ps)

    def collect(root):
        out = {}
        for dirpath, _, files in os.walk(root):
            for f in files:
                if f.lower().endswith((".dll", ".pyd")):
                    out.setdefault(f.lower(), []).append(os.path.join(dirpath, f))
        return out

    avail = {}
    avail.update(collect(ps))
    avail.update(collect(sh))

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

    def norm(x):
        if isinstance(x, (bytes, bytearray)):
            return x.decode("ascii", "ignore").lower()
        return str(x).lower()

    seen = set()
    queue = deque(entries)
    missing = {}
    while queue:
        name = queue.popleft()
        if name in seen:
            continue
        seen.add(name)
        paths = avail.get(name)
        if not paths:
            if name not in SYS_DLLS and not name.startswith(("api-ms", "ext-ms")):
                missing.setdefault(name, []).append("(未打包)")
            continue
        try:
            pe = pefile.PE(paths[0], fast_load=True)
            pe.parse_data_directories(directories=[
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
            ])
            names = [norm(e.dll) for e in getattr(pe, "DIRECTORY_ENTRY_IMPORT", [])]
            names += [norm(e.dll) for e in getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", [])]
            pe.close()
        except Exception as exc:  # noqa
            print("  解析失败:", paths[0], exc)
            continue
        for n in names:
            if n not in seen:
                queue.append(n)

    top = [(f, os.path.getsize(os.path.join(ps, f)))
           for f in os.listdir(ps)
           if os.path.isfile(os.path.join(ps, f)) and f.lower().endswith((".dll", ".pyd", ".exe"))]
    unused = sorted([(f, s) for f, s in top if f.lower() not in seen], key=lambda x: -x[1])

    print("闭包内文件数：%d" % len(seen))
    print("需要但未打包（PySide6 以外，通常是系统库）：%s" % (sorted(missing)[:20] or "无"))
    print()
    print("=== 闭包外的顶层文件（可删除候选）===")
    total = 0
    for f, s in unused:
        print("  %8.2f MB  %s" % (s / 1048576, f))
        total += s
    print("合计可删：%.2f MB" % (total / 1048576))
    return 0


if __name__ == "__main__":
    sys.exit(main())
