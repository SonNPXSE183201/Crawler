#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CÀO TRUYỆN ĐA NGUỒN - dán link là tải, không cần copy/paste tay.

Ví dụ:
  python cao_truyen.py                                   # chế độ hỏi đáp
  python cao_truyen.py https://truyenfull.live/dau-pha-thuong-khung/
  python cao_truyen.py <link truyện> --start 1 --end 200 --merge
  python cao_truyen.py <link CHƯƠNG 1> --start 1         # web không có danh sách -> đi theo nút "Chương sau"
  python cao_truyen.py --batch ds_link.txt               # nhiều truyện, mỗi dòng 1 link
  python cao_truyen.py <link> --info                     # chỉ xem tên truyện + số chương
  python cao_truyen.py <link> --browser --show-browser   # web khó (captcha) -> mở Chrome thật
"""

import os
import re
import sys
import argparse
import warnings
import subprocess

warnings.filterwarnings("ignore")
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from novel_tool.engine import crawl
from novel_tool.fetcher import Fetcher
from novel_tool.sites import BUILTIN_RULES
from novel_tool import youtube_cleaner as YC
from novel_tool.youtube import YouTubeFetcher, crawl_youtube, is_youtube_url, parse_youtube_url
from novel_tool.zh_translator import has_raw_chinese_chapters

RAW_ZH_HOST_RE = re.compile(r"(69shu|uukanshu|piaotia|ptwxz|qidian|biquge|shuquge|xbiquge|zongheng)", re.IGNORECASE)


def ask(msg, default=None):
    v = input(msg).strip()
    return v if v else default


def _post_process(out_dir, clean=False, polish=False, merge=False, providers="agy,codex,claude", polish_workers=2, polish_limit=0):
    """Chạy hậu xử lý sau khi cào xong: lọc lặp/watermark và/hoặc biên tập mượt các chương convert."""
    if not out_dir or (not clean and not polish):
        return
    root_dir = os.path.dirname(os.path.abspath(__file__))
    if polish:
        script = os.path.join(root_dir, "scripts", "polish_convert.py")
        cmd = [
            sys.executable, "-u", script, out_dir,
            "--clean-first",
            "--providers", providers,
            "--workers", str(polish_workers),
        ]
        if polish_limit > 0:
            cmd.extend(["--limit", str(polish_limit)])
        if merge:
            cmd.append("--rebuild-full")
        print("\n✨ Đang lọc lặp & biên tập mượt các chương bản convert qua CLI...")
        subprocess.run(cmd, check=False)
    elif clean:
        script = os.path.join(root_dir, "scripts", "clean_chapters.py")
        cmd = [sys.executable, "-u", script, out_dir]
        if merge:
            cmd.append("--rebuild-full")
        print("\n🧹 Đang lọc lặp tiêu đề, đoạn lặp và watermark...")
        subprocess.run(cmd, check=False)


def _post_process_youtube(out_dir, merge=False, channel_name=YC.DEFAULT_CHANNEL_NAME, add_brand=True,
                          brand_window=20, brand_min=1, brand_max=2, brand_seed=None,
                          ai_mode="edges", providers="codex,agy,claude", polish_workers=2, polish_limit=0):
    """Dùng AI CLI lọc lời chào/quảng cáo kênh nguồn và chèn lời chào đa dạng ngẫu nhiên 1-2 lần/20 chương."""
    if not out_dir:
        return
    root_dir = os.path.dirname(os.path.abspath(__file__))
    script = os.path.join(root_dir, "scripts", "edit_youtube_script.py")
    cmd = [
        sys.executable, "-u", script, out_dir,
        "--channel-name", channel_name,
        "--brand-window", str(brand_window),
        "--brand-min", str(brand_min),
        "--brand-max", str(brand_max),
        "--ai-mode", ai_mode,
        "--providers", providers,
        "--workers", str(polish_workers),
        "--force",
    ]
    if brand_seed is not None:
        cmd.extend(["--brand-seed", str(brand_seed)])
    if polish_limit > 0:
        cmd.extend(["--limit", str(polish_limit)])
    if not add_brand:
        cmd.append("--no-brand")
    if merge:
        cmd.append("--rebuild-full")
    print(f"\n✨ Đang dùng AI lọc lời dẫn kênh cũ & chèn ngẫu nhiên 1-2 lời chào '{channel_name}' / {brand_window} chương...")
    subprocess.run(cmd, check=False)


def _post_process_zh(out_dir, merge=False, genre="đô thị, hiện đại", codex_model="gpt-6-luna",
                     effort="low", workers=4, limit=0, batch_size=20, seed_vi_dir=None, wait_quota_min=0):
    """Dịch truyện raw tiếng Trung -> tiếng Việt CHỈ DÙNG Codex CLI (không fallback agy/claude)."""
    if not out_dir:
        return
    root_dir = os.path.dirname(os.path.abspath(__file__))
    script = os.path.join(root_dir, "scripts", "translate_raw_zh.py")
    cmd = [
        sys.executable, "-u", script, out_dir,
        "--codex-model", codex_model,
        "--effort", effort,
        "--genre", genre,
        "--batch-size", str(batch_size),
        "--workers", str(workers),
        "--wait-quota-min", str(wait_quota_min),
    ]
    if limit > 0:
        cmd.extend(["--limit", str(limit)])
    if seed_vi_dir:
        cmd.extend(["--seed-vi-dir", seed_vi_dir])
    if merge:
        cmd.append("--rebuild-full")
    print(f"\n🌐 Đang dịch truyện raw Trung -> Việt bằng Codex CLI ({codex_model}, effort={effort})...")
    subprocess.run(cmd, check=False)


def interactive():
    print("=" * 64)
    print("📚 TOOL CÀO TRUYỆN ĐA NGUỒN")
    print("   Hỗ trợ sẵn:", ", ".join(sorted({r.get('name', k) for k, r in BUILTIN_RULES.items() if 'name' in r})), "+ YouTube (Script/Phụ đề) + Dịch raw Trung -> Việt (Codex CLI)")
    print("   + Web khác: tự nhận diện nội dung & nút 'Chương sau'")
    print("=" * 64)
    print("👉 Dán link TRANG TRUYỆN (có danh sách chương) hoặc link 1 CHƯƠNG để bắt đầu.")
    print("   Muốn cào nhiều truyện: dán nhiều link, mỗi link 1 dòng, dòng trống để kết thúc.")
    urls = []
    while True:
        u = input(f"Link {len(urls) + 1}: ").strip()
        if not u:
            if urls:
                break
            continue
        urls.append(u)

    start = int(ask("\nChương BẮT ĐẦU (Enter = 1): ", "1"))
    end_s = ask("Chương KẾT THÚC (Enter = đến hết): ", "")
    end = int(end_s) if end_s and end_s.isdigit() else None

    print("\nTốc độ:")
    print("  1. Tự động theo từng web (khuyên dùng)")
    print("  2. An toàn (1 luồng, nghỉ 1.5s) - web hay chặn IP")
    print("  3. Nhanh (8 luồng, nghỉ 0.1s)")
    sp = ask("Chọn (Enter = 1): ", "1")
    workers, delay = {"2": (1, 1.5), "3": (8, 0.1)}.get(sp, (None, None))

    merge = ask("\nGộp tất cả chương thành 1 file FULL để biên tập? (y/N): ", "n").lower() == "y"
    clean_only = ask("Lọc lặp tiêu đề/đoạn & watermark sau khi cào? (Y/n): ", "y").lower() != "n"
    polish = ask("Tự động phát hiện & dịch mượt các chương bản convert bằng CLI sau khi cào? (y/N): ", "n").lower() == "y"
    has_zh_hint = any((not is_youtube_url(u)) and RAW_ZH_HOST_RE.search(u) for u in urls)
    zh_prompt = (
        "Dịch raw tiếng Trung -> tiếng Việt bằng Codex CLI (khóa tên nhân vật/địa danh, không fallback)? (Y/n): "
        if has_zh_hint
        else "Dịch raw tiếng Trung -> tiếng Việt bằng Codex CLI nếu truyện là bản Trung? (y/N): "
    )
    translate_zh = ask(zh_prompt, "y" if has_zh_hint else "n").lower() == "y"
    zh_genre = "đô thị, hiện đại"
    zh_workers = 4
    if translate_zh:
        zh_genre = ask("  Thể loại truyện để giữ đúng xưng hô (Enter = đô thị, hiện đại): ", "đô thị, hiện đại")
        w_in = ask("  Số luồng Codex dịch song song (Enter = 4): ", "4")
        zh_workers = int(w_in) if w_in.isdigit() and int(w_in) > 0 else 4
    overwrite = ask("Tải lại & ghi đè chương đã có? (y/N): ", "n").lower() == "y"
    proxy = ask("Proxy (Enter nếu không dùng): ", None)

    has_yt = any(is_youtube_url(u) for u in urls)
    yt_channel = YC.DEFAULT_CHANNEL_NAME
    yt_add_brand = True
    yt_single = False
    yt_ai_mode = "edges"
    if has_yt:
        ch_in = ask(f"\n[YouTube] Tên kênh chèn lời chào (1-2 lần ngẫu nhiên/20 chương; Enter = {YC.DEFAULT_CHANNEL_NAME}, 'none' = chỉ lọc): ", YC.DEFAULT_CHANNEL_NAME)
        if ch_in.lower() in {"none", "khong", "no", "-"}:
            yt_add_brand = False
            yt_channel = ""
        else:
            yt_channel = ch_in
        if any(parse_youtube_url(u)["playlist_id"] for u in urls if is_youtube_url(u)):
            yt_single = ask("[YouTube] Link có playlist, cào cả playlist? (Y/n): ", "y").lower() == "n"
        if polish:
            m_in = ask("[YouTube] Chế độ AI (1 = Lọc rìa/nghi vấn + lời chào 1-2 lần/20 chương [nhanh], 2 = Hiệu đính toàn tập) [Enter = 1]: ", "1")
            yt_ai_mode = "full" if m_in == "2" else "edges"

    fx = Fetcher(mode="auto", proxy=proxy)
    try:
        for u in urls:
            if is_youtube_url(u):
                res = crawl_youtube(
                    u, start=start, end=end, delay=delay if delay is not None else 0.6,
                    overwrite=overwrite, merge=merge and not polish, proxy=proxy,
                    single_video=yt_single, channel_name=yt_channel or YC.DEFAULT_CHANNEL_NAME,
                    add_brand=yt_add_brand and not polish,
                )
                if polish and res and res.get("ok") and res.get("out_dir"):
                    _post_process_youtube(
                        res["out_dir"], merge=merge,
                        channel_name=yt_channel or YC.DEFAULT_CHANNEL_NAME,
                        add_brand=yt_add_brand, ai_mode=yt_ai_mode,
                    )
            else:
                res = crawl(u, start=start, end=end, workers=workers, delay=delay, overwrite=overwrite, merge=merge, fetcher=fx)
                if res and res.get("ok") and res.get("out_dir"):
                    is_zh = has_raw_chinese_chapters(res["out_dir"])
                    if translate_zh or (is_zh and ask("\n🌐 Phát hiện chương raw tiếng Trung! Dịch sang tiếng Việt bằng Codex CLI ngay? (Y/n): ", "y").lower() != "n"):
                        _post_process_zh(res["out_dir"], merge=merge, genre=zh_genre, workers=zh_workers)
                    else:
                        _post_process(res["out_dir"], clean=clean_only, polish=polish, merge=merge)
    finally:
        fx.close()


def main():
    p = argparse.ArgumentParser(description="Cào truyện từ nhiều web, lưu Chuong_xxxx.txt")
    p.add_argument("url", nargs="?", help="Link truyện hoặc link chương")
    p.add_argument("--batch", help="File .txt chứa nhiều link (mỗi dòng 1 link)")
    p.add_argument("--start", type=int, default=1)
    p.add_argument("--end", type=int, default=None)
    p.add_argument("--workers", type=int, default=None, help="Số luồng (mặc định theo từng web)")
    p.add_argument("--delay", type=float, default=None, help="Giây nghỉ giữa các request (mặc định theo từng web)")
    p.add_argument("--output", help="Thư mục lưu (mặc định output/<Tên truyện>)")
    p.add_argument("--proxy", help="vd http://127.0.0.1:8080 hoặc socks5://127.0.0.1:1080")
    p.add_argument("--browser", action="store_true", help="Luôn dùng Chrome thật (web chặn bot nặng / dùng JavaScript)")
    p.add_argument("--http", action="store_true", help="Chỉ dùng HTTP, không bao giờ mở trình duyệt")
    p.add_argument("--show-browser", action="store_true", help="Hiện cửa sổ Chrome (để tự bấm captcha/đăng nhập)")
    p.add_argument("--chapter", action="store_true", help="Coi link là 1 chương, đi theo nút 'Chương sau'")
    p.add_argument("--merge", action="store_true", help="Gộp các chương thành 1 file FULL")
    p.add_argument("--clean", action="store_true", help="Lọc lặp tiêu đề/đoạn và watermark ngay sau khi cào xong")
    p.add_argument("--polish", action="store_true", help="Tự động lọc lặp, phát hiện và dịch mượt chương convert qua CLI sau khi cào")
    p.add_argument("--providers", default="agy,codex,claude", help="Thứ tự CLI khi dùng --polish (mặc định: agy,codex,claude)")
    p.add_argument("--polish-workers", type=int, default=2, help="Số luồng biên tập khi dùng --polish (mặc định: 2)")
    p.add_argument("--polish-limit", type=int, default=0, help="Giới hạn số chương biên tập mỗi lần chạy (0 = tất cả)")
    p.add_argument("--overwrite", action="store_true", help="Tải lại cả chương đã có")
    p.add_argument("--info", action="store_true", help="Chỉ xem thông tin truyện, không tải")
    p.add_argument("--channel-name", default=YC.DEFAULT_CHANNEL_NAME, help="Tên kênh thay thế lời chào khi cào YouTube")
    p.add_argument("--no-brand", action="store_true", help="YouTube: chỉ lọc kênh nguồn, không chèn lời chào kênh mới")
    p.add_argument("--brand-window", type=int, default=20, help="YouTube: số chương mỗi cụm chèn lời chào (mặc định: 20)")
    p.add_argument("--brand-min", type=int, default=1, help="YouTube: tối thiểu số lời chào mỗi cụm (mặc định: 1)")
    p.add_argument("--brand-max", type=int, default=2, help="YouTube: tối đa số lời chào mỗi cụm (mặc định: 2)")
    p.add_argument("--single", action="store_true", help="YouTube: chỉ tải 1 video, bỏ qua playlist")
    p.add_argument("--lang", default="vi,en", help="YouTube: thứ tự ngôn ngữ phụ đề (mặc định: vi,en)")
    p.add_argument("--ai-mode", choices=["edges", "full"], default="edges", help="YouTube AI mode khi bật --polish")
    p.add_argument("--translate-zh", action="store_true", help="Dịch truyện raw tiếng Trung -> Việt CHỈ DÙNG Codex CLI sau khi cào")
    p.add_argument("--zh-genre", default="đô thị, hiện đại", help="Thể loại truyện khi dùng --translate-zh")
    p.add_argument("--zh-workers", type=int, default=4, help="Số luồng Codex khi dùng --translate-zh (mặc định: 4)")
    p.add_argument("--zh-limit", type=int, default=0, help="Giới hạn số chương dịch mỗi lần chạy (0 = tất cả)")
    p.add_argument("--zh-batch-size", type=int, default=20, help="Số chương mỗi lô khóa từ điển (mặc định: 20)")
    p.add_argument("--codex-model", default="gpt-6-luna", help="Model Codex CLI khi dùng --translate-zh (mặc định: gpt-6-luna)")
    p.add_argument("--effort", default="low", help="Mức effort cho Codex CLI (mặc định: low)")
    p.add_argument("--seed-vi-dir", default=None, help="Thư mục truyện Việt có sẵn để tham khảo âm tên nhân vật")
    p.add_argument("--wait-quota-min", type=int, default=0, help="Phút chờ nếu Codex chạm hạn mức 5h (0 = dừng an toàn để resume)")
    a = p.parse_args()

    if not a.url and not a.batch:
        interactive()
        return

    urls = []
    if a.batch:
        with open(a.batch, "r", encoding="utf-8") as f:
            urls = [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]
    if a.url:
        urls.insert(0, a.url)

    langs = tuple(x.strip() for x in a.lang.split(",") if x.strip()) or ("vi", "en")
    yt_providers = "codex,agy,claude" if a.providers == "agy,codex,claude" else a.providers

    mode = "browser" if a.browser else ("http" if a.http else "auto")
    fx = Fetcher(mode=mode, proxy=a.proxy, show_browser=a.show_browser)
    try:
        for u in urls:
            if is_youtube_url(u):
                if a.info:
                    yfx = YouTubeFetcher(proxy=a.proxy)
                    try:
                        parsed = parse_youtube_url(u)
                        if parsed["playlist_id"] and not a.single:
                            pl = yfx.fetch_playlist(u)
                            print(f"🎬 Playlist: {pl['title']} ({len(pl['videos'])} video)")
                            for idx, v in enumerate(pl["videos"][:10], 1):
                                print(f"   {idx}. {v['title']} -> {v['url']}")
                        else:
                            tr = yfx.fetch_video_transcript(u, langs=langs)
                            print(f"🎬 Video: {tr.get('title')} | Kênh: {tr.get('author')} | ok={tr.get('ok')} | đoạn={len(tr.get('paragraphs', []))}")
                    finally:
                        yfx.close()
                    continue

                res = crawl_youtube(
                    u, start=a.start, end=a.end,
                    output=a.output if len(urls) == 1 else None,
                    proxy=a.proxy, delay=a.delay if a.delay is not None else 0.6,
                    overwrite=a.overwrite, merge=a.merge and not a.polish,
                    single_video=a.single, langs=langs,
                    channel_name=a.channel_name, add_brand=not a.no_brand and not a.polish,
                    brand_window=a.brand_window, brand_min=a.brand_min, brand_max=a.brand_max,
                )
                if a.polish and res and res.get("ok") and res.get("out_dir"):
                    _post_process_youtube(
                        res["out_dir"], merge=a.merge, channel_name=a.channel_name,
                        add_brand=not a.no_brand,
                        brand_window=a.brand_window, brand_min=a.brand_min, brand_max=a.brand_max,
                        ai_mode=a.ai_mode,
                        providers=yt_providers, polish_workers=a.polish_workers,
                        polish_limit=a.polish_limit,
                    )
            else:
                res = crawl(u, start=a.start, end=a.end, workers=a.workers, delay=a.delay,
                            output=a.output if len(urls) == 1 else None, overwrite=a.overwrite, merge=a.merge,
                            chapter_mode=True if a.chapter else None, info_only=a.info, fetcher=fx)
                if not a.info and res and res.get("ok") and res.get("out_dir"):
                    if a.translate_zh:
                        _post_process_zh(
                            res["out_dir"],
                            merge=a.merge,
                            genre=a.zh_genre,
                            codex_model=a.codex_model,
                            effort=a.effort,
                            workers=a.zh_workers,
                            limit=a.zh_limit,
                            batch_size=a.zh_batch_size,
                            seed_vi_dir=a.seed_vi_dir,
                            wait_quota_min=a.wait_quota_min,
                        )
                    else:
                        _post_process(
                            res["out_dir"],
                            clean=a.clean,
                            polish=a.polish,
                            merge=a.merge,
                            providers=a.providers,
                            polish_workers=a.polish_workers,
                            polish_limit=a.polish_limit,
                        )
    finally:
        fx.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n⏹️  Đã dừng.")
