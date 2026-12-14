#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phát hiện tự động các chương bản convert thô (QT, thiếu dấu câu, sót chữ Hán) trong thư mục truyện."""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

CHUONG_RE = re.compile(r"^Chuong_(\d+)\.txt$", re.IGNORECASE)
CJK_RE = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")
END_PUNCT = (".", "!", "?", '"', "'", "”", "’", "…", ":", ";", ")", "]", "】", "）")

QT_MARKER_RE = re.compile(
    r"(?:"
    r"\bđều biết\b|"
    r"\bhoàn toàn chính xác\b|"
    r"\btự tiếu phi tiếu\b|"
    r"\bbất quá\b|"
    r"\bdạng này\b|"
    r"\btại\s+[^.!?\n]{1,35}\s+thời điểm\b|"
    r"\bkhông nói\s+(?:được|nổi|gì|cái|tới|đến|ra|làm|nhiều|ít|thật|quá|lắm|chột|khách|phiền)\b|"
    r"\bngươi nha\b|"
    r"\bta nói chính là\b|"
    r'\bnói\s+"[^":\n]|'
    r'\s+"(?:\n|$)'
    r")",
    re.IGNORECASE,
)

HARD_VIETPHRASE_RE = re.compile(
    r"(?:"
    r"\b(?:hắn|nàng|ta|ngươi|nó)\s+hội\b|"
    r"\bsẽ\s+không\s+hội\b|"
    r"\bnhư\s+thế\s+nào\s+hội\b|"
    r"\bnhiều\s+bán\s+hội\b|"
    r"\b(?:này|kia)\s+(?:quyển|cái|những|một\s+cái|hai\s+cái|chút|cổ|thiếu\s+phụ|nam\s+tử|trẻ\s+tuổi)\b|"
    r"\bở\s+[^.!?\n]{1,25}\s+trung\b|"
    r"\b(?:hắn|nàng)\s+đích\b|"
    r"\bnghĩ\s+muốn\b|"
    r"\btưởng\s+muốn\b|"
    r"\bđã\s+muốn\s+(?:tẫn|hoàn|đem|bị|là|có|không)\b|"
    r"\bđối\s+(?:hắn|nàng|ta|ngươi)\s+(?:nói|làm|có)\b|"
    r"\bthực\s+(?:nhiều|lớn|thành\s+công|tốt|đẹp|nhanh)\b|"
    r"\bnhư\s+vậy\s+đích\b"
    r")",
    re.IGNORECASE,
)


