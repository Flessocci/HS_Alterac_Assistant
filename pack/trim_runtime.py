# -*- coding: utf-8 -*-
"""trim_runtime.py —— 进阶瘦身（在 trim_pyside.py 的闭包裁剪之后执行）。

它删的是"闭包裁剪管不到、但运行绝对用不到"的东西：WebEngine 的数据文件、
程序不用的 SSL/SQLite 扩展、编译期头文件、SBOM 等。每一项删除都先做过依赖取证。

用法：
    python trim_runtime.py --pkg <分享包目录>                # 安全档（默认，约 21 MB）
    python trim_runtime.py --pkg <分享包目录> --aggressive   # 追加激进项（再省约 25 MB）
    python trim_runtime.py --pkg <分享包目录> --dry-run      # 只报告，不删除

安全档删除项与理由：
  1. PySide6/resources/icudtl.dat           10.0MB  WebEngine 专用 ICU 数据；包内无 WebEngine
                                                   模块，全包二进制里没有引用它的地方
  2. _ssl.pyd / _hashlib.pyd / libssl-3.dll / libcrypto-3.dll  7.5MB
                                                    程序无网络、无哈希需求；启动链从不加载
                                                    （被删的四个文件互相自洽，包内无其他引用者）
  3. _sqlite3.pyd / sqlite3.dll              1.8MB   程序不使用数据库
  4. python.cat                             0.6MB   代码签名目录，仅用于系统校验，不影响运行
  5. 开发用文件（PySide6/scripts、*.lib、shiboken6/include、lib）  0.8MB
  6. 未使用的 VC++ 运行库（vcamp140/vccorlib140/vcomp140）      1.0MB
                                                    ARM、WinRT、OpenMP 运行时，包内无引用

激进档追加项（慎用，环境不匹配时会启动失败）：
  7. PySide6/opengl32sw.dll                 20.7MB  软件 OpenGL 兜底。有 OpenGL 驱动的机器用不到；
                                                    无显卡驱动、虚拟机、远程桌面下删掉会起不来
  8. TUIO 触摸插件                          0.04MB  不使用触摸屏
  9. 两个 dist-info 的 sboms/                2.5MB   SBOM 物料清单，不影响运行，
                                                    仅影响再分发时的物料声明完备性
 10. 未被加载的标准库扩展（_asyncio/_decimal/_elementtree/...） 1.9MB
                                                    启动链从不加载；保留的是 _ctypes（程序用
                                                    ctypes 调 Win32 API）以及 _bz2/_lzma
                                                    （zipfile 启动时会试探导入，虽可缺省，为稳妥保留）
"""
import argparse
import glob
import os
import shutil
import sys

SAFE_GROUPS = [
    ("WebEngine 的 ICU 数据（包内无 WebEngine 模块）", [
        "runtime/Lib/site-packages/PySide6/resources/icudtl.dat",
    ]),
    ("SSL / 哈希（程序无网络与哈希需求）", [
        "runtime/_ssl.pyd",
        "runtime/_hashlib.pyd",
        "runtime/libssl-3.dll",
        "runtime/libcrypto-3.dll",
    ]),
    ("SQLite（程序不使用数据库）", [
        "runtime/_sqlite3.pyd",
        "runtime/sqlite3.dll",
    ]),
    ("代码签名目录（不影响运行）", [
        "runtime/python.cat",
    ]),
    ("开发用文件（头文件、文档、源码与导入库，运行不需要）", [
        "runtime/Lib/site-packages/PySide6/scripts",
        "runtime/Lib/site-packages/PySide6/*.lib",
        "runtime/Lib/site-packages/shiboken6/include",
        "runtime/Lib/site-packages/shiboken6/lib",
        "runtime/Lib/site-packages/shiboken6/*.lib",
        "runtime/Lib/site-packages/PySide6/doc",
        "runtime/Lib/site-packages/PySide6/include",
        "runtime/Lib/site-packages/PySide6/lib",
        "runtime/Lib/site-packages/PySide6/glue",
    ]),
    ("类型提示与绑定生成器用的文件（运行时只从 .pyd 读签名）", [
        "runtime/Lib/site-packages/PySide6/*.pyi",
        "runtime/Lib/site-packages/shiboken6/*.pyi",
        "runtime/Lib/site-packages/PySide6/typesystems",
    ]),
    ("依赖缺失、加载必然失败的插件（精简版界面库没带对应库）", [
        "runtime/Lib/site-packages/PySide6/plugins/imageformats/qpdf.dll",
        "runtime/Lib/site-packages/PySide6/plugins/platforminputcontexts/qtvirtualkeyboardplugin.dll",
    ]),
    ("未使用的 VC++ 运行库（包内无引用）", [
        "runtime/Lib/site-packages/shiboken6/vcamp140.dll",
        "runtime/Lib/site-packages/shiboken6/vccorlib140.dll",
        "runtime/Lib/site-packages/shiboken6/vcomp140.dll",
    ]),
]

