# -*- coding: utf-8 -*-
"""make_portable.py —— 一键打包免安装分享版（Windows / Linux 均可运行）。

它做的事：
    1. 准备材料：Windows 嵌入式 Python + PySide6 的 Windows 轮子
    2. 组装运行时：解压嵌入式 Python 到 runtime/，解压轮子到 runtime/Lib/site-packages/
    3. 组装包体：源码、素材、启动脚本、使用说明、README、路径补丁
    4. 裁剪界面库：按依赖闭包删掉用不到的部分
    5. 进阶瘦身：删掉 WebEngine 数据、不用的 SSL/SQLite 扩展等（默认安全档）
    6. 出厂自检：关键文件、路径补丁、依赖闭包、架构、残留
    7. 打成压缩包

用法（在最省事的场景下，一条命令就够）：
    python make_portable.py                     # 自动下载材料，输出到 dist/
    python make_portable.py --aggressive        # 额外删软件 OpenGL 兜底等（省更多，有环境风险）
    python make_portable.py --reuse-runtime <目录>   # 复用现成 runtime，只重打包（改源码后最常用）
    python make_portable.py --embed <zip> --wheels <目录>   # 用手头已有材料，不联网

若机器上没装 pefile，脚本会尝试自动安装；装不上会给出提示。
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile

# ---- 版本常量（改这里即可换版本）----
PY_VER = "3.13.16"            # Windows 嵌入式 Python 版本
PS_VER = "6.12.1"             # PySide6-Essentials / shiboken6 版本
EMBED_URL = ("https://www.python.org/ftp/python/%s/python-%s-embed-amd64.zip"
             % (PY_VER, PY_VER))

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import assemble          # noqa: E402
import trim_pyside       # noqa: E402
import trim_runtime      # noqa: E402
import verify_pkg        # noqa: E402


def title(msg):
    print()
    print("=" * 62)
    print(msg)
    print("=" * 62)


def ensure_pefile():
    try:
        import pefile  # noqa
        return
    except ImportError:
        pass
    print("正在安装打包所需的小依赖 pefile …")
    rc = subprocess.call([sys.executable, "-m", "pip", "install", "pefile"])
    try:
        import pefile  # noqa
    except ImportError:
        sys.exit("pefile 安装失败，请手动执行：pip install pefile")


def download(url, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    print("  下载 %s" % url)
    with urllib.request.urlopen(url, timeout=60) as resp, open(dest, "wb") as fh:
        total = int(resp.headers.get("Content-Length") or 0)
        got = 0
        while True:
            chunk = resp.read(262144)
            if not chunk:
                break
            fh.write(chunk)
            got += len(chunk)
            if total:
                print("\r    %.1f / %.1f MB" % (got / 1048576, total / 1048576), end="")
        print()
    return dest


def fetch_wheels(wheels_dir):
    os.makedirs(wheels_dir, exist_ok=True)
    existing = [f for f in os.listdir(wheels_dir)
                if f.lower().endswith(".whl")
                and ("shiboken6" in f.lower() or "pyside6_essentials" in f.lower())]
    if len(existing) >= 2:
        print("  轮子已存在，跳过下载：%s" % ", ".join(existing))
        return wheels_dir
    cmd = [sys.executable, "-m", "pip", "download",
           "PySide6-Essentials==%s" % PS_VER, "shiboken6==%s" % PS_VER,
           "--only-binary=:all:", "--no-deps",
           "--platform", "win_amd64", "--python-version", "3.13", "--implementation", "cp",
           "-d", wheels_dir]
    print("  执行：%s" % " ".join(cmd))
    rc = subprocess.call(cmd)
    if rc != 0:
        sys.exit("轮子下载失败。可手动下载 PySide6-Essentials 与 shiboken6 的\n"
                 "win_amd64 轮子，放进 %s 后重跑，或用 --wheels 指定目录。" % wheels_dir)
    return wheels_dir


def unzip(src, dst):
    with zipfile.ZipFile(src) as z:
        z.extractall(dst)


def build_runtime(pkg, embed_zip, wheels_dir):
    """把嵌入式 Python 与轮子铺进 pkg/runtime。"""
    runtime = os.path.join(pkg, "runtime")
    sp = os.path.join(runtime, "Lib", "site-packages")
    os.makedirs(sp, exist_ok=True)

    print("  解压嵌入式 Python → runtime/")
    unzip(embed_zip, runtime)

    whls = sorted(glob.glob(os.path.join(wheels_dir, "*.whl")))
    ps = [w for w in whls if "pyside6_essentials" in os.path.basename(w).lower()]
    sh = [w for w in whls if "shiboken6" in os.path.basename(w).lower()]
    if not ps or not sh:
        sys.exit("轮子目录里没同时找到 PySide6-Essentials 与 shiboken6：%s" % wheels_dir)
    for w in (ps[0], sh[0]):
        print("  解压轮子 → site-packages/ ：%s" % os.path.basename(w))
        unzip(w, sp)
    return runtime


def make_zip(pkg, zip_path):
    os.makedirs(os.path.dirname(zip_path), exist_ok=True)
    if os.path.exists(zip_path):
        os.remove(zip_path)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for dp, _, fs in os.walk(pkg):
            for f in fs:
                full = os.path.join(dp, f)
                rel = os.path.relpath(full, os.path.dirname(pkg))
                z.write(full, rel)
    return zip_path


def main():
    proj = os.path.dirname(HERE)
    ap = argparse.ArgumentParser(description="一键打包免安装分享版")
    ap.add_argument("--src", default=proj, help="源码目录（含 main.py 与 assets/）")
    ap.add_argument("--out", default=os.path.join(proj, "dist"), help="输出目录")
    ap.add_argument("--aggressive", action="store_true", help="进阶瘦身用激进档（有环境风险）")
    ap.add_argument("--reuse-runtime", default=None,
                    help="复用现成的 runtime 目录，跳过下载与解压（改源码后重打包最省事）")
    ap.add_argument("--embed", default=None, help="Windows 嵌入式 Python 的 zip 路径")
    ap.add_argument("--wheels", default=None, help="已下载好的轮子所在目录")
    ap.add_argument("--no-zip", action="store_true", help="只生成文件夹，不打压缩包")
    args = ap.parse_args()

    print("一键打包免安装分享版")
    print("  源码目录：%s" % args.src)
    print("  输出目录：%s" % args.out)

    name = "map_floating_tool_portable_win64"
    pkg = os.path.join(args.out, name)
    zip_path = os.path.join(args.out, name + ".zip")
    materials = os.path.join(args.out, "_materials")

    ensure_pefile()

    # ---------------- 1. 材料 ----------------
    title("[1/5] 准备材料")
    if args.reuse_runtime:
        rt = os.path.abspath(args.reuse_runtime)
        if not os.path.isdir(rt):
            sys.exit("找不到要复用的 runtime 目录：%s" % rt)
        print("  复用现成 runtime：%s" % rt)
        if os.path.isdir(pkg):
            shutil.rmtree(pkg)
        os.makedirs(pkg, exist_ok=True)
        shutil.copytree(rt, os.path.join(pkg, "runtime"))
    else:
        embed_zip = args.embed
        if not embed_zip:
            embed_zip = os.path.join(materials, os.path.basename(EMBED_URL))
            if not os.path.exists(embed_zip):
                download(EMBED_URL, embed_zip)
            else:
                print("  嵌入式 Python 已存在，跳过下载")
        wheels_dir = args.wheels or os.path.join(materials, "wheels")
        fetch_wheels(wheels_dir)
        if os.path.isdir(pkg):
            shutil.rmtree(pkg)
        os.makedirs(pkg, exist_ok=True)
        build_runtime(pkg, embed_zip, wheels_dir)

    # ---------------- 2. 组装 ----------------
    title("[2/5] 组装包体（源码 / 素材 / 启动脚本 / 说明 / 路径补丁）")
    assemble.run(args.src, pkg)

    # ---------------- 3. 裁剪 ----------------
    title("[3/5] 裁剪界面库（按依赖闭包）")
    print("  先记录裁剪前的依赖基线（用来区分“上游轮子自带缺失”与“误删”）")
    baseline = verify_pkg.collect_missing(pkg)
    print("  裁剪前未满足的依赖：%d 项" % len(baseline))
    trim_pyside.run(pkg)

    # ---------------- 4. 瘦身 ----------------
    title("[4/5] 进阶瘦身%s" % ("（激进档）" if args.aggressive else "（安全档）"))
    trim_runtime.run(pkg, aggressive=args.aggressive)

    # ---------------- 5. 自检 ----------------
    title("[5/5] 出厂自检")
    problems, machine_bad, avail = verify_pkg.check_dependencies(pkg, baseline=baseline)
    if baseline:
        print("  上游自带缺失 %d 项（已排除，与本次删除无关）" % len(baseline))
    if problems:
        print("  ! 依赖校验不通过，包内出现了无法满足的导入：")
        for a, b in problems[:20]:
            print("     %s 需要 %s" % (a, b))
        sys.exit("打包中止：请调整删除清单后重试。")
    print("  依赖校验：保留文件的导入全部满足")
    if machine_bad:
        sys.exit("打包中止：存在非 64 位文件。")
    print("  架构校验：全部 64 位")
    for f in verify_pkg.REQUIRED:
        if not os.path.exists(os.path.join(pkg, f)):
            sys.exit("打包中止：缺少必要文件 %s" % f)
    print("  关键文件：齐全（%d 项）" % len(verify_pkg.REQUIRED))

    # ---------------- 打包 ----------------
    if not args.no_zip:
        print()
        print("正在压缩 …")
        zp = make_zip(pkg, zip_path)
        print("  压缩包：%s  (%.1f MB)" % (zp, os.path.getsize(zp) / 1048576))

    size = sum(os.path.getsize(os.path.join(dp, f))
               for dp, _, fs in os.walk(pkg) for f in fs)
    print()
    print("完成！解压后约 %.1f MB，双击「启动地图悬浮窗.bat」即可运行。" % (size / 1048576))
    print("提示：只在 Windows 上实际运行确认即可；本脚本的校验只能证明文件与依赖齐全。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
