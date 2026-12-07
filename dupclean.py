#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dupclean — 程序目录重复文件清理工具（命令行交互版）

扫描目标目录（默认：本程序所在目录）及其子目录，按文件内容找出重复文件，
交互式选择保留哪一个，其余的移入回收站（可选永久删除）。
另外可以识别 test.txt / test(1).txt / test - 副本.txt 这类"命名副本"。

用法：
    dupclean.exe                 交互式清理（默认扫描 exe 所在目录）
    dupclean.exe scan            只扫描、只列出，不动文件
    dupclean.exe clean --yes     按策略自动清理
    dupclean.exe help            查看全部参数
"""

from __future__ import annotations

import argparse
import ctypes
import fnmatch
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
from collections import defaultdict
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime

APP_NAME = "dupclean"
VERSION = "1.1.0"
LOG_NAME = "dupclean-undo.csv"

IS_WIN = sys.platform.startswith("win")
IS_TTY = sys.stdout.isatty()

# 内容重复 / 命名副本
KIND_CONTENT = "内容重复"
KIND_NAME = "命名副本"

# test(1).txt、test（2）.txt、test - 副本.txt、test_copy.txt、test 副本 2.txt
COPY_NAME_RE = re.compile(
    r"(?:\s*[\(（]\s*\d+\s*[\)）]|\s*[-_]?\s*(?:副本|拷贝)\s*\d*|\s*[-_]?\s*copy\s*\d*)\s*$",
    re.IGNORECASE,
)

EXCLUDED_DIR_NAMES = {"$recycle.bin", "system volume information", ".git", ".svn"}
REPARSE_POINT = 0x400


# --------------------------------------------------------------------------
# 终端 / 输出
# --------------------------------------------------------------------------
COLOR = {"on": False}


def _c(code: str, text: str) -> str:
    if not COLOR["on"]:
        return text
    return f"\033[{code}m{text}\033[0m"


def bold(t):
    return _c("1", t)


def dim(t):
    return _c("2", t)


def green(t):
    return _c("32", t)


def yellow(t):
    return _c("33", t)


def red(t):
    return _c("31", t)


def cyan(t):
    return _c("36", t)


def setup_console(use_color: bool = True) -> None:
    """UTF-8 输出 + 尝试开启 ANSI 颜色。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if not IS_WIN:
        COLOR["on"] = use_color
        return
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleOutputCP(65001)
        kernel32.SetConsoleCP(65001)
    except Exception:
        pass
    if not use_color:
        return
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = wintypes.DWORD()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            if kernel32.SetConsoleMode(handle, mode.value | 0x0004):
                COLOR["on"] = True
    except Exception:
        COLOR["on"] = False


def text_width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def fit(s: str, width: int) -> str:
    """按显示宽度截断/补齐，中文按 2 列算。"""
    if text_width(s) <= width:
        return s + " " * (width - text_width(s))
    out, cur = "", 0
    for ch in s:
        w = 2 if unicodedata.east_asian_width(ch) in "WF" else 1
        if cur + w > width - 3:
            break
        out += ch
        cur += w
    return out + "..." + " " * max(0, width - cur - 3)


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def fmt_time(ts: float) -> str:
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return "-"


# --------------------------------------------------------------------------
# 数据结构
# --------------------------------------------------------------------------
@dataclass
class FileItem:
    path: str
    rel: str
    size: int
    mtime: float
    depth: int


@dataclass
class Group:
    kind: str
    files: list
    note: str = ""

    @property
    def spare_bytes(self) -> int:
        return sum(f.size for f in self.files[1:])


# --------------------------------------------------------------------------
# 扫描
# --------------------------------------------------------------------------
def program_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def self_paths(extra_root: str = "") -> set:
    paths = set()
    if getattr(sys, "frozen", False):
        paths.add(os.path.normcase(os.path.abspath(sys.executable)))
    else:
        paths.add(os.path.normcase(os.path.abspath(__file__)))
    if extra_root:
        paths.add(os.path.normcase(os.path.abspath(os.path.join(extra_root, LOG_NAME))))
    return paths


def match_any(name: str, patterns) -> bool:
    if not patterns:
        return False
    low = name.lower()
    return any(fnmatch.fnmatch(low, p.lower()) for p in patterns)


