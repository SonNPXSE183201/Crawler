#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Dịch truyện raw tiếng Trung -> tiếng Việt CHỈ DÙNG Codex CLI (không fallback agy/claude).

Khóa tên nhân vật, địa danh, tổ chức, chức vụ qua `_zh_glossary.json`, sao lưu bản gốc vào `_raw_zh/`,
giữ nguyên 100% nội dung và sự kiện gốc, kiểm duyệt QA 5 cổng và hỗ trợ resume qua `_translate_state.json`.

Ví dụ:
  python scripts/translate_raw_zh.py "output/<Ten_Truyen>" --dry-run
  python -u scripts/translate_raw_zh.py "output/<Ten_Truyen>" --genre "đô thị, quan trường" --rebuild-full
  python -u scripts/translate_raw_zh.py "output/<Ten_Truyen>" --start 243 --seed-vi-dir "output/Quan Thuật"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from novel_tool.zh_translator import translate_novel_dir  # noqa: E402


def configure_utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    configure_utf8_streams()
    p = argparse.ArgumentParser(
        description="Dịch truyện raw Trung -> Việt CHỈ DÙNG Codex CLI (không fallback agy/claude)."
    )
    p.add_argument("target", help="Thư mục chứa các file Chuong_XXXX.txt tiếng Trung")
    p.add_argument("--codex-model", default="gpt-6-luna", help="Model Codex CLI (mặc định: gpt-6-luna)")
    p.add_argument("--effort", default="low", help="Mức reasoning effort (mặc định: low)")
    p.add_argument("--genre", default="đô thị, hiện đại", help="Thể loại truyện để chỉnh xưng hô (mặc định: đô thị, hiện đại)")
    p.add_argument("--pronoun-rules", default="", help="Quy tắc xưng hô tùy chỉnh nếu muốn ghi đè")
    p.add_argument("--seed-vi-dir", default=None, help="Thư mục truyện Việt có sẵn để tham khảo âm tên nhân vật")
    p.add_argument("--start", type=int, default=1, help="Chương bắt đầu dịch (mặc định: 1)")
    p.add_argument("--end", type=int, default=None, help="Chương kết thúc dịch (mặc định: hết)")
    p.add_argument("--limit", type=int, default=0, help="Giới hạn số chương mỗi lần chạy (0 = tất cả)")
    p.add_argument("--batch-size", type=int, default=20, help="Số chương mỗi lô trích từ điển khóa (mặc định: 20)")
    p.add_argument("--workers", type=int, default=4, help="Số luồng Codex chạy song song (mặc định: 4)")
    p.add_argument("--wait-quota-min", type=int, default=0, help="Phút chờ nếu chạm hạn mức 5h (0 = dừng an toàn để resume)")
    p.add_argument("--force", action="store_true", help="Dịch lại từ _raw_zh cả các chương đã hoàn thành")
    p.add_argument("--rebuild-full", action="store_true", help="Gộp *_FULL.txt sau khi dịch xong")
    p.add_argument("--dry-run", action="store_true", help="Chỉ quét xem bao nhiêu chương raw Trung cần dịch")
    args = p.parse_args(argv)

    res = translate_novel_dir(
        args.target,
        codex_model=args.codex_model,
        effort=args.effort,
        genre=args.genre,
        pronoun_rules=args.pronoun_rules,
        seed_vi_dir=args.seed_vi_dir,
        start=args.start,
        end=args.end,
        limit=args.limit,
        batch_size=args.batch_size,
        workers=args.workers,
        wait_quota_min=args.wait_quota_min,
        force=args.force,
        rebuild_full=args.rebuild_full,
        dry_run=args.dry_run,
    )
    print(
        f"Kết quả: translated={res['translated']} | failed={res['failed']} | "
        f"glossary_locked={res.get('glossary_total', 0)} | quota_stopped={res['quota_stopped']}"
    )
    return 0 if res["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