def configure_utf8_streams() -> None:
    """Đảm bảo stdout/stderr in tiếng Việt có dấu ổn định trên Windows."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def list_chapter_files(novel_dir: Path) -> list[tuple[int, Path]]:
    """Liệt kê và sắp xếp các file Chuong_*.txt theo số chương tăng dần."""
    if not novel_dir.is_dir():
        raise FileNotFoundError(f"Không tìm thấy thư mục truyện: {novel_dir}")
    pairs: list[tuple[int, Path]] = []
    for p in novel_dir.iterdir():
        if not p.is_file():
            continue
        m = CHUONG_RE.match(p.name)
        if m:
            pairs.append((int(m.group(1)), p))
    pairs.sort(key=lambda item: item[0])
    if not pairs:
        raise FileNotFoundError(f"Không tìm thấy file Chuong_*.txt trong: {novel_dir}")
    return pairs


def format_ranges(nums: list[int]) -> str:
    """Nén danh sách số chương thành dạng gọn: 277, 490, 633, 635-665."""
    if not nums:
        return ""
    ordered = sorted(set(nums))
    parts: list[str] = []
    start = end = ordered[0]
    for n in ordered[1:]:
        if n == end + 1:
            end = n
        else:
            parts.append(f"{start}" if start == end else f"{start}-{end}")
            start = end = n
    parts.append(f"{start}" if start == end else f"{start}-{end}")
    return ", ".join(parts)


def analyze_chapter(path: Path, threshold: float = 0.40) -> dict:
    """Chấm điểm một chương để xác định xem có phải bản convert thô hay không."""
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    text = unicodedata.normalize("NFC", raw.replace("\r\n", "\n").replace("\r", "\n"))
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    body = lines[1:] if len(lines) > 1 else lines

    m = CHUONG_RE.match(path.name)
    chap_num = int(m.group(1)) if m else 0
    words = len(text.split())

    long_lines = [ln for ln in body if len(ln) > 20]
    no_end_punct = sum(1 for ln in long_lines if ln[-1] not in END_PUNCT)
    no_end_punct_ratio = no_end_punct / max(1, len(long_lines))

    qt_hits = len(QT_MARKER_RE.findall("\n".join(body)))
    qt_marker_density = (qt_hits / max(1, words)) * 1000.0
    hard_vp_count = len(HARD_VIETPHRASE_RE.findall("\n".join(body)))
    hard_vp_density = (hard_vp_count / max(1, words)) * 1000.0
    cjk_chars = len(CJK_RE.findall(text))

    reasons: list[str] = []
    if no_end_punct_ratio >= threshold:
        reasons.append("no_end_punct")
    if qt_marker_density >= 18.0 or (no_end_punct_ratio >= 0.25 and qt_marker_density >= 8.0):
        reasons.append("qt_markers")
    if hard_vp_count >= 4 or hard_vp_density >= 2.5:
        reasons.append("vietphrase")
    if cjk_chars > 0:
        reasons.append("cjk_chars")

    is_convert = bool(reasons)
    return {
        "chapter": chap_num,
        "file": path.name,
        "title": lines[0] if lines else "",
        "chars": len(text),
        "words": words,
        "paragraphs": len(body),
        "no_end_punct_ratio": round(no_end_punct_ratio, 3),
        "qt_marker_density": round(qt_marker_density, 2),
        "hard_vp_count": hard_vp_count,
        "hard_vp_density": round(hard_vp_density, 2),
        "cjk_chars": cjk_chars,
        "is_convert": is_convert,
        "reasons": reasons,
    }


def scan_novel(novel_dir: Path, threshold: float = 0.40) -> dict:
    """Quét toàn bộ Chuong_*.txt trong một thư mục truyện."""
    chapter_files = list_chapter_files(novel_dir)
    results = [analyze_chapter(fp, threshold=threshold) for _, fp in chapter_files]
    convert_nums = [r["chapter"] for r in results if r["is_convert"]]
    return {
        "novel": novel_dir.name,
        "path": str(novel_dir.resolve()),
        "threshold": threshold,
        "total_chapters": len(results),
        "convert_count": len(convert_nums),
        "clean_count": len(results) - len(convert_nums),
        "convert_chapters": convert_nums,
        "convert_ranges": format_ranges(convert_nums),
        "chapters": results,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Phát hiện các chương còn ở dạng convert thô (QT) trong bộ truyện."
    )
    parser.add_argument("target", help="Thư mục bộ truyện (VD: output/Ten_Truyen)")
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.40,
        help="Ngưỡng tỷ lệ dòng thiếu dấu chấm câu cuối dòng (mặc định: 0.40)",
    )
    parser.add_argument(
        "--save-report",
        action="store_true",
        help="Lưu báo cáo chi tiết vào <target>/_convert_report.json",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="In danh sách chi tiết từng chương convert được phát hiện",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Xuất kết quả dưới dạng JSON",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_utf8_streams()
    parser = build_parser()
    args = parser.parse_args(argv)

    novel_dir = Path(args.target).resolve()
    try:
        report = scan_novel(novel_dir, threshold=args.threshold)
    except FileNotFoundError as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 1

    if args.save_report:
        rep_path = novel_dir / "_convert_report.json"
        rep_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"Đã lưu báo cáo: {rep_path}", file=sys.stderr)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    pct = (report["convert_count"] / max(1, report["total_chapters"])) * 100.0
    print(f"Bộ truyện: {report['novel']}")
    print(f"Thư mục:   {report['path']}")
    print("-" * 64)
    print(f"Tổng số chương đã quét:   {report['total_chapters']:,}")
    print(f"Chương đã dịch mượt:      {report['clean_count']:,}")
    print(f"Chương nghi bản convert:  {report['convert_count']:,} ({pct:.1f}%)")
    if report["convert_ranges"]:
        print(f"Khoảng chương convert:    {report['convert_ranges']}")
    if args.list:
        print("\nChi tiết các chương convert:")
        for item in report["chapters"]:
            if item["is_convert"]:
                print(
                    f"  - {item['file']}: thiếu dấu={item['no_end_punct_ratio']:.0%}, "
                    f"QT/1k={item['qt_marker_density']:.1f}, Hán={item['cjk_chars']} "
                    f"[{','.join(item['reasons'])}]"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
