#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cào script (phụ đề) từ video hoặc playlist YouTube, lọc watermark kênh nguồn
và tùy chọn biên tập lại lời chào cho kênh `Tiệm Truyện Đô Thị`.

Ví dụ:
  python scripts/crawl_youtube.py "https://www.youtube.com/watch?v=YnS8EXa_FAs&list=PL..." --start 1 --end 5 --merge
  python scripts/crawl_youtube.py "https://www.youtube.com/playlist?list=PL..." --ai-edit --merge
  python scripts/crawl_youtube.py "https://youtu.be/YnS8EXa_FAs" --single --no-brand
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from novel_tool import youtube_cleaner as YC  # noqa: E402
from novel_tool.youtube import YouTubeFetcher, crawl_youtube, is_youtube_url, parse_youtube_url  # noqa: E402


def configure_utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    configure_utf8_streams()
    p = argparse.ArgumentParser(description="Cào script YouTube & lọc watermark/lời chào kênh nguồn.")
    p.add_argument("url", nargs="?", help="Link video hoặc playlist YouTube")
    p.add_argument("--batch", help="File .txt chứa nhiều link YouTube (mỗi dòng 1 link)")
    p.add_argument("--start", type=int, default=1, help="Tập bắt đầu trong playlist (mặc định: 1)")
    p.add_argument("--end", type=int, default=None, help="Tập kết thúc trong playlist (mặc định: hết)")
    p.add_argument("--output", help="Thư mục đầu ra (chỉ dùng khi tải 1 link)")
    p.add_argument("--proxy", help="HTTP/SOCKS5 proxy")
    p.add_argument("--delay", type=float, default=0.6, help="Giây nghỉ giữa các video (mặc định: 0.6)")
    p.add_argument("--single", action="store_true", help="Chỉ tải video hiện tại, không tải cả playlist")
    p.add_argument("--lang", default="vi,en", help="Thứ tự mã ngôn ngữ phụ đề ưu tiên (mặc định: vi,en)")
    p.add_argument("--channel-name", default=YC.DEFAULT_CHANNEL_NAME, help="Tên kênh thay thế lời chào")
    p.add_argument("--no-brand", action="store_true", help="Chỉ lọc kênh nguồn, không chèn lời chào kênh mới")
    p.add_argument("--brand-window", type=int, default=20, help="Số chương mỗi cụm chèn lời chào (mặc định: 20)")
    p.add_argument("--brand-min", type=int, default=1, help="Số lần chèn lời chào tối thiểu mỗi cụm (mặc định: 1)")
    p.add_argument("--brand-max", type=int, default=2, help="Số lần chèn lời chào tối đa mỗi cụm (mặc định: 2)")
    p.add_argument("--brand-seed", default=None, help="Seed cố định vị trí chèn ngẫu nhiên nếu cần")
    p.add_argument("--extra-watermark", action="append", default=[], help="Chuỗi watermark bổ sung cần lọc")
    p.add_argument("--overwrite", action="store_true", help="Tải lại cả tập đã có")
    p.add_argument("--merge", action="store_true", help="Gộp tất cả tập thành *_FULL.txt")
    p.add_argument("--info", action="store_true", help="Chỉ xem thông tin playlist/video, không tải")
    p.add_argument("--ai-edit", action="store_true", help="Gọi AI CLI lọc kỹ & tạo lời chào đa dạng cho kênh đích")
    p.add_argument("--ai-mode", choices=["edges", "full"], default="edges", help="Chế độ AI biên tập (mặc định: edges)")
    p.add_argument("--providers", default="codex,agy,claude", help="Thứ tự AI CLI (mặc định: codex,agy,claude)")
    p.add_argument("--ai-workers", type=int, default=2, help="Số tập AI xử lý song song")
    args = p.parse_args(argv)

    urls: list[str] = []
    if args.batch:
        with open(args.batch, "r", encoding="utf-8") as f:
            urls.extend(ln.strip() for ln in f if ln.strip() and not ln.strip().startswith("#"))
    if args.url:
        urls.insert(0, args.url)
    if not urls:
        p.print_help()
        return 1

    langs = tuple(x.strip() for x in args.lang.split(",") if x.strip()) or ("vi", "en")

    if args.info:
        fx = YouTubeFetcher(proxy=args.proxy)
        try:
            for u in urls:
                if not is_youtube_url(u):
                    print(f"⚠️  Không phải link YouTube: {u}")
                    continue
                parsed = parse_youtube_url(u)
                if parsed["playlist_id"] and not args.single:
                    pl = fx.fetch_playlist(u)
                    print(f"🎬 Playlist: {pl['title']} ({len(pl['videos'])} video)")
                    for i, v in enumerate(pl["videos"][:10], 1):
                        print(f"  {i:2d}. {v['title']} -> {v['url']}")
                    if len(pl["videos"]) > 10:
                        print(f"  ... còn {len(pl['videos']) - 10} video nữa ...")
                else:
                    tr = fx.fetch_video_transcript(u, langs=langs)
                    print(f"🎬 Video: {tr.get('title')} | Kênh: {tr.get('author')} | ok={tr.get('ok')} | đoạn={len(tr.get('paragraphs', []))}")
        finally:
            fx.close()
        return 0

    for u in urls:
        if not is_youtube_url(u):
            print(f"⚠️  Bỏ qua link không phải YouTube: {u}")
            continue
        res = crawl_youtube(
            u,
            start=args.start,
            end=args.end,
            output=args.output if len(urls) == 1 else None,
            proxy=args.proxy,
            delay=args.delay,
            overwrite=args.overwrite,
            merge=args.merge and not args.ai_edit,
            single_video=args.single,
            langs=langs,
            channel_name=args.channel_name,
            add_brand=not args.no_brand and not args.ai_edit,
            brand_window=args.brand_window,
            brand_min=args.brand_min,
            brand_max=args.brand_max,
            brand_seed=args.brand_seed,
            extra_watermarks=args.extra_watermark,
        )
        if args.ai_edit and res.get("ok") and res.get("out_dir"):
            cmd = [
                sys.executable,
                "-u",
                str(SCRIPT_DIR / "edit_youtube_script.py"),
                res["out_dir"],
                "--channel-name",
                args.channel_name,
                "--brand-window",
                str(args.brand_window),
                "--brand-min",
                str(args.brand_min),
                "--brand-max",
                str(args.brand_max),
                "--ai-mode",
                args.ai_mode,
                "--providers",
                args.providers,
                "--workers",
                str(args.ai_workers),
                "--force",
            ]
            if args.brand_seed is not None:
                cmd.extend(["--brand-seed", args.brand_seed])
            if args.no_brand:
                cmd.append("--no-brand")
            if args.merge:
                cmd.append("--rebuild-full")
            print("\n🤖 Đang chạy AI lọc lời dẫn nguồn & tạo lời chào đa dạng...")
            subprocess.run(cmd, check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