AGGRO_GROUPS = [
    ("软件 OpenGL 兜底（无 OpenGL 驱动的机器会起不来）", [
        "runtime/Lib/site-packages/PySide6/opengl32sw.dll",
    ]),
    ("TUIO 触摸插件（不使用触摸屏）", [
        "runtime/Lib/site-packages/PySide6/plugins/generic/qtuiotouchplugin.dll",
    ]),
    ("SBOM 物料清单（不影响运行）", [
        "runtime/Lib/site-packages/pyside6_essentials-*.dist-info/sboms",
        "runtime/Lib/site-packages/shiboken6-*.dist-info/sboms",
    ]),
    ("QML 类型注册数据（程序不使用 QML）", [
        "runtime/Lib/site-packages/PySide6/metatypes",
    ]),
    ("用不到的图片格式插件（程序只读 PNG，转换器内置）", [
        "runtime/Lib/site-packages/PySide6/plugins/imageformats/qicns.dll",
        "runtime/Lib/site-packages/PySide6/plugins/imageformats/qpdf.dll",
        "runtime/Lib/site-packages/PySide6/plugins/imageformats/qtga.dll",
        "runtime/Lib/site-packages/PySide6/plugins/imageformats/qtiff.dll",
        "runtime/Lib/site-packages/PySide6/plugins/imageformats/qwbmp.dll",
        "runtime/Lib/site-packages/PySide6/plugins/imageformats/qwebp.dll",
    ]),
    ("未被加载的标准库扩展", [
        "runtime/_asyncio.pyd",
        "runtime/_decimal.pyd",
        "runtime/_elementtree.pyd",
        "runtime/_multiprocessing.pyd",
        "runtime/_overlapped.pyd",
        "runtime/_queue.pyd",
        "runtime/_socket.pyd",
        "runtime/_uuid.pyd",
        "runtime/_wmi.pyd",
        "runtime/_zoneinfo.pyd",
        "runtime/pyexpat.pyd",
        "runtime/select.pyd",
        "runtime/winsound.pyd",
        "runtime/unicodedata.pyd",
    ]),
]


def size_of(path):
    if os.path.isdir(path):
        return sum(os.path.getsize(os.path.join(dp, f))
                   for dp, _, fs in os.walk(path) for f in fs)
    return os.path.getsize(path)


def remove_pattern(pattern, dry_run=False):
    """删除一个路径或 glob 匹配到的东西，返回 (释放字节, 命中列表)。"""
    hits = sorted(glob.glob(pattern))
    freed = 0
    for p in hits:
        freed += size_of(p)
        if dry_run:
            continue
        if os.path.isdir(p):
            shutil.rmtree(p)
        else:
            os.remove(p)
    return freed, hits


def _short(pattern):
    return pattern.replace("runtime/Lib/site-packages/", "…/")


def run(pkg, aggressive=False, dry_run=False, quiet=False):
    """执行瘦身。返回释放的字节数。"""
    pkg = os.path.abspath(pkg)
    if not os.path.isdir(pkg):
        sys.exit("找不到分享包目录：%s" % pkg)

    groups = list(SAFE_GROUPS)
    if aggressive:
        groups += AGGRO_GROUPS

    freed_total = 0
    hits_total = 0
    stage = "安全档" if not aggressive else "安全档 + 激进档"

    if not quiet:
        print("  瘦身模式：%s%s" % (stage, "（仅报告，不删除）" if dry_run else ""))

    for group_title, patterns in groups:
        if not quiet:
            print("  · %s" % group_title)
        for pat in patterns:
            freed, hits = remove_pattern(os.path.join(pkg, pat), dry_run=dry_run)
            freed_total += freed
            hits_total += len(hits)
            if not quiet:
                if hits:
                    print("      %-58s %7.2f MB（%d 项）"
                          % (_short(pat), freed / 1048576, len(hits)))
                else:
                    print("      %-58s %7s    （不存在，跳过）" % (_short(pat), "-"))

    if not quiet:
        print("  共释放 %.2f MB（%d 项）" % (freed_total / 1048576, hits_total))
        print("  提示：删完请再跑一次 verify_pkg.py 做全量依赖校验。")
    return freed_total


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    default_pkg = os.path.join(os.path.dirname(here), "dist", "map_floating_tool_portable_win64")
    ap = argparse.ArgumentParser(description="分享包进阶瘦身")
    ap.add_argument("--pkg", default=default_pkg, help="分享包目录")
    ap.add_argument("--aggressive", action="store_true", help="追加激进项（省更多，有环境风险）")
    ap.add_argument("--dry-run", action="store_true", help="只报告，不真的删除")
    args = ap.parse_args()
    run(args.pkg, aggressive=args.aggressive, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
