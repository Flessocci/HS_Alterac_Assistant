# -*- coding: utf-8 -*-
"""verify_pkg.py —— 分享包自检。

检查五件事：
  1. 关键文件是否齐全（启动脚本、运行时、界面库、程序源码、素材）
  2. 嵌入式 Python 的 ._pth 是否已补上包根目录
  3. main.py 顶部是否有模块搜索路径引导
  4. 保留下来的每个 dll/pyd/exe，其导入表依赖是否都能满足（缺一即报错）
  5. 是否都是 64 位、有无 __pycache__/.pyc 残留

用法：
    python verify_pkg.py --pkg <分享包目录>
通过时退出码为 0，有问题为 1。
"""
import argparse
import glob
import os
import sys

X64 = 0x8664

# Windows 系统库：不随包分发，运行时由系统提供
SYS_DLLS = {
    "kernel32.dll", "user32.dll", "gdi32.dll", "advapi32.dll", "shell32.dll",
    "ole32.dll", "oleaut32.dll", "opengl32.dll", "dwmapi.dll", "comdlg32.dll",
    "comctl32.dll", "winmm.dll", "ws2_32.dll", "imm32.dll", "uxtheme.dll",
    "version.dll", "netapi32.dll", "userenv.dll", "d3d11.dll", "d3d12.dll",
    "d3d9.dll", "dxgi.dll", "d2d1.dll", "dwrite.dll", "secur32.dll", "crypt32.dll",
    "bcrypt.dll", "shlwapi.dll", "msvcrt.dll", "rpcrt4.dll", "setupapi.dll",
    "winspool.drv", "wtsapi32.dll", "iphlpapi.dll", "dnsapi.dll", "credui.dll",
    "authz.dll", "wldap32.dll", "mpr.dll", "winhttp.dll", "ntdll.dll", "mscms.dll",
    "ncrypt.dll", "uiautomationcore.dll", "icuuc.dll", "icuin.dll", "icu.dll",
    "odbc32.dll", "mimapi64.dll", "sechost.dll", "powrprof.dll", "dbghelp.dll",
    "psapi.dll", "dcomp.dll", "dxcore.dll", "opengl32sw.dll", "msimg32.dll",
    "wininet.dll", "urlmon.dll", "cfgmgr32.dll", "d3dcompiler_47.dll",
    # 下面这些同样是 Windows 自带的系统组件，容易在 Qt 的导入表里出现
    "propsys.dll", "imagehlp.dll", "avrt.dll", "evr.dll", "mf.dll", "mfplat.dll",
    "mfreadwrite.dll", "mfcore.dll", "dxva2.dll", "msvcp_win.dll", "contrast.dll",
    "ntmarta.dll", "samcli.dll", "dhcpcsvc.dll", "dhcpcsvc6.dll", "mswsock.dll",
    "wintrust.dll", "cryptbase.dll", "pcwum.dll", "qwave.dll", "websocket.dll",
    "uiribbon.dll", "textinputframework.dll", "directmanipulation.dll", "wmcodecdspuuid.dll",
}

# 必须存在于包内的文件（相对包根）
REQUIRED = [
    "启动地图悬浮窗.bat",
    "诊断启动.bat",
    "使用说明.txt",
    "README.md",
    "main.py",
    "config.py",
    "hs_config.py",
    "hs_vision.py",
    "hs_watch.py",
    "skill_state.py",
    "mapview.py",
    "debug_overlay.py",
    "assets/world_map.png",
    "assets/avatar.png",
    "runtime/python.exe",
    "runtime/pythonw.exe",
    "runtime/python313.dll",
    "runtime/python313.zip",
    "runtime/Lib/site-packages/PySide6/QtCore.pyd",
    "runtime/Lib/site-packages/PySide6/QtGui.pyd",
    "runtime/Lib/site-packages/PySide6/QtWidgets.pyd",
    "runtime/Lib/site-packages/PySide6/Qt6Core.dll",
    "runtime/Lib/site-packages/shiboken6/Shiboken.pyd",
]


def load_pefile():
    try:
        import pefile  # noqa
        return pefile
    except ImportError:
        sys.exit("缺少依赖 pefile，请先安装：pip install pefile")


def scan_bins(root):
    """收集包内所有 dll/pyd/exe 的 文件名 -> 路径列表。"""
    out = {}
    for dirpath, _, files in os.walk(root):
        for f in files:
            if f.lower().endswith((".dll", ".pyd", ".exe")):
                out.setdefault(f.lower(), []).append(os.path.join(dirpath, f))
    return out


