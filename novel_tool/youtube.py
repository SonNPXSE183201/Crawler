# -*- coding: utf-8 -*-
"""
Bộ cào phụ đề/script từ video và playlist YouTube không cần yt-dlp hay API key ngoài.

Dùng `curl_cffi` + YouTube Innertube JSON (`player`, `next`, `browse`) và HTML fallback để:
  - Tách link video / link playlist YouTube.
  - Tải toàn bộ danh sách video trong playlist (có hỗ trợ continuation > 200 video).
  - Tải track phụ đề/ASR chuẩn tiếng Việt (hoặc ngôn ngữ chỉ định) dạng `json3`.
  - Tái tạo đoạn văn bản hoàn chỉnh từ các phân đoạn timestamp ngắn 3-5 giây.
  - Lưu vào `output/<Tên>_YT/` kèm backup thô (`_raw_youtube/`), báo cáo lọc watermark và file gộp FULL.
"""

from __future__ import annotations

import html
import json
import os
import re
import time
import unicodedata
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from curl_cffi import requests as cffi_requests
from tqdm import tqdm

from . import youtube_cleaner as YC
from .sites import ROOT

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
NON_SPEECH_RE = re.compile(
    r"\[(?:âm nhạc|music|tiếng vỗ tay|vỗ tay|applause|laughter|tiếng cười|cười khẽ|cười|nhạc|bgm|hắng giọng|thở dài|ho)\]",
    re.IGNORECASE,
)
PLAYLIST_NUM_RE = re.compile(r"\b(?:tập|phần|tap|phan|part|ep)\s*(\d+)\b", re.IGNORECASE)


def is_youtube_url(url: str) -> bool:
    """Kiểm tra URL có thuộc YouTube hay không."""
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return False
    host = (urlparse(u).hostname or "").lower()
    return host in YOUTUBE_HOSTS or host.endswith(".youtube.com")


def parse_youtube_url(url: str) -> dict:
    """Tách video_id và playlist_id từ mọi dạng URL YouTube phổ biến."""
    p = urlparse((url or "").strip())
    host = (p.hostname or "").lower()
    qs = parse_qs(p.query)
    parts = [seg for seg in p.path.split("/") if seg]

    video_id = ""
    if host == "youtu.be" and parts:
        video_id = parts[0]
    elif parts and parts[0] in {"shorts", "live", "embed", "v"} and len(parts) >= 2:
        video_id = parts[1]
    elif "v" in qs and qs["v"]:
        video_id = qs["v"][0]
    if video_id and not VIDEO_ID_RE.match(video_id):
        video_id = ""

    playlist_id = qs.get("list", [""])[0]
    # Bỏ qua danh sách mix tự động (RD...) nếu đã có video_id cụ thể
    if playlist_id.startswith("RD") and video_id and "/playlist" not in p.path:
        playlist_id = ""

    return {
        "video_id": video_id,
        "playlist_id": playlist_id,
        "is_playlist": bool(playlist_id),
    }


def _clean_seg_text(raw: str) -> str:
    txt = html.unescape(raw or "")
    txt = NON_SPEECH_RE.sub(" ", txt)
    txt = txt.replace("\n", " ").replace("\r", " ")
    return re.sub(r"\s+", " ", txt).strip()