def walk_files(root, recursive, include, exclude, protect) -> tuple:
    files, errors = [], []
    stack = [(root, 0)]
    while stack:
        cur, depth = stack.pop()
        try:
            entries = list(os.scandir(cur))
        except OSError as exc:
            errors.append((cur, str(exc)))
            continue
        for entry in entries:
            path = entry.path
            try:
                if entry.is_dir(follow_symlinks=False):
                    attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
                    if attrs & REPARSE_POINT:          # 符号链接 / 目录联接，跳过防环
                        continue
                    if entry.name.lower() in EXCLUDED_DIR_NAMES:
                        continue
                    if not recursive or match_any(entry.name, exclude):
                        continue
                    stack.append((path, depth + 1))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                if entry.name.lower() == LOG_NAME.lower():
                    continue
                if os.path.normcase(os.path.abspath(path)) in protect:
                    continue
                if match_any(entry.name, exclude):
                    continue
                if include and not match_any(entry.name, include):
                    continue
                st = entry.stat(follow_symlinks=False)
                files.append(
                    FileItem(
                        path=os.path.abspath(path),
                        rel=os.path.relpath(path, root),
                        size=st.st_size,
                        mtime=st.st_mtime,
                        depth=depth,
                    )
                )
            except OSError as exc:
                errors.append((path, str(exc)))
    return files, errors


def quick_hash(path: str, limit: int = 1 << 16) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        h.update(fh.read(limit))
    return h.hexdigest()