def pe_info(path, pefile, quiet=False):
    """返回 (导入的 dll 名单, 架构码)。解析失败返回 (None, None)。"""
    def norm(x):
        if isinstance(x, (bytes, bytearray)):
            return x.decode("ascii", "ignore").lower()
        return str(x).lower()

    try:
        pe = pefile.PE(path, fast_load=True)
        pe.parse_data_directories(directories=[
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
        ])
        names = [norm(e.dll) for e in getattr(pe, "DIRECTORY_ENTRY_IMPORT", [])]
        names += [norm(e.dll) for e in getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", [])]
        machine = pe.FILE_HEADER.Machine
        pe.close()
        return names, machine
    except Exception as exc:  # noqa
        if not quiet:
            print("    ! 解析失败: %s (%s)" % (path, exc))
        return None, None


def _missing_pairs(avail, pefile, quiet=False):
    """包内所有"导入未满足"的 (文件, 依赖) 对。"""
    out = set()
    for name, paths in sorted(avail.items()):
        names, _ = pe_info(paths[0], pefile, quiet=quiet)
        if not names:
            continue
        for d in names:
            if d == name:                      # 自引用（延迟导入表里可能出现）
                continue
            if d in avail or d in SYS_DLLS:
                continue
            if d.startswith(("api-ms", "ext-ms")):
                continue
            out.add((name, d))
    return out


def collect_missing(pkg, quiet=True):
    """裁剪前先跑一次，算出"本来就缺"的依赖对，作为基线。

    界面库轮子本身可能就不带某些插件的依赖（例如 Essentials 版不带 QtPdf、
    QtVirtualKeyboard 的库，却仍保留对应插件）。这些属于上游自带，不是我们删出来的。
    """
    pefile = load_pefile()
    avail = scan_bins(pkg)
    return _missing_pairs(avail, pefile, quiet=quiet)


def check_dependencies(pkg, verbose=False, baseline=()):
    """全量硬依赖校验：保留文件的每个导入都要能在包内找到或是系统库。

    baseline 为"裁剪前就存在的缺失对"集合，这些不算问题；只有裁剪后新增的才算。
    """
    pefile = load_pefile()
    avail = scan_bins(pkg)
    problems = []
    machine_bad = []
    base = set(baseline)
    for name, paths in sorted(avail.items()):
        names, machine = pe_info(paths[0], pefile)
        if machine is not None and machine != X64:
            machine_bad.append((paths[0], machine))
        if names is None:
            continue
        for d in names:
            if d == name:          # 自引用（延迟导入表里可能出现）
                continue
            if d in avail or d in SYS_DLLS:
                continue
            if d.startswith(("api-ms", "ext-ms")):
                continue
            if (name, d) in base:
                if verbose:
                    print("    · %s 需要 %s（裁剪前就缺，属上游自带）" % (name, d))
                continue
            problems.append((name, d))
            if verbose:
                print("    ! %s 需要 %s，但包内没有" % (name, d))
    return problems, machine_bad, avail


def main():
    ap = argparse.ArgumentParser(description="分享包自检")
    here = os.path.dirname(os.path.abspath(__file__))
    default_pkg = os.path.join(os.path.dirname(here), "dist", "map_floating_tool_portable_win64")
    ap.add_argument("--pkg", default=default_pkg, help="分享包目录")
    ap.add_argument("--verbose", action="store_true", help="打印全部细节")
    ap.add_argument("--baseline-from", default=None,
                    help="从未裁剪的目录算出“本来就缺”的依赖对并排除（区分上游自带与误删）")
    args = ap.parse_args()

    pkg = os.path.abspath(args.pkg)
    if not os.path.isdir(pkg):
        sys.exit("找不到分享包目录：%s" % pkg)

    ok = True
    print("自检目录：%s" % pkg)
    print()

    # ---- 1. 关键文件 ----
    print("[1/5] 关键文件")
    missing = [f for f in REQUIRED if not os.path.exists(os.path.join(pkg, f))]
    if missing:
        ok = False
        for f in missing:
            print("    ! 缺失: %s" % f)
    else:
        print("    齐全（%d 项）" % len(REQUIRED))

    # ---- 1b. 启动脚本编码与换行（GBK + CRLF，否则中文 cmd 乱码/错切命令）----
    for bat in ("启动地图悬浮窗.bat", "诊断启动.bat"):
        bp = os.path.join(pkg, bat)
        if not os.path.exists(bp):
            continue
        raw = open(bp, "rb").read()
        try:
            raw.decode("gbk")
            gbk_ok = True
        except UnicodeDecodeError:
            gbk_ok = False
        bare_lf = raw.count(b"\n") - raw.count(b"\r\n")
        if gbk_ok and bare_lf == 0:
            print("    %s：GBK + CRLF 正常" % bat)
        else:
            ok = False
            if not gbk_ok:
                print("    ! %s 不是 GBK 编码（中文会乱码）" % bat)
            if bare_lf:
                print("    ! %s 含 %d 个裸 LF 换行（cmd 会把 echo 文本错切成命令，必须用 CRLF）"
                      % (bat, bare_lf))

    # ---- 2. ._pth 路径补丁 ----
    print("[2/5] 运行时模块搜索路径")
    pth = glob.glob(os.path.join(pkg, "runtime", "*._pth"))
    if not pth:
        ok = False
        print("    ! 没找到 ._pth 文件")
    else:
        txt = open(pth[0], encoding="utf-8", errors="ignore").read()
        lines = [s.strip() for s in txt.splitlines()]
        if ".." not in lines:
            ok = False
            print("    ! ._pth 里没有 '..'（脚本所在目录不在搜索路径，会报找不到本机模块）")
        else:
            print("    ._pth 已含 '..'")
        sp = r"Lib\site-packages"
        if sp not in lines:
            ok = False
            print("    ! ._pth 里没有 'Lib\\site-packages'（会报 No module named 'PySide6'）")
        else:
            print("    ._pth 已含 'Lib\\site-packages'")
        if "import site" in lines:
            print("    'import site' 已启用")
        else:
            ok = False
            print("    ! ._pth 未启用 'import site'（site-packages 可能不生效）")

    # ---- 3. main.py 路径引导 ----
    print("[3/5] 程序入口路径引导")
    mp = os.path.join(pkg, "main.py")
    if os.path.exists(mp):
        head = open(mp, encoding="utf-8", errors="ignore").read(2000)
        if "sys.path" in head and "__file__" in head:
            print("    main.py 顶部有 sys.path 引导")
        else:
            ok = False
            print("    ! main.py 顶部缺少 sys.path 引导")
    else:
        ok = False

    # ---- 4. 依赖闭包 ----
    print("[4/5] 依赖闭包（保留文件的导入是否都满足）")
    base = ()
    if args.baseline_from:
        base = collect_missing(args.baseline_from)
        print("    基线：裁剪前就有 %d 项未满足的依赖（属上游自带，已排除）" % len(base))
    problems, machine_bad, avail = check_dependencies(pkg, verbose=args.verbose, baseline=base)
    if problems:
        ok = False
        print("    ! 缺失依赖 %d 项：" % len(problems))
        for a, b in problems[:20]:
            print("       %s 需要 %s" % (a, b))
    else:
        print("    全部满足")

    # ---- 5. 架构与残留 ----
    print("[5/5] 架构与残留")
    if machine_bad:
        ok = False
        for p, m in machine_bad[:10]:
            print("    ! 非 64 位: %s (machine=0x%x)" % (os.path.basename(p), m))
    else:
        print("    全部文件均为 64 位")
    pycache = []
    for dirpath, _, files in os.walk(pkg):
        if os.path.basename(dirpath) == "__pycache__":
            pycache.append(dirpath)
        for f in files:
            if f.endswith(".pyc"):
                pycache.append(os.path.join(dirpath, f))
    if pycache:
        ok = False
        for p in pycache[:10]:
            print("    ! 残留: %s" % p)
    else:
        print("    无 __pycache__ / .pyc 残留")

    # ---- 汇总 ----
    total_files = sum(len(fs) for _, _, fs in os.walk(pkg))
    bins = len(scan_bins(pkg))
    size = sum(os.path.getsize(os.path.join(dp, f))
               for dp, _, fs in os.walk(pkg) for f in fs)
    print()
    print("统计：文件 %d 个，dll/pyd/exe %d 个，解压后 %.1f MB"
          % (total_files, bins, size / 1048576))
    print("结果：%s" % ("通过" if ok else "存在问题，见上方标注"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