def segments_to_paragraphs(segments: list[tuple[int, str]], target_chars: int = 550) -> list[str]:
    """Gom các đoạn phụ đề 3-5 giây thành câu hoàn chỉnh và chia đoạn văn dễ đọc."""
    cleaned = [(ms, _clean_seg_text(txt)) for ms, txt in segments]
    cleaned = [(ms, txt) for ms, txt in cleaned if txt]
    if not cleaned:
        return []

    sentences: list[str] = []
    buf: list[str] = []
    prev_ms: int | None = None

    for ms, txt in cleaned:
        gap_ms = (ms - prev_ms) if prev_ms is not None else 0
        if buf and gap_ms >= 3500:
            joined = " ".join(buf).strip()
            if joined and joined[-1] not in ".!?…\"”":
                joined += "."
            sentences.append(joined)
            buf = []
        buf.append(txt)
        prev_ms = ms
        if txt[-1] in ".!?…":
            sentences.append(" ".join(buf).strip())
            buf = []

    if buf:
        joined = " ".join(buf).strip()
        if joined and joined[-1] not in ".!?…\"”":
            joined += "."
        sentences.append(joined)

    # Tách nhỏ nếu 1 đoạn không chấm câu quá dài thành từng câu thực tế
    normalized_sents: list[str] = []
    for s in sentences:
        parts = YC.split_sentences(s)
        normalized_sents.extend(parts if parts else [s])

    paragraphs: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for sent in normalized_sents:
        s_len = len(sent)
        if cur and (cur_len + 1 + s_len > target_chars and cur_len >= 260):
            paragraphs.append(" ".join(cur).strip())
            cur = [sent]
            cur_len = s_len
        else:
            cur.append(sent)
            cur_len += (1 if cur_len else 0) + s_len
    if cur:
        paragraphs.append(" ".join(cur).strip())
    return paragraphs


def _extract_json_after(text: str, marker: str) -> dict:
    idx = text.find(marker)
    if idx == -1:
        return {}
    sub = text[idx + len(marker):].lstrip()
    try:
        obj, _ = json.JSONDecoder().raw_decode(sub)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _extract_runs_text(obj: dict | None) -> str:
    if not isinstance(obj, dict):
        return ""
    if obj.get("simpleText"):
        return str(obj["simpleText"]).strip()
    runs = obj.get("runs")
    if isinstance(runs, list):
        return "".join(str(x.get("text", "")) for x in runs if isinstance(x, dict)).strip()
    return ""


def _collect_playlist_items(data: dict) -> tuple[list[dict], str | None, str]:
    items: list[dict] = []
    seen: set[str] = set()
    continuation: str | None = None
    title = ""

    def walk(node):
        nonlocal continuation, title
        if isinstance(node, dict):
            for header_key in ("playlistHeaderRenderer", "playlistMetadataRenderer"):
                if header_key in node and isinstance(node[header_key], dict) and not title:
                    hdr = node[header_key]
                    cand = hdr.get("title")
                    if isinstance(cand, str):
                        title = cand.strip()
                    elif isinstance(cand, dict):
                        title = _extract_runs_text(cand)
            if "playlist" in node and isinstance(node["playlist"], dict) and not title:
                cand = node["playlist"].get("title")
                if isinstance(cand, str) and cand.strip():
                    title = cand.strip()
                elif isinstance(cand, dict):
                    title = _extract_runs_text(cand)

            for r_key in ("playlistPanelVideoRenderer", "playlistVideoRenderer"):
                if r_key in node and isinstance(node[r_key], dict):
                    v = node[r_key]
                    vid = v.get("videoId") or ""
                    if vid and vid not in seen:
                        seen.add(vid)
                        t = _extract_runs_text(v.get("title")) or vid
                        items.append(
                            {
                                "video_id": vid,
                                "title": t,
                                "url": f"https://www.youtube.com/watch?v={vid}",
                            }
                        )

            if "continuationCommand" in node and isinstance(node["continuationCommand"], dict) and not continuation:
                tok = node["continuationCommand"].get("token")
                if tok:
                    continuation = tok

            for val in node.values():
                walk(val)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    return items, continuation, title


def _sort_playlist_videos(videos: list[dict]) -> tuple[list[dict], bool]:
    """Tự sắp xếp lại playlist bị xếp ngược hoặc lệch thứ tự Phần/Tập."""
    if len(videos) < 2:
        return videos, False
    numbered: list[tuple[int, int, dict]] = []
    unnumbered: list[dict] = []
    for idx, v in enumerate(videos):
        title = v.get("title") or ""
        rng = YC.parse_chapter_range(title)
        if rng:
            num = rng[0]
        else:
            m = PLAYLIST_NUM_RE.search(unicodedata.normalize("NFC", title))
            num = int(m.group(1)) if m else None
        if num is not None:
            numbered.append((num, idx, v))
        else:
            unnumbered.append(v)

    distinct_nums = {x[0] for x in numbered}
    if len(numbered) < max(2, int(len(videos) * 0.70)) or len(distinct_nums) < len(numbered) * 0.70:
        return videos, False

    raw_seq = [x[0] for x in numbered]
    if raw_seq == sorted(raw_seq):
        return videos, False

    numbered_sorted = [x[2] for x in sorted(numbered, key=lambda item: (item[0], item[1]))]
    return numbered_sorted + unnumbered, True