def full_hash(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def progress_printer(label: str):
    if not IS_TTY:
        return None
    last = [0.0]

    def report(done: int, total: int, stage: str) -> None:
        now = time.time()
        if done != total and now - last[0] < 0.08:
            return
        last[0] = now
        width = 24
        filled = int(width * done / max(total, 1))
        bar = "█" * filled + "░" * (width - filled)
        sys.stdout.write(f"\r  {label} {bar} {done}/{total}  ")
        sys.stdout.flush()
        if done >= total:
            sys.stdout.write("\n")
            sys.stdout.flush()

    return report


def find_content_groups(files, errors, verbose: bool = True) -> list:
    by_size = defaultdict(list)
    for f in files:
        by_size[f.size].append(f)
    candidates = [g for g in by_size.values() if len(g) > 1]
    total = sum(len(g) for g in candidates)
    if not total:
        return []
    report = progress_printer("校验中") if verbose else None
    if report:
        report(0, total, "")
    done = 0
    groups = []
    for same_size in candidates:
        by_quick = defaultdict(list)
        for item in same_size:
            try:
                by_quick[quick_hash(item.path)].append(item)
            except OSError as exc:
                errors.append((item.path, str(exc)))
            done += 1
            if report:
                report(done, total, "")
        for quick_group in by_quick.values():
            if len(quick_group) < 2:
                continue
            by_full = defaultdict(list)
            for item in quick_group:
                try:
                    by_full[full_hash(item.path)].append(item)
                except OSError as exc:
                    errors.append((item.path, str(exc)))
            for same in by_full.values():
                if len(same) > 1:
                    same.sort(key=lambda x: x.rel.lower())
                    dirs = {os.path.dirname(f.path) for f in same}
                    note = "分布在多个目录" if len(dirs) > 1 else ""
                    groups.append(Group(KIND_CONTENT, same, note))
    groups.sort(key=lambda g: (-g.files[0].size, g.files[0].rel.lower()))
    return groups


def base_of_copy(path: str):
    """test(1).txt -> test.txt；不是副本命名则返回 None。"""
    folder, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    m = COPY_NAME_RE.search(stem)
    if not m or not m.group(0).strip():
        return None
    base_stem = stem[: m.start()].rstrip(" -_")
    if not base_stem:
        return None
    candidate = os.path.join(folder, base_stem + ext)
    return candidate if os.path.isfile(candidate) else None


def find_name_groups(files, handled: set, errors) -> list:
    """命名副本，且内容与原件不同（内容相同的已由内容重复组处理）。"""
    by_path = {os.path.normcase(f.path): f for f in files}
    buckets = defaultdict(list)
    for f in files:
        if os.path.normcase(f.path) in handled:
            continue
        base = base_of_copy(f.path)
        if not base:
            continue
        key = os.path.normcase(base)
        if key not in by_path:
            continue
        try:
            same = os.path.getsize(base) == f.size and full_hash(base) == full_hash(f.path)
        except OSError as exc:
            errors.append((f.path, str(exc)))
            continue
        if same:
            continue
        buckets[key].append((by_path[key], f))
    groups = []
    for items in buckets.values():
        base = items[0][0]
        copies = [c for _, c in items]
        groups.append(Group(KIND_NAME, [base] + copies, note="内容与原件不同"))
    groups.sort(key=lambda g: g.files[0].rel.lower())
    return groups


# --------------------------------------------------------------------------
# 保留策略
# --------------------------------------------------------------------------
def is_copy_name(path: str) -> bool:
    stem, _ = os.path.splitext(os.path.basename(path))
    return bool(COPY_NAME_RE.search(stem))


def keeper_index(files, strategy: str) -> int:
    idx = range(len(files))
    if strategy == "first":
        return 0
    if strategy == "newest":
        return max(idx, key=lambda i: files[i].mtime)
    if strategy == "oldest":
        # 保留修改时间最早的一份；时间相同时优先不带副本后缀、层级更浅的
        return min(
            idx,
            key=lambda i: (
                files[i].mtime,
                is_copy_name(files[i].path),
                files[i].depth,
                files[i].rel.lower(),
            ),
        )
    if strategy == "shortest":
        return min(idx, key=lambda i: (len(files[i].rel), files[i].rel.lower()))
    # smart：优先保留不带 (1) 副本后缀的、层级浅的、路径短的、更早的
    return min(
        idx,
        key=lambda i: (
            is_copy_name(files[i].path),
            files[i].depth,
            len(files[i].rel),
            files[i].mtime,
            files[i].rel.lower(),
        ),
    )


# --------------------------------------------------------------------------
# 删除
# --------------------------------------------------------------------------
class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


def recycle_batch(paths) -> bool:
    """整批移入回收站，成功返回 True。"""
    if not IS_WIN:
        return False
    buf = "\0".join(os.path.abspath(p) for p in paths) + "\0\0"
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = 3  # FO_DELETE
    op.pFrom = buf
    op.pTo = None
    # FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    op.fFlags = 0x0040 | 0x0010 | 0x0004 | 0x0400
    op.fAnyOperationsAborted = False
    try:
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    except Exception:
        return False
    return res == 0 and not op.fAnyOperationsAborted


def delete_files(paths, purge: bool) -> list:
    failed = []
    if not paths:
        return failed
    if purge:
        for p in paths:
            try:
                os.remove(p)
            except FileNotFoundError:
                continue
            except OSError as exc:
                failed.append((p, str(exc)))
        return failed
    for i in range(0, len(paths), 200):
        chunk = paths[i : i + 200]
        if recycle_batch(chunk):
            continue
        for p in chunk:  # 整批失败时逐个定位问题
            if not os.path.exists(p):
                continue
            if not recycle_batch([p]):
                failed.append((p, "移入回收站失败（可能被占用或权限不足）"))
    return failed


def log_deletions(rows, root: str, log_path: str) -> None:
    if not rows:
        return
    new = not os.path.exists(log_path)
    try:
        with open(log_path, "a", encoding="utf-8-sig", newline="") as fh:
            if new:
                fh.write("时间,操作,删除的文件,大小(字节),保留的文件,扫描根目录\n")
            for deleted, size, kept in rows:
                fh.write(
                    f'{datetime.now():%Y-%m-%d %H:%M:%S},删除,'
                    f'"{deleted}",{size},"{kept}","{root}"\n'
                )
    except OSError as exc:
        print(yellow(f"  提示：删除记录写入失败（{exc}）"))


# --------------------------------------------------------------------------
# 展示
# --------------------------------------------------------------------------
def print_group(idx: int, total: int, group: Group, keep: int, root: str) -> None:
    head = f"[{idx}/{total}] {group.kind}"
    meta = f"{len(group.files)} 个文件 · 每个 {human_size(group.files[0].size)}"
    line = f"{bold(head)}  {dim(meta)}"
    if group.note:
        line += f"  {yellow('(' + group.note + ')')}"
    print()
    print(line)
    name_w = 46
    mark_text = "← 建议保留"
    for i, f in enumerate(group.files):
        rel = fit(os.path.relpath(f.path, root), name_w)
        mark = green(mark_text) if i == keep else " " * text_width(mark_text)
        tag = dim(" [副本命名]") if is_copy_name(f.path) else ""
        print(f"   {bold(str(i + 1) + ')')} {rel} {dim(fmt_time(f.mtime))}  {mark}{tag}")


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        print()
        raise KeyboardInterrupt
    except KeyboardInterrupt:
        print()
        raise


def print_plan(plan, root: str, limit: int = 20) -> None:
    print()
    total_size = sum(item[1] for item in plan)
    print(bold(f"待处理 {len(plan)} 个文件，可释放 {human_size(total_size)}"))
    for i, (deleted, size, kept) in enumerate(plan[:limit]):
        print(f"   {i + 1:>2}. {dim('删除')} {fit(os.path.relpath(deleted, root), 44)} {dim('保留')} {os.path.relpath(kept, root)}")
    if len(plan) > limit:
        print(dim(f"   …… 另外 {len(plan) - limit} 个文件（见最后的删除记录）"))


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def build_groups(root, args, protect):
    quiet = args.json
    if not quiet:
        print(dim(f"扫描目录：{root}"))
    t0 = time.time()
    files, errors = walk_files(root, not args.no_recursive, args.include, args.exclude, protect)
    if args.min_size > 0:
        files = [f for f in files if f.size >= args.min_size]
    if not quiet:
        print(f"共 {len(files)} 个文件，正在比对内容……" if IS_TTY else f"共 {len(files)} 个文件，比对内容中……")
    groups = find_content_groups(files, errors, verbose=not quiet)
    if args.same_dir:  # 只处理同一个文件夹内的重复，绝不跨目录删
        groups = [
            g for g in groups
            if len({os.path.dirname(f.path).lower() for f in g.files}) == 1
        ]
    if not quiet:
        print(f"完成，用时 {time.time() - t0:.1f}s")

    handled = set()
    for g in groups:
        for f in g.files:
            handled.add(os.path.normcase(f.path))
    name_groups = [] if args.no_by_name else find_name_groups(files, handled, errors)
    return files, groups, name_groups, errors


def decide(groups, args) -> list:
    """交互式逐组确认，返回 [(kind, files, keep_index)]。"""
    decisions = []
    total = len(groups)
    for i, g in enumerate(groups, 1):
        keep = keeper_index(g.files, args.keep)
        print_group(i, total, g, keep, args.root)
        if g.kind == KIND_NAME:
            hint = "删除副本? (y=删除 / 回车=保留 / q=退出)"
            ans = ask(f"   {yellow('?')} {hint} [N]: ").lower()
            if ans == "q":
                raise KeyboardInterrupt
            if ans in ("y", "yes"):
                decisions.append((g.kind, g.files, keep))
            continue

        hint = "保留编号 / k=全部保留 / q=退出"
        while True:
            ans = ask(f"   {yellow('?')} {hint} [{keep + 1}]: ").lower()
            if ans == "":
                decisions.append((g.kind, g.files, keep))
                break
            if ans == "q":
                raise KeyboardInterrupt
            if ans in ("k", "s"):
                break
            if ans.isdigit() and 1 <= int(ans) <= len(g.files):
                decisions.append((g.kind, g.files, int(ans) - 1))
                break
            print(dim("   请输入编号、k 或 q"))
    return decisions


KEEP_DESC = {
    "oldest": "修改时间最早的一份",
    "newest": "修改时间最新的一份",
    "first": "列表中的第一份",
    "shortest": "路径最短的一份",
    "smart": "不带 (1)/- 副本 后缀的那份",
}


def auto_decisions(groups, args) -> list:
    """自动模式：内容相同的组，只留一份，其余全部清理；内容不同的命名副本一律保留。"""
    decisions = []
    for g in groups:
        if g.kind != KIND_CONTENT or len(g.files) < 2:
            continue
        decisions.append((g.kind, g.files, keeper_index(g.files, args.keep)))
    return decisions


def run(args) -> int:
    protect = self_paths(args.root)
    files, groups, name_groups, errors = build_groups(args.root, args, protect)

    if args.json:
        payload = {
            "root": args.root,
            "scanned_files": len(files),
            "keep": args.keep,
            "groups": [
                {
                    "kind": g.kind,
                    "size": g.files[0].size,
                    "files": [os.path.relpath(f.path, args.root) for f in g.files],
                }
                for g in groups + name_groups
            ],
            "errors": [{"path": p, "error": e} for p, e in errors],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if not groups and not name_groups:
        print(green("\n没有发现重复文件，目录很干净。"))
        return 0

    spare = sum(g.spare_bytes for g in groups)
    dup_count = sum(len(g.files) - 1 for g in groups)
    print()
    print(bold(f"发现 {len(groups)} 组内容重复文件，多余副本 {dup_count} 个，约 {human_size(spare)}"))
    if name_groups:
        print(f"另有 {len(name_groups)} 个命名副本与原件内容不同，按规则全部保留")
    if groups and args.command == "clean":
        way = "永久删除" if args.purge else "移入回收站"
        print(dim(f"规则：每组保留{KEEP_DESC[args.keep]}，其余 {dup_count} 个{way}"))

    if args.command == "scan":
        all_groups = groups + name_groups
        for i, g in enumerate(all_groups, 1):
            print_group(i, len(all_groups), g, keeper_index(g.files, args.keep), args.root)
        print()
        print(dim("这是扫描模式，没有改动任何文件。执行清理请运行：dupclean.exe"))
        return 0

    if args.interactive:
        try:
            decisions = decide(groups + name_groups, args)
        except KeyboardInterrupt:
            print(yellow("\n已取消，未改动任何文件。"))
            return 130
    else:
        decisions = auto_decisions(groups, args)

    plan = []
    for kind, items, keep in decisions:
        keeper = items[keep]
        for i, f in enumerate(items):
            if i != keep:
                plan.append((f.path, f.size, keeper.path))

    if not plan:
        print(yellow("\n没有需要删除的文件。"))
        return 0

    print_plan(plan, args.root)
    if args.dry_run:
        print(yellow("\n试运行（--dry-run）：以上文件不会被删除。"))
        return 0
    if args.confirm:
        ans = ask(f"\n确认{'永久删除' if args.purge else '移入回收站'}这 {len(plan)} 个文件? [y/N]: ").lower()
        if ans not in ("y", "yes"):
            print(yellow("已取消，未改动任何文件。"))
            return 0

    failed = delete_files([p for p, _, _ in plan], args.purge)
    failed_paths = {p for p, _ in failed}
    done_rows = [row for row in plan if row[0] not in failed_paths]
    saved = sum(size for _, size, _ in done_rows)
    log_deletions(done_rows, args.root, args.log)

    print()
    way = "永久删除" if args.purge else "移入回收站"
    print(green(f"完成：{len(done_rows)} 个文件已{way}，释放 {human_size(saved)}"))
    if failed:
        print(red(f"失败 {len(failed)} 个："))
        for p, err in failed:
            print(f"   {os.path.relpath(p, args.root)}  {dim(err)}")
        return 1
    if not args.purge:
        print(dim("如需找回，可在回收站还原；删除明细已写入 " + os.path.basename(args.log)))
    return 0


# --------------------------------------------------------------------------
# 命令行
# --------------------------------------------------------------------------
HELP_TEXT = f"""{APP_NAME} {VERSION} — 程序目录重复文件清理（默认扫描本程序所在目录）

默认行为：内容相同的重复文件，每组只保留修改时间最早的一份，其余直接清掉；
内容不同的同名副本一律保留。全程不需要逐条确认。

用法:
  dupclean                       直接清理（默认扫程序所在目录）
  dupclean scan                  只扫描列清单，不改动文件
  dupclean clean [选项]          清理
  dupclean help                  显示本帮助

选项:
  -r, --root <目录>      指定扫描目录（默认：本程序所在目录）
  -n, --min-size <大小>  忽略小于该大小的文件，支持 1k / 1m（默认 1 字节，即跳过空文件）
  --include <通配>       只扫描匹配的文件，可重复，如 --include *.txt
  --exclude <通配>       排除匹配的文件或目录，可重复，如 --exclude node_modules
  --no-recursive         不进入子目录
  --same-dir             只清理同一个文件夹内的重复，绝不跨目录删除
  --keep <策略>          oldest（默认，留最早）|newest|first|shortest|smart
  --dry-run              只演示，不删除
  --confirm              删除前额外要一次总确认（默认不确认）
  -i, --interactive      逐组手工挑选保留哪一份（旧版交互模式）
  --purge                永久删除（默认移入回收站，可还原）
  --no-by-name           不识别 test(1).txt 这类命名副本
  --json                 以 JSON 输出扫描结果
  --log <文件>           删除记录 CSV 路径（默认程序目录下 {LOG_NAME}）
  --no-color             关闭彩色输出

示例:
  dupclean                                 在本程序目录里直接清理
  dupclean scan                            先看看有哪些重复
  dupclean clean --dry-run                 预览将要删除的文件
  dupclean clean -r D:\\Photos --include *.jpg
  dupclean clean -i                        手工挑选保留哪一份
"""


def parse_args(argv) -> argparse.Namespace:
    if any(a in ("-h", "--help", "help") for a in argv):
        setup_console("--no-color" not in argv)
        print(HELP_TEXT)
        sys.exit(0)
    if "version" in argv or "--version" in argv or "-v" in argv:
        setup_console(True)
        print(f"{APP_NAME} {VERSION}")
        sys.exit(0)

    parser = argparse.ArgumentParser(prog=APP_NAME, add_help=False)
    parser.add_argument("command", nargs="?", default="clean", choices=["clean", "scan"])
    parser.add_argument("-r", "--root", default=None)
    parser.add_argument("-n", "--min-size", default="1")
    parser.add_argument("--include", action="append", default=[])
    parser.add_argument("--exclude", action="append", default=[])
    parser.add_argument("--no-recursive", action="store_true")
    parser.add_argument("--same-dir", action="store_true")
    parser.add_argument("--keep", default="oldest", choices=["smart", "first", "newest", "oldest", "shortest"])
    parser.add_argument("-i", "--interactive", action="store_true")
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("-y", "--yes", action="store_true")  # 兼容旧参数，默认已无需确认
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--purge", action="store_true")
    parser.add_argument("--no-by-name", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--log", default=None)
    parser.add_argument("--no-color", action="store_true")
    return parser.parse_args(argv)


def parse_size(text: str) -> int:
    s = str(text).strip().lower().replace(" ", "")
    units = {"b": 1, "k": 1024, "kb": 1024, "m": 1024**2, "mb": 1024**2, "g": 1024**3, "gb": 1024**3}
    for suffix, mul in sorted(units.items(), key=lambda kv: -len(kv[0])):
        if s.endswith(suffix) and s[: -len(suffix)].replace(".", "", 1).isdigit():
            return int(float(s[: -len(suffix)]) * mul)
    return int(s)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    args = parse_args(argv)
    setup_console(not args.no_color)

    root = os.path.abspath(args.root) if args.root else program_dir()
    if not os.path.isdir(root):
        print(red(f"目录不存在：{root}"))
        return 1
    args.root = root
    args.min_size = parse_size(args.min_size)
    args.log = os.path.abspath(args.log) if args.log else os.path.join(program_dir(), LOG_NAME)

    if os.path.normcase(root) == os.path.normcase(os.path.splitdrive(root)[0] + os.sep):
        print(red("出于安全考虑，不允许直接扫描整个磁盘根目录，请指定具体文件夹。"))
        return 1

    if not args.json:
        print(bold(f"{APP_NAME} {VERSION}") + dim("  重复文件清理"))
    if args.dry_run and args.command == "clean" and not args.json:
        print(yellow("【试运行】只显示结果，不会删除任何文件"))
    try:
        code = run(args)
    except KeyboardInterrupt:
        print(yellow("\n已中断。"))
        code = 130

    # 双击运行时最后停一下，方便看清结果
    if not argv and IS_TTY:
        try:
            input("\n按回车键关闭窗口...")
        except (EOFError, KeyboardInterrupt):
            pass
    return code


if __name__ == "__main__":
    sys.exit(main())