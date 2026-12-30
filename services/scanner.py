"""Filesystem operations run outside the Qt event loop."""
import hashlib
import os
import stat
from collections import defaultdict
from pathlib import Path

from database.repository import path_key

FORMATS = {'.mp4', '.avi', '.wmv', '.rmvb', '.mkv', '.ts', '.mov', '.flv', '.webm', '.m4v'}


def discover(roots, cancelled, report):
    files = {}
    errors = []

    def visit(path):
        if Path(path).suffix.lower() in FORMATS:
            files.setdefault(path_key(path), os.path.normpath(path))
            if len(files) % 100 == 0:
                report(f'已找到 {len(files)} 个视频')

    for root in roots:
        if cancelled():
            break
        if os.path.isfile(root):
            visit(root)
        else:
            for base, _, names in os.walk(root, onerror=errors.append):
                if cancelled():
                    return [], 0
                for name in names:
                    if cancelled():
                        return [], 0
                    visit(os.path.join(base, name))
    return list(files.values()), len(errors)


def inspect_paths(paths, cancelled, report, duplicates=False):
    available, sizes = {}, defaultdict(list)
    for i, path in enumerate(paths):
        if cancelled():
            return {}, set()
        if i % 100 == 0:
            report(f'检查文件 {i}/{len(paths)}')
        try:
            info = os.stat(path)
            available[path] = stat.S_ISREG(info.st_mode)
            if duplicates and available[path]:
                sizes[info.st_size].append(path)
        except OSError:
            available[path] = False
    matches = set()
    candidates = [p for group in sizes.values() if len(group) > 1 for p in group]
    hashes = defaultdict(list)
    for i, path in enumerate(candidates, 1):
        report(f'核对内容 {i}/{len(candidates)}')
        digest = hashlib.sha256()
        try:
            with open(path, 'rb') as stream:
                while block := stream.read(1024 * 1024):
                    if cancelled():
                        return {}, set()
                    digest.update(block)
            hashes[digest.digest()].append(path)
        except OSError:
            continue
    for group in hashes.values():
        if len(group) > 1:
            matches.update(group)
    return available, matches


def moved_files(rows, source, target, cancelled, report):
    proposed = {}
    used = {path_key(row['path']) for row in rows}
    for i, row in enumerate(rows):
        if cancelled():
            break
        if i % 100 == 0:
            report(f'查找可修复路径 {i}/{len(rows)}')
        old = Path(row['path'])
        if not old.is_relative_to(source) or old.is_file():
            continue
        new = Path(target) / old.relative_to(source)
        key = path_key(new)
        if key not in used and new.is_file():
            proposed[row['uuid']] = str(new)
            used.add(key)
    return proposed