class YouTubeFetcher:
    """Trình tải thông tin playlist và phụ đề video YouTube qua curl_cffi + Innertube."""

    def __init__(self, proxy: str | None = None, log=print):
        self.sess = cffi_requests.Session(impersonate="chrome")
        if proxy:
            self.sess.proxies = {"http": proxy, "https": proxy}
        self.log = log
        self._api_key: str | None = None
        self._headers = {
            "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
        }

    def close(self) -> None:
        try:
            self.sess.close()
        except Exception:
            pass

    def _get(self, url: str, timeout: int = 25):
        return self.sess.get(url, headers=self._headers, timeout=timeout)

    def _ensure_api_key(self, sample_url: str = "https://www.youtube.com/") -> str:
        if self._api_key:
            return self._api_key
        r = self._get(sample_url, timeout=25)
        m = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', r.text)
        if not m and sample_url != "https://www.youtube.com/":
            r = self._get("https://www.youtube.com/", timeout=25)
            m = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', r.text)
        if not m:
            raise RuntimeError("Không tìm thấy INNERTUBE_API_KEY từ trang YouTube")
        self._api_key = m.group(1)
        return self._api_key

    def _innertube(self, endpoint: str, payload: dict, api_key: str, timeout: int = 25) -> dict:
        r = self.sess.post(
            f"https://www.youtube.com/youtubei/v1/{endpoint}?key={api_key}",
            json=payload,
            headers=self._headers,
            timeout=timeout,
        )
        r.raise_for_status()
        return r.json()

    def fetch_playlist(self, url_or_id: str) -> dict:
        """Lấy tiêu đề playlist và danh sách toàn bộ video theo thứ tự."""
        parsed = parse_youtube_url(url_or_id) if is_youtube_url(url_or_id) else {"playlist_id": url_or_id.strip()}
        pl_id = parsed.get("playlist_id") or ""
        if not pl_id:
            raise ValueError(f"Không tìm thấy playlist ID hợp lệ trong: {url_or_id}")

        pl_url = f"https://www.youtube.com/playlist?list={pl_id}"
        r = self._get(pl_url, timeout=25)
        m_key = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', r.text)
        api_key = m_key.group(1) if m_key else self._ensure_api_key(pl_url)

        init_data = _extract_json_after(r.text, "ytInitialData =")
        items, cont, title = _collect_playlist_items(init_data)

        # Lấy bằng /youtubei/v1/next (ổn định nhất cho playlist đầy đủ trên YouTube 2025/2026)
        try:
            nxt = self._innertube(
                "next",
                {
                    "context": {"client": {"clientName": "WEB", "clientVersion": "2.20250101.00.00", "hl": "vi", "gl": "VN"}},
                    "playlistId": pl_id,
                },
                api_key,
            )
            nxt_items, nxt_cont, nxt_title = _collect_playlist_items(nxt)
            if len(nxt_items) >= len(items):
                items, cont = nxt_items, nxt_cont
            if nxt_title and not title:
                title = nxt_title
            pages = 0
            while cont and pages < 20:
                pages += 1
                more = self._innertube(
                    "next",
                    {
                        "context": {"client": {"clientName": "WEB", "clientVersion": "2.20250101.00.00", "hl": "vi", "gl": "VN"}},
                        "continuation": cont,
                    },
                    api_key,
                )
                more_items, new_cont, _ = _collect_playlist_items(more)
                seen = {v["video_id"] for v in items}
                added = 0
                for it in more_items:
                    if it["video_id"] not in seen:
                        seen.add(it["video_id"])
                        items.append(it)
                        added += 1
                if not added or new_cont == cont:
                    break
                cont = new_cont
        except Exception:
            pass

        # Fallback cuối nếu vẫn trống: ANDROID browse VL<playlist_id>
        if not items:
            br = self._innertube(
                "browse",
                {
                    "context": {"client": {"clientName": "ANDROID", "clientVersion": "20.10.38", "hl": "vi", "gl": "VN"}},
                    "browseId": f"VL{pl_id}",
                },
                api_key,
            )
            br_items, _, br_title = _collect_playlist_items(br)
            items = br_items
            title = title or br_title

        items, reordered = _sort_playlist_videos(items)
        if reordered:
            self.log(f"🔀 Phát hiện playlist xếp ngược/lệch thứ tự -> đã tự sắp lại đúng thứ tự ({len(items)} video).")

        return {
            "playlist_id": pl_id,
            "url": pl_url,
            "title": title or f"YouTube_{pl_id}",
            "videos": items,
        }

    def _pick_track(self, tracks: list[dict], langs: tuple[str, ...]) -> dict | None:
        if not tracks:
            return None
        for lang in langs:
            manual = [t for t in tracks if t.get("languageCode", "").lower().startswith(lang.lower()) and t.get("kind") != "asr"]
            if manual:
                return manual[0]
            asr = [t for t in tracks if t.get("languageCode", "").lower().startswith(lang.lower())]
            if asr:
                return asr[0]
        manual_any = [t for t in tracks if t.get("kind") != "asr"]
        return manual_any[0] if manual_any else tracks[0]

    def fetch_video_transcript(self, url_or_id: str, langs: tuple[str, ...] = ("vi", "en")) -> dict:
        """Tải metadata + toàn bộ phụ đề timed text cho 1 video YouTube."""
        vid = url_or_id.strip()
        if is_youtube_url(vid):
            vid = parse_youtube_url(vid).get("video_id") or ""
        if not VIDEO_ID_RE.match(vid):
            return {"ok": False, "video_id": vid, "error": f"Video ID không hợp lệ: {url_or_id}"}

        watch_url = f"https://www.youtube.com/watch?v={vid}"
        html_pr: dict = {}

        # Thử Innertube ANDROID trước (tái dùng API key đã cache để tránh gọi HTML watch lặp lại)
        pr: dict = {}
        try:
            api_key = self._api_key or self._ensure_api_key(watch_url)
            pr = self._innertube(
                "player",
                {
                    "context": {"client": {"clientName": "ANDROID", "clientVersion": "20.10.38", "hl": "vi", "gl": "VN"}},
                    "videoId": vid,
                },
                api_key,
                timeout=25,
            )
        except Exception as e:
            if not self._api_key:
                return {"ok": False, "video_id": vid, "url": watch_url, "error": f"Lỗi mở video: {e}"}
            pr = {}

        tracks = pr.get("captions", {}).get("playerCaptionsTracklistRenderer", {}).get("captionTracks", [])
        if not tracks:
            try:
                watch_resp = self._get(watch_url, timeout=25)
                m_key = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', watch_resp.text)
                if m_key:
                    self._api_key = m_key.group(1)
                html_pr = _extract_json_after(watch_resp.text, "ytInitialPlayerResponse =")
            except Exception as e:
                if not pr:
                    return {"ok": False, "video_id": vid, "url": watch_url, "error": f"Lỗi mở video: {e}"}
                html_pr = {}
            if html_pr:
                tracks = html_pr.get("captions", {}).get("playerCaptionsTracklistRenderer", {}).get("captionTracks", [])
                if not pr:
                    pr = html_pr

        vd = pr.get("videoDetails") or html_pr.get("videoDetails") or {}
        title = (vd.get("title") or "").strip() or vid
        author = (vd.get("author") or "").strip()
        length_seconds = int(vd.get("lengthSeconds") or 0)

        track = self._pick_track(tracks, langs)
        if not track or not track.get("baseUrl"):
            return {
                "ok": False,
                "video_id": vid,
                "url": watch_url,
                "title": title,
                "author": author,
                "error": "Video này không có phụ đề/bản ghi lời nói (CC/ASR)",
            }

        p = urlparse(track["baseUrl"])
        qs = parse_qs(p.query)
        qs["fmt"] = ["json3"]
        sub_url = urlunparse(p._replace(query=urlencode(qs, doseq=True)))

        sr = None
        for attempt, wait_s in enumerate((5, 15, 30, 0)):
            sr = self._get(sub_url, timeout=30)
            if sr.status_code == 200 and sr.text.strip():
                break
            if attempt < 3 and (sr.status_code == 429 or 500 <= sr.status_code < 600 or not sr.text.strip()):
                time.sleep(wait_s)
            else:
                break
        if sr is None or sr.status_code != 200 or not sr.text.strip():
            code = sr.status_code if sr is not None else "unknown"
            return {"ok": False, "video_id": vid, "url": watch_url, "title": title, "author": author, "error": f"Lỗi tải phụ đề HTTP {code}"}

        data = sr.json()
        segments: list[tuple[int, str]] = []
        for ev in data.get("events", []):
            segs = ev.get("segs")
            if not segs:
                continue
            txt = "".join(s.get("utf8", "") for s in segs).replace("\n", " ").strip()
            if txt:
                segments.append((int(ev.get("tStartMs") or 0), txt))

        raw_paragraphs = segments_to_paragraphs(segments)
        return {
            "ok": True,
            "video_id": vid,
            "url": watch_url,
            "title": title,
            "author": author,
            "channel_id": vd.get("channelId", ""),
            "length_seconds": length_seconds,
            "lang": track.get("languageCode", ""),
            "is_asr": track.get("kind") == "asr",
            "segments": segments,
            "paragraphs": raw_paragraphs,
        }


def _clean_dirname(name: str) -> str:
    s = re.sub(r'[\\/*?:"<>|\r\n\t]', "", name or "").strip().rstrip(".")
    return (s[:110] or "YouTube_Script").strip()


def _infer_novel_name(playlist_title: str, video_title: str = "") -> str:
    raw = (playlist_title or video_title or "YouTube_Script").strip()
    parts = [p.strip() for p in re.split(r"\s+[-–|]\s+", raw) if p.strip()]
    if parts:
        base = parts[0]
        base = re.sub(r"\s+Tập\s+\d+.*$", "", base, flags=re.IGNORECASE).strip()
        if base:
            return base
    return raw


def _chapter_path(out_dir: str, n: int) -> str:
    return os.path.join(out_dir, f"Chuong_{n:04d}.txt")


def _raw_chapter_path(out_dir: str, n: int) -> str:
    return os.path.join(out_dir, "_raw_youtube", "chapters", f"Chuong_{n:04d}.txt")


def _raw_video_path(out_dir: str, idx: int, video_id: str) -> str:
    return os.path.join(out_dir, "_raw_youtube", f"Video_{idx:04d}_{video_id}_raw.txt")


def merge_youtube_files(out_dir: str, title: str, start: int, end: int) -> tuple[str, int]:
    """Gộp các file Chuong_XXXX.txt vào *_C<start>-<end>_FULL.txt (tương thích chuẩn novel_tool)."""
    path = os.path.join(out_dir, f"{_clean_dirname(title)}_C{start}-{end}_FULL.txt")
    count = 0
    with open(path, "w", encoding="utf-8") as out:
        for n in range(start, end + 1):
            p = _chapter_path(out_dir, n)
            if os.path.exists(p):
                with open(p, "r", encoding="utf-8") as fh:
                    out.write(fh.read().rstrip() + "\n\n\n")
                count += 1
    return path, count


def _resolve_video_chapter_bounds(
    idx: int,
    title: str,
    next_ch: int,
    clean_paras: list[str] | None = None,
    chars_per_chapter: int = 6500,
) -> tuple[int, int | None]:
    """Xác định khoảng chương cho mỗi video từ tiêu đề hoặc thứ tự kế tiếp."""
    rng = YC.parse_chapter_range(title)
    if rng:
        return rng[0], rng[1]
    single = YC.parse_single_chapter_num(title)
    if single is not None and idx == 1 and next_ch == 1:
        return single, single
    if clean_paras is not None:
        total_chars = sum(len(p) for p in clean_paras)
        if total_chars > chars_per_chapter * 1.8:
            cnt = max(1, round(total_chars / max(1000, chars_per_chapter)))
            return next_ch, next_ch + cnt - 1
    return next_ch, None


def crawl_youtube(
    url: str,
    start: int = 1,
    end: int | None = None,
    output: str | None = None,
    proxy: str | None = None,
    delay: float = 0.6,
    overwrite: bool = False,
    merge: bool = False,
    single_video: bool = False,
    langs: tuple[str, ...] = ("vi", "en"),
    channel_name: str = YC.DEFAULT_CHANNEL_NAME,
    add_brand: bool = True,
    brand_window: int = 20,
    brand_min: int = 1,
    brand_max: int = 2,
    brand_seed: str | None = None,
    chars_per_chapter: int = 6500,
    extra_watermarks: list[str] | None = None,
    log=print,
) -> dict:
    """Cào script YouTube, tách chuẩn Chuong_XXXX.txt và chèn lời chào kênh mới ngẫu nhiên 1-2 lần/20 chương."""
    fx = YouTubeFetcher(proxy=proxy, log=log)
    try:
        parsed = parse_youtube_url(url)
        use_playlist = bool(parsed["playlist_id"]) and not single_video
        if use_playlist:
            log("\n" + "=" * 64)
            log("🎬 CÀO SCRIPT YOUTUBE (PLAYLIST -> Chuong_XXXX.txt)")
            log("=" * 64)
            pl = fx.fetch_playlist(url)
            videos = pl["videos"]
            if not videos:
                log("❌ Không lấy được danh sách video từ playlist.")
                return {"ok": False}
            series_title = _infer_novel_name(pl["title"], videos[0]["title"])
            end_idx = min(end or len(videos), len(videos))
            if start > end_idx:
                log(f"❌ Tập bắt đầu ({start}) lớn hơn tổng số tập ({end_idx}).")
                return {"ok": False}
            todo_items = [(idx, videos[idx - 1]) for idx in range(start, end_idx + 1)]
        else:
            if not parsed["video_id"]:
                log(f"❌ Không tìm thấy video ID từ link: {url}")
                return {"ok": False}
            log("\n" + "=" * 64)
            log("🎬 CÀO SCRIPT YOUTUBE (VIDEO LẺ -> Chuong_XXXX.txt)")
            log("=" * 64)
            first = fx.fetch_video_transcript(parsed["video_id"], langs=langs)
            if not first["ok"]:
                log(f"❌ {first.get('error', 'Không tải được phụ đề')}")
                return {"ok": False}
            series_title = _infer_novel_name("", first["title"])
            end_idx = 1
            todo_items = [(1, {"video_id": first["video_id"], "title": first["title"], "url": first["url"], "_prefetched": first})]

        out_dir = output or os.path.join(ROOT, "output", f"{_clean_dirname(series_title)}_YT")
        raw_ch_dir = os.path.join(out_dir, "_raw_youtube", "chapters")
        os.makedirs(raw_ch_dir, exist_ok=True)

        log(f"📖 Tên truyện/bộ : {series_title}")
        log(f"📺 Số video tải  : {len(todo_items)} (từ {start} -> {end_idx})")
        if add_brand and channel_name:
            log(f"🏷️  Kênh đích     : {channel_name} (chèn ngẫu nhiên {brand_min}-{brand_max} lần / {brand_window} chương)")
        else:
            log("🏷️  Kênh đích     : (chỉ lọc, không chèn lời chào)")
        log(f"📁 Lưu tại       : {out_dir}\n")

        fetched_map: dict[int, dict] = {}
        failed: list[tuple[int, str, str]] = []
        skipped = 0

        for idx, item in tqdm(todo_items, desc="Tải script YT", unit="video"):
            title_hint = item.get("title", "")
            rng_hint = YC.parse_chapter_range(title_hint)
            raw_vid_p = _raw_video_path(out_dir, idx, item["video_id"])
            if not overwrite and rng_hint and os.path.exists(raw_vid_p):
                if all(os.path.exists(_chapter_path(out_dir, c)) for c in range(rng_hint[0], rng_hint[1] + 1)):
                    skipped += 1
                    continue

            res = item.get("_prefetched") or fx.fetch_video_transcript(item["video_id"], langs=langs)
            if res["ok"]:
                fetched_map[idx] = res
            else:
                failed.append((idx, item.get("url", ""), res.get("error", "Unknown")))
            if delay > 0 and "_prefetched" not in item:
                time.sleep(delay)

        repeated_tpls = YC.find_repeated_edge_templates([v["paragraphs"] for v in fetched_map.values()])

        meta_path = os.path.join(out_dir, "_nguon_youtube.json")
        meta = {}
        if os.path.exists(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as fh:
                    meta = json.load(fh)
            except Exception:
                meta = {}
        meta.update(
            {
                "source": url,
                "series_title": series_title,
                "target_channel": channel_name if add_brand else "",
                "playlist_id": parsed.get("playlist_id", "") if use_playlist else "",
                "brand_window": brand_window,
                "brand_min": brand_min,
                "brand_max": brand_max,
            }
        )
        meta.setdefault("videos", {})

        report_path = os.path.join(out_dir, "_watermark_report.json")
        wm_report = {}
        if os.path.exists(report_path):
            try:
                with open(report_path, "r", encoding="utf-8") as fh:
                    wm_report = json.load(fh)
            except Exception:
                wm_report = {}

        # Bước 1: Lọc kênh nguồn + tách thành các chương sạch (chưa chèn lời chào)
        staged_chapters: dict[int, tuple[str, list[str], str]] = {}
        next_ch = 1
        ok_videos = 0

        for idx in sorted(fetched_map):
            res = fetched_map[idx]
            raw_vid_p = _raw_video_path(out_dir, idx, res["video_id"])
            raw_txt = f"{res['title']}\n\n" + "\n\n".join(res["paragraphs"]) + "\n"
            with open(raw_vid_p, "w", encoding="utf-8") as fh:
                fh.write(unicodedata.normalize("NFC", raw_txt))

            clean_paras, removed = YC.clean_youtube_transcript(
                res["paragraphs"],
                video_title=res["title"],
                source_author=res.get("author", ""),
                extra_watermarks=extra_watermarks,
                repeated_templates=repeated_tpls,
            )

            ch_start, ch_end = _resolve_video_chapter_bounds(
                idx, res["title"], next_ch, clean_paras=clean_paras, chars_per_chapter=chars_per_chapter
            )
            split_list = YC.split_paragraphs_into_chapters(
                clean_paras, start_ch=ch_start, end_ch=ch_end, target_chars=chars_per_chapter
            )
            if not split_list:
                failed.append((idx, res["url"], "Không tách được nội dung sau lọc"))
                continue

            ep_label = YC.extract_episode_label(res["title"], ep_num=idx)
            actual_start = split_list[0][0]
            actual_end = split_list[-1][0]
            next_ch = actual_end + 1

            for ch_num, sub_title, ch_paras in split_list:
                header = f"Chương {ch_num}: {sub_title}" if sub_title else f"Chương {ch_num}"
                raw_ch_body = header + "\n\n" + "\n\n".join(ch_paras) + "\n"
                with open(_raw_chapter_path(out_dir, ch_num), "w", encoding="utf-8") as fh:
                    fh.write(unicodedata.normalize("NFC", raw_ch_body))
                staged_chapters[ch_num] = (sub_title, ch_paras, ep_label)

            meta["videos"][str(idx)] = {
                "video_id": res["video_id"],
                "url": res["url"],
                "title": res["title"],
                "episode_label": ep_label,
                "source_channel": res.get("author", ""),
                "length_seconds": res.get("length_seconds", 0),
                "lang": res.get("lang", ""),
                "is_asr": res.get("is_asr", False),
                "start_chapter": actual_start,
                "end_chapter": actual_end,
                "raw_video_file": os.path.basename(raw_vid_p),
            }
            wm_report[f"Video_{idx:04d}"] = {
                "title": res["title"],
                "source_channel": res.get("author", ""),
                "chapters": f"{actual_start}-{actual_end}",
                "removed_count": len(removed),
                "removed": removed,
            }
            ok_videos += 1

        # Bước 2: Lập lịch ngẫu nhiên 1-2 lần / 20 chương và ghi Chuong_XXXX.txt
        brand_schedule = (
            YC.plan_brand_insertions(
                sorted(staged_chapters),
                window=brand_window,
                min_per_window=brand_min,
                max_per_window=brand_max,
                seed=brand_seed,
            )
            if (add_brand and channel_name and staged_chapters)
            else {}
        )

        schedule_report = {}
        for ch_num in sorted(staged_chapters):
            sub_title, ch_paras, ep_label = staged_chapters[ch_num]
            out_paras = list(ch_paras)
            if ch_num in brand_schedule:
                info_b = brand_schedule[ch_num]
                greeting = YC.pick_brand_for_slot(
                    channel_name, ep_label, info_b["slot"], index=info_b["template_index"]
                )
                out_paras = YC.insert_greeting_into_paragraphs(out_paras, greeting, info_b["slot"])
                schedule_report[f"Chuong_{ch_num:04d}"] = {
                    **info_b,
                    "source": "template",
                    "greeting": greeting,
                }

            header = f"Chương {ch_num}: {sub_title}" if sub_title else f"Chương {ch_num}"
            ch_body = header + "\n\n" + "\n\n".join(out_paras) + "\n"
            ch_p = _chapter_path(out_dir, ch_num)
            tmp = ch_p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(unicodedata.normalize("NFC", ch_body))
            os.replace(tmp, ch_p)

        with open(meta_path, "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=2)
        with open(report_path, "w", encoding="utf-8") as fh:
            json.dump(wm_report, fh, ensure_ascii=False, indent=2)
        if schedule_report:
            with open(os.path.join(out_dir, "_brand_schedule.json"), "w", encoding="utf-8") as fh:
                json.dump(schedule_report, fh, ensure_ascii=False, indent=2)

        ch_files_sorted = sorted(
            int(re.match(r"Chuong_(\d+)\.txt", fn, re.I).group(1))
            for fn in os.listdir(out_dir)
            if re.match(r"^Chuong_(\d+)\.txt$", fn, re.I)
        )
        full_path = None
        if merge and ch_files_sorted:
            full_path, merged_cnt = merge_youtube_files(out_dir, series_title, ch_files_sorted[0], ch_files_sorted[-1])
            log(f"📚 Đã gộp {merged_cnt} chương vào: {full_path}")

        log("\n" + "=" * 64)
        log(
            f"🎉 XONG YOUTUBE: tải {ok_videos} video ({len(staged_chapters)} chương Chuong_XXXX.txt) | "
            f"chèn lời chào ở {len(schedule_report)}/{len(staged_chapters)} chương | bỏ qua {skipped} | lỗi {len(failed)}"
        )
        if failed:
            for idx, u, err in failed[:10]:
                log(f"⚠️  Video {idx}: {err} ({u})")
        log(f"📁 {out_dir}")
        log("=" * 64)
        return {
            "ok": ok_videos + skipped > 0,
            "is_youtube": True,
            "out_dir": out_dir,
            "ok_count": ok_videos,
            "chapter_count": len(ch_files_sorted),
            "brand_count": len(schedule_report),
            "skipped": skipped,
            "failed": failed,
            "full_path": full_path,
            "series_title": series_title,
        }
    finally:
        fx.close()
