#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Làm sạch lặp tiêu đề 'Chương xxxx:', lặp nửa chương, và watermark/spam cho bất kỳ bộ truyện nào."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from clean_watermark import clean_watermark_text  # noqa: E402
from novel_tool import extract as X  # noqa: E402
from novel_tool.engine import merge_files  # noqa: E402

CHUONG_RE = re.compile(r"^Chuong_(\d+)\.txt$", re.IGNORECASE)


def configure_utf8_streams() -> None:
    """Đảm bảo stdout/stderr in tiếng Việt có dấu ổn định trên Windows."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def clean_novel_chapters(novel_dir: Path, dry_run: bool = False) -> dict:
    """Quét và làm sạch toàn bộ Chuong_*.txt trong novel_dir."""
    if not novel_dir.is_dir():
        raise FileNotFoundError(f"Không tìm thấy thư mục truyện: {novel_dir}")

    files = sorted(
        (p for p in novel_dir.iterdir() if p.is_file() and CHUONG_RE.match(p.name)),
        key=lambda p: int(CHUONG_RE.match(p.name).group(1)),
    )
    if not files:
        raise FileNotFoundError(f"Không tìm thấy file Chuong_*.txt trong: {novel_dir}")

    stats = {
        "scanned": len(files),
        "modified": 0,
        "dup_headings_removed": 0,
        "dup_blocks_removed": 0,
        "watermarks_removed": 0,
        "modified_samples": [],
    }

    for fp in files:
        num = int(CHUONG_RE.match(fp.name).group(1))
        orig = fp.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        wm_cleaned, wm_cnt = clean_watermark_text(orig)
        lines = [ln.strip() for ln in wm_cleaned.splitlines() if ln.strip()]
        if not lines:
            continue

        raw_header = lines[0]
        rest = lines[1:]
        best_title, body_after_head = X.strip_duplicate_headings(rest, raw_header)
        heads_removed = len(rest) - len(body_after_head)

        deduped_body = X.deduplicate_repeated_blocks(body_after_head)
        blocks_removed = len(body_after_head) - len(deduped_body)

        header = f"Chương {num}: {best_title}" if best_title else f"Chương {num}"
        new_content = header + "\n\n" + "\n\n".join(deduped_body) + "\n"

        if wm_cnt:
            stats["watermarks_removed"] += wm_cnt
        if heads_removed:
            stats["dup_headings_removed"] += heads_removed
        if blocks_removed:
            stats["dup_blocks_removed"] += blocks_removed

        if new_content != orig:
            stats["modified"] += 1
            if len(stats["modified_samples"]) < 15:
                stats["modified_samples"].append(
                    f"{fp.name} (head_rm={heads_removed}, block_rm={blocks_removed}, wm={wm_cnt})"
                )
            if not dry_run:
                tmp = fp.with_suffix(".txt.tmp")
                tmp.write_text(new_content, encoding="utf-8")
                tmp.replace(fp)

    return stats


def rebuild_full_file(novel_dir: Path) -> tuple[Path, int]:
    """Gộp lại toàn bộ chương vào file *_FULL.txt (thay thế file FULL cũ nếu dải chương đã mở rộng)."""
    files = sorted(
        (p for p in novel_dir.iterdir() if p.is_file() and CHUONG_RE.match(p.name)),
        key=lambda p: int(CHUONG_RE.match(p.name).group(1)),
    )
    nums = [int(CHUONG_RE.match(p.name).group(1)) for p in files]
    start, end = min(nums), max(nums)

    expected_suffix = f"_C{start}-{end}_FULL.txt"
    existing_full = sorted(novel_dir.glob("*_FULL.txt"))
    same_range = [p for p in existing_full if p.name.endswith(expected_suffix)]
    if same_range:
        out_path = same_range[0]
        count = 0
        with out_path.open("w", encoding="utf-8") as out:
            for fp in files:
                out.write(fp.read_text(encoding="utf-8").rstrip() + "\n\n\n")
                count += 1
        return out_path, count

    title_prefix = novel_dir.name
    if existing_full:
        m = re.match(r"^(.*)_C\d+-\d+_FULL\.txt$", existing_full[0].name)
        if m and m.group(1):
            title_prefix = m.group(1)

    path_str, count = merge_files(str(novel_dir), title_prefix, start, end)
    out_path = Path(path_str)
    for old_full in existing_full:
        if old_full.resolve() != out_path.resolve():
            old_full.unlink()
    return out_path, count


def main(argv: list[str] | None = None) -> int:
    configure_utf8_streams()
    parser = argparse.ArgumentParser(
        description="Làm sạch lặp tiêu đề, lặp đoạn và watermark cho thư mục chương truyện."
    )
    parser.add_argument("target", help="Thư mục chứa các file Chuong_*.txt (VD: output/Ten_Truyen)")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ kiểm tra, không ghi đè file")
    parser.add_argument("--rebuild-full", action="store_true", help="Gộp lại file *_FULL.txt sau khi làm sạch")
    args = parser.parse_args(argv)

    novel_dir = Path(args.target).resolve()
    stats = clean_novel_chapters(novel_dir, dry_run=args.dry_run)
    prefix = "[DRY-RUN] " if args.dry_run else ""
    print(f"{prefix}Thư mục: {novel_dir}")
    print(
        f"{prefix}Đã quét: {stats['scanned']:,} chương | Đã sửa: {stats['modified']:,} | "
        f"Tiêu đề lặp xóa: {stats['dup_headings_removed']:,} | "
        f"Đoạn lặp xóa: {stats['dup_blocks_removed']:,} | "
        f"Watermark/spam xóa: {stats['watermarks_removed']:,}"
    )
    if stats["modified_samples"]:
        print("Mẫu đã xử lý:", ", ".join(stats["modified_samples"][:10]))

    if args.rebuild_full and not args.dry_run:
        full_path, count = rebuild_full_file(novel_dir)
        print(f"Đã gộp lại {count:,} chương vào: {full_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
