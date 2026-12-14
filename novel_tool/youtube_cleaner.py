# -*- coding: utf-8 -*-
"""
Lọc watermark/lời chào/quảng cáo của kênh YouTube nguồn và sinh bộ lời chào đa dạng cho kênh đích.

Thiết kế theo 2 lớp:
  1. Lọc tất định (regex chính xác cao + mẫu đầu/cuối video + mẫu lặp giữa các tập playlist).
  2. Ngân hàng lời chào / kết tập / kêu gọi đăng ký đa dạng cho `Tiệm Truyện Đô Thị` (hoặc tên kênh tùy chỉnh).
"""

from __future__ import annotations

import random
import re
import unicodedata
from collections import Counter

DEFAULT_CHANNEL_NAME = "Tiệm Truyện Đô Thị"

CHAPTER_RANGE_RE = re.compile(
    r"(?:chương|chuong|c)\s*(\d+)\s*(?:tới|đến|->|-|–|~)\s*(?:chương|chuong|c)?\s*(\d+)\b",
    re.IGNORECASE,
)
SINGLE_CHAPTER_RE = re.compile(r"\b(?:chương|hồi)\s+(\d+)\b", re.IGNORECASE)
SPOKEN_CHAPTER_HEAD_RE = re.compile(
    r"^\s*(?:chương|hồi)\s+(\d+)\b(?:\s*[:\-–.]\s*(.*))?$",
    re.IGNORECASE,
)

SENTENCE_SPLIT_RE = re.compile(r'(?<=[.!?…])(?:["”’)\]]+)?\s+')

# Mẫu câu watermark/CTA có độ chính xác cao (tránh nhận nhầm câu truyện như "vốn đăng ký 30 vạn").
YT_WATERMARK_SENTENCE_RE = re.compile(
    "|".join(
        f"(?:{p})"
        for p in [
            # Đăng ký / like / share / bật chuông
            r"đăng\s*ký\s+(?:hết\s+)?(?:các\s+)?kênh",
            r"đăng\s*ký.*?(?:giúp|ủng\s*hộ)\s+(?:admin|ad|kênh|nhóm)",
            r"(?:nhấn|bấm|ấn)\s+(?:nút\s+)?(?:đăng\s*ký|like|chuông|theo\s*dõi|subscribe)",
            r"bật\s+chuông\s+thông\s*báo",
            r"like\s*(?:,|và)?\s*(?:chia\s*sẻ|share)",
            r"chia\s*sẻ\s+video",
            r"ủng\s*hộ\s+(?:kênh|admin|ad|nhóm|tụi\s*mình)",
            r"để\s*lại\s+(?:một\s+)?(?:like|bình\s*luận|comment).*?(?:kênh|video|dưới|ủng\s*hộ)",
            # Mô tả video / admin / nhiều kênh
            r"(?:phần\s+|trong\s+)?mô\s*tả\s+video",
            r"điền\s+link\s+(?:ở|trong)",
            r"xem\s+link\s+tất\s*cả\s+truyện",
            r"yêu\s*cầu\s+đọc\s+truyện",
            r"admin\s+đăng\s+truyện",
            r"vào\s+phần\s+trang\s+chủ.*?(?:đăng\s*ký|kênh)",
            r"link\s+(?:ở\s+)?(?:bên\s+)?dưới\s+(?:phần\s+)?(?:mô\s*tả|bình\s*luận)",
            # Lời chào mở/kết tập, giới thiệu kênh audio, giọng đọc
            r"chào\s*mừng\s+(?:quý\s*vị|quý\s*thính\s*giả|các\s*bạn|anh\s*em|mọi\s*người)\s+(?:đã\s+)?(?:đến\s+với|quay\s+trở\s+lại|trở\s+lại|ghé\s+thăm)",
            r"xin\s+chào\s+(?:quý\s*vị|quý\s*thính\s*giả|các\s*bạn|anh\s*em|mọi\s*người).*?(?:kênh|audio|truyện|tập)",
            r"kênh\s+(?:truyện\s+)?audio",
            r"giọng\s+đọc\s+(?:của|do)\b",
            r"thực\s+hiện\s+bởi\s+(?:kênh|nhóm)\b",
            r"cảm\s*ơn\s+(?:quý\s*vị|quý\s*thính\s*giả|các\s*bạn|anh\s*em|mọi\s*người)\s+đã\s+(?:lắng\s*nghe|theo\s*dõi|đồng\s*hành|ủng\s*hộ)",
            r"hẹn\s+gặp\s+lại\s+(?:quý\s*vị|quý\s*thính\s*giả|các\s*bạn|anh\s*em|mọi\s*người)\s+(?:ở|trong|vào)",
            r"chúc\s+(?:quý\s*vị|quý\s*thính\s*giả|các\s*bạn|mọi\s*người)\s+(?:nghe\s+truyện|có\s+những\s+giây\s+phút|một\s+ngày|buổi\s+tối)",
            # Donate / liên hệ / URL
            r"(?:donate|momo|chuyển\s+khoản|stk).*?(?:ủng\s*hộ|kênh|admin|ad)",
            r"(?:https?://|www\.|youtube\.com|facebook\.com|zalo\.me|tiktok\.com)",
        ]
    ),
    re.IGNORECASE,
)

# Chỉ kiểm tra ở 10 câu đầu hoặc 10 câu cuối mỗi video.
YT_EDGE_RANGE_RE = re.compile(
    r"(?:chương|tập|phần)\s*\d+\s*(?:tới|đến|-|–)\s*(?:chương|tập|phần)?\s*\d+\b",
    re.IGNORECASE,
)
YT_EDGE_CLOSE_RE = re.compile(
    r"^\s*(?:(?:và\s+)?(?:đây\s+cũng\s+là\s+)?(?:hết|kết\s+thúc|tạm\s+dừng)\s+(?:chương|tập|phần)\s*\d+|hết\s+tập)\s*[.!?…]*\s*$",
    re.IGNORECASE,
)
YT_TRAILING_NOISE_RE = re.compile(r"^\s*[A-Za-zÀ-ỹ]{1,2}\s*[.!?…]*\s*$")

# Quét nghi vấn ở đoạn giữa để AI kiểm tra chọn lọc (không tự xóa cứng bằng regex).
MID_SUSPECT_RE = re.compile(
    r"\b(?:kênh|video|admin|subscribe|like|share|chia\s*sẻ|chuông|mô\s*tả|ủng\s*hộ|"
    r"donate|audio|giọng\s+đọc|chào\s*mừng|hẹn\s+gặp\s+lại|youtube|tiktok|facebook)\b|"
    r"cảm\s*ơn.*?(?:nghe|theo\s*dõi|đồng\s*hành)|đăng\s*ký\s+kênh",
    re.IGNORECASE,
)

STYLE_TONES = [
    "ấm áp, thân tình như một người kể chuyện đêm khuya",
    "gần gũi, mộc mạc, rủ rỉ mời thính giả pha tách trà ngồi nghe",
    "hào sảng, cuốn hút, tạo không khí kịch tính ngay từ câu đầu",
    "nhẹ nhàng, tinh tế, súc tích và lịch sự",
    "trẻ trung, năng lượng tích cực, thân thiện với người nghe quen",
    "tâm tình, sâu lắng, gợi cảm giác thư giãn sau ngày dài",
]

INTRO_TEMPLATES = [
    "Chào mừng bạn đến với {channel}. Hôm nay mời bạn cùng lắng nghe {episode_label}. Chúc bạn có những giây phút nghe truyện thật thư giãn; nếu thấy cuốn hút, đừng quên nhấn đăng ký kênh và bật chuông để đồng hành cùng tụi mình nhé.",
    "Xin chào quý thính giả thân mến của {channel}. Hãy pha một tách trà ấm và cùng bước vào {episode_label}. Nhớ bấm thích và theo dõi kênh để không bỏ lỡ những diễn biến hấp dẫn tiếp theo.",
    "{channel} xin gửi lời chào trân trọng tới các bạn đang lắng nghe {episode_label}. Mong rằng câu chuyện hôm nay sẽ mang lại cho bạn trải nghiệm thật trọn vẹn, và hãy ủng hộ kênh bằng một lượt đăng ký nhé.",
    "Rất vui được gặp lại bạn trên kênh {channel}. Ngay sau đây là phần tiếp theo: {episode_label}. Nếu yêu thích giọng kể này, bạn hãy để lại một bình luận chia sẻ cảm nhận bên dưới nha.",
    "Chào buổi tối bình yên cùng {channel}. Mời bạn thả lỏng tâm trí và theo dõi {episode_label}. Đừng ngần ngại nhấn đăng ký kênh để tiếp thêm động lực cho ekip ra tập mới đều đặn hơn.",
    "Mời các bạn quay trở lại với không gian truyện hay của {channel}. Trong tập hôm nay, chúng ta sẽ cùng đến với {episode_label}. Bấm thích video và chia sẻ nếu bạn cũng đồng cảm với nhân vật nhé.",
    "{channel} hân hạnh đồng hành cùng bạn qua {episode_label}. Chúc bạn nghe truyện vui vẻ; nhớ ghé trang chủ kênh và đăng ký để cập nhật nhanh nhất các tập kế tiếp.",
    "Thân chào anh em và các bạn đã ghé thăm {channel}. Đeo tai nghe lên và cùng khám phá {episode_label} ngay thôi nào. Nếu thấy hay, cho {channel} xin một nút like và đăng ký kênh nhé.",
    "Cảm ơn bạn đã chọn {channel} làm bạn đồng hành hôm nay. Mời bạn cùng bước vào mạch truyện của {episode_label}, và đừng quên bấm theo dõi để đón chờ những cú lật kèo phía trước.",
    "Chào mừng bạn quay lại với {channel} — nơi lưu giữ những bộ truyện đô thị đầy kịch tính. Ngay bây giờ là nội dung {episode_label}. Chúc bạn có khoảng thời gian thưởng thức thật đã tai!",
]

OUTRO_TEMPLATES = [
    "Phần truyện {episode_label} trên {channel} xin tạm khép lại tại đây. Cảm ơn bạn đã lắng nghe đến phút cuối; đừng quên đăng ký kênh và bật chuông thông báo để đón nghe tập tiếp theo nhé!",
    "Tạm dừng {episode_label} ở đây thôi, mạch truyện phía sau hứa hẹn còn nhiều bất ngờ hơn nữa. Cảm ơn bạn đã đồng hành cùng {channel}, nhớ bấm like và chia sẻ video ủng hộ tụi mình nha.",
    "Vậy là chúng ta vừa đi hết {episode_label} cùng {channel}. Bạn nghĩ sao về bước đi tiếp theo của nhân vật chính? Hãy để lại bình luận phía dưới và đăng ký kênh để hẹn gặp lại ở tập sau nhé.",
    "Cảm ơn quý thính giả đã dành thời gian lắng nghe {episode_label} tại {channel}. Chúc bạn có một buổi tối thật thư thái và hẹn gặp lại trong phần truyện kế tiếp!",
    "Tập hôm nay của {channel} xin phép tạm ngừng tại nút thắt này. Nếu bạn thấy cuốn hút, hãy tặng {channel} một nút thích và theo dõi kênh để không bỏ lỡ tập mới ra mắt mỗi ngày.",
    "{channel} chân thành cảm ơn sự đồng hành của bạn qua suốt {episode_label}. Nhớ nhấn đăng ký kênh để tiếp sức cho đội ngũ thực hiện mang tới nhiều tập truyện chất lượng hơn nữa nhé.",
    "Hết phần {episode_label} rồi, cảm ơn bạn vì vẫn luôn ở lại lắng nghe cùng {channel}. Chúc bạn luôn tràn đầy năng lượng và hẹn gặp lại bạn ở chương tiếp theo!",
    "Câu chuyện {episode_label} tạm khép lại trong giây lát. Hãy bấm đăng ký {channel} và lưu playlist này lại để tiện nghe nối tiếp những diễn biến gay cấn sắp tới nhé.",
    "Một lần nữa cảm ơn bạn đã ghé nghe truyện tại {channel}. Một lượt like, một bình luận của bạn chính là động lực lớn nhất giúp kênh phát triển mỗi ngày. Hẹn gặp lại bạn ở tập sau!",
    "Tạm biệt và cảm ơn bạn đã nghe hết {episode_label} trên kênh {channel}. Đừng quên bật thông báo để nhận ngay tin khi tập mới lên sóng nha!",
]

MIDROLL_TEMPLATES = [
    "Bạn đang lắng nghe truyện trên kênh {channel}; nếu thấy mạch truyện lôi cuốn, hãy nhấn đăng ký kênh ủng hộ tụi mình nhé.",
    "Đồng hành cùng {channel}, đừng quên bấm thích và theo dõi kênh để nhận thông báo ngay khi có tập mới.",
    "Cảm ơn bạn đang theo dõi câu chuyện tại {channel}; hãy chia sẻ video cho những người cùng gu truyện đô thị nha.",
    "Chúc bạn nghe truyện thật cuốn trên {channel}, nhớ bật chuông để không bỏ lỡ diễn biến kế tiếp.",
    "Mời bạn tiếp tục theo dõi diễn biến hấp dẫn của câu chuyện trên {channel}; ủng hộ kênh bằng một lượt đăng ký nhé.",
    "Giây phút thư giãn cùng {channel} — để lại bình luận dự đoán tình huống tiếp theo cho vui nhé bạn!",
]


def split_sentences(text: str) -> list[str]:
    """Tách đoạn văn thành các câu hoàn chỉnh theo dấu kết câu tiếng Việt."""
    norm = re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "")).strip()
    if not norm:
        return []
    parts = [p.strip() for p in SENTENCE_SPLIT_RE.split(norm) if p and p.strip()]
    return parts


def _norm_template(sentence: str) -> str:
    s = unicodedata.normalize("NFC", sentence or "").lower()
    s = re.sub(r"\d+", "#", s)
    s = re.sub(r"[^\w\s#]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _significant_tokens(text: str) -> set[str]:
    cleaned = re.sub(r"[^\w\s]+", " ", unicodedata.normalize("NFC", text or "").lower())
    return {
        tok
        for tok in cleaned.split()
        if len(tok) >= 2 and tok not in {"tập", "chương", "phần", "đô", "thị", "truyện", "tới", "đến", "và", "của"}
    }


def _compile_extra_patterns(extra_watermarks: list[str] | None) -> list[re.Pattern]:
    patterns: list[re.Pattern] = []
    for item in extra_watermarks or []:
        s = (item or "").strip()
        if len(s) >= 3:
            patterns.append(re.compile(re.escape(s), re.IGNORECASE))
    return patterns


def find_repeated_edge_templates(raw_episodes: list[list[str]], edge_sentences: int = 8) -> set[str]:
    """Tìm câu mở đầu/kết thúc lặp lại qua nhiều tập trong cùng playlist (>= 2 tập)."""
    if len(raw_episodes) < 2:
        return set()
    counter: Counter[str] = Counter()
    for paras in raw_episodes:
        sents: list[str] = []
        for p in paras:
            sents.extend(split_sentences(p))
        edge_pool = sents[:edge_sentences] + (sents[-edge_sentences:] if len(sents) > edge_sentences else [])
        per_video = {_norm_template(s) for s in edge_pool if _norm_template(s)}
        for norm in per_video:
            counter[norm] += 1
    return {tpl for tpl, cnt in counter.items() if cnt >= 2}


def _match_edge_lead(
    sent: str,
    is_intro_edge: bool,
    is_outro_edge: bool,
    title_tokens: set[str],
    author_re: re.Pattern | None,
) -> str | None:
    if author_re and author_re.search(sent):
        return "source_channel_mention"
    if is_intro_edge:
        if YT_EDGE_RANGE_RE.search(sent):
            return "intro_chapter_range"
        if title_tokens:
            sent_tokens = _significant_tokens(sent)
            overlap = len(sent_tokens & title_tokens)
            if overlap >= min(4, len(title_tokens)) and re.search(r"(chương|tập|phần)\s*\d+", sent, re.IGNORECASE):
                return "intro_title_lead"
    if is_outro_edge and YT_EDGE_CLOSE_RE.match(sent):
        return "outro_chapter_end"
    return None


def clean_youtube_transcript(
    raw_paragraphs: list[str],
    video_title: str = "",
    source_author: str = "",
    extra_watermarks: list[str] | None = None,
    repeated_templates: set[str] | None = None,
) -> tuple[list[str], list[dict]]:
    """Lọc câu watermark, lời chào mở/kết và câu dẫn tập của kênh nguồn; giữ nguyên văn bản truyện."""
    flat_items: list[tuple[int, int, str]] = []
    for p_idx, para in enumerate(raw_paragraphs):
        sents = split_sentences(para)
        for s_idx, sent in enumerate(sents):
            flat_items.append((p_idx, s_idx, sent))

    total = len(flat_items)
    if total == 0:
        return [], []

    author_clean = (source_author or "").strip()
    author_re = re.compile(re.escape(author_clean), re.IGNORECASE) if len(author_clean) >= 3 else None
    extra_res = _compile_extra_patterns(extra_watermarks)
    title_tokens = _significant_tokens(video_title)
    repeated = repeated_templates or set()

    removed_flags: list[tuple[bool, str]] = [(False, "") for _ in range(total)]
    for i, (_, _, sent) in enumerate(flat_items):
        is_intro = i < 10
        is_outro = i >= max(0, total - 10)
        reason = ""

        if YT_WATERMARK_SENTENCE_RE.search(sent):
            reason = "watermark_regex"
        elif any(rx.search(sent) for rx in extra_res):
            reason = "extra_watermark"
        elif (is_intro or is_outro) and _norm_template(sent) in repeated:
            reason = "repeated_edge_template"
        elif is_intro or is_outro:
            reason = _match_edge_lead(sent, is_intro, is_outro, title_tokens, author_re) or ""

        if reason:
            removed_flags[i] = (True, reason)

    # Nếu cuối video còn sót rác ASR 1-2 ký tự (vd: "M.") ngay cạnh câu outro vừa bị xóa -> xóa luôn.
    for i in range(max(0, total - 4), total):
        _, _, sent = flat_items[i]
        if not removed_flags[i][0] and YT_TRAILING_NOISE_RE.match(sent):
            has_removed_neighbor = any(
                removed_flags[j][0]
                for j in range(max(0, i - 2), min(total, i + 2))
                if j != i
            )
            if has_removed_neighbor:
                removed_flags[i] = (True, "trailing_asr_noise")

    removed_records: list[dict] = []
    para_buckets: dict[int, list[str]] = {}
    for i, (p_idx, _, sent) in enumerate(flat_items):
        is_rm, reason = removed_flags[i]
        if is_rm:
            pos = "intro" if i < 10 else ("outro" if i >= max(0, total - 10) else "mid")
            removed_records.append({"position": pos, "reason": reason, "text": sent})
        else:
            para_buckets.setdefault(p_idx, []).append(sent)

    clean_paragraphs = [" ".join(para_buckets[k]).strip() for k in sorted(para_buckets) if para_buckets[k]]
    return clean_paragraphs, removed_records


def find_suspicious_paragraphs(paragraphs: list[str], source_author: str = "") -> list[int]:
    """Trả về chỉ số các đoạn có từ khóa nghi vấn quảng cáo kênh để AI kiểm tra chọn lọc."""
    author_clean = (source_author or "").strip()
    author_re = re.compile(re.escape(author_clean), re.IGNORECASE) if len(author_clean) >= 3 else None
    indices: list[int] = []
    for idx, para in enumerate(paragraphs):
        if MID_SUSPECT_RE.search(para) or (author_re and author_re.search(para)):
            indices.append(idx)
    return indices


def extract_episode_label(video_title: str, ep_num: int | None = None) -> str:
    """Rút gọn tiêu đề video thành cụm giới thiệu tập tự nhiên."""
    title = re.sub(r"\s+", " ", unicodedata.normalize("NFC", video_title or "")).strip()
    if not title:
        return f"Tập {ep_num}" if ep_num else "tập truyện hôm nay"
    # Tách phần tag thể loại ở cuối dạng " - Đô Thị" nếu còn dài
    parts = [p.strip() for p in re.split(r"\s+[-|–]\s+", title) if p.strip()]
    if len(parts) >= 2 and len(parts[-1]) <= 20:
        title = " - ".join(parts[:-1])
    return title


def pick_brand_intro(channel_name: str, episode_label: str, index: int = 0) -> str:
    """Chọn lời chào đầu tập đa dạng theo xoay vòng chỉ số."""
    ch = (channel_name or DEFAULT_CHANNEL_NAME).strip() or DEFAULT_CHANNEL_NAME
    tpl = INTRO_TEMPLATES[index % len(INTRO_TEMPLATES)]
    return tpl.format(channel=ch, episode_label=episode_label or "tập truyện hôm nay")


def pick_brand_outro(channel_name: str, episode_label: str, index: int = 0) -> str:
    """Chọn lời chào kết tập và kêu gọi đăng ký đa dạng theo xoay vòng chỉ số."""
    ch = (channel_name or DEFAULT_CHANNEL_NAME).strip() or DEFAULT_CHANNEL_NAME
    tpl = OUTRO_TEMPLATES[index % len(OUTRO_TEMPLATES)]
    return tpl.format(channel=ch, episode_label=episode_label or "tập truyện này")


def pick_brand_midroll(channel_name: str, index: int = 0) -> str:
    """Chọn câu nhắc kênh ngắn gọn chèn giữa tập (tùy chọn)."""
    ch = (channel_name or DEFAULT_CHANNEL_NAME).strip() or DEFAULT_CHANNEL_NAME
    tpl = MIDROLL_TEMPLATES[index % len(MIDROLL_TEMPLATES)]
    return tpl.format(channel=ch)


def pick_brand_for_slot(channel_name: str, episode_label: str, slot: str, index: int = 0) -> str:
    """Chọn mẫu lời chào kênh mới theo vị trí (start / middle / end)."""
    if slot == "start":
        return pick_brand_intro(channel_name, episode_label, index=index)
    if slot == "end":
        return pick_brand_outro(channel_name, episode_label, index=index)
    return pick_brand_midroll(channel_name, index=index)


def parse_chapter_range(text: str) -> tuple[int, int] | None:
    """Tách dải chương `(start_ch, end_ch)` từ tiêu đề/câu mở đầu (vd: 'Chương 1 Tới 107')."""
    m = CHAPTER_RANGE_RE.search(unicodedata.normalize("NFC", text or ""))
    if not m:
        return None
    s, e = int(m.group(1)), int(m.group(2))
    if 1 <= s <= e and (e - s) <= 1000:
        return s, e
    return None


def parse_single_chapter_num(text: str) -> int | None:
    """Tách số chương đơn lẻ nếu tiêu đề không có dải chương."""
    norm = unicodedata.normalize("NFC", text or "")
    if CHAPTER_RANGE_RE.search(norm):
        return None
    m = SINGLE_CHAPTER_RE.search(norm)
    return int(m.group(1)) if m else None


def _regroup_sentences_to_paragraphs(sentences: list[str], target_chars: int = 550) -> list[str]:
    paragraphs: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for sent in sentences:
        s = sent.strip()
        if not s:
            continue
        if cur and (cur_len + 1 + len(s) > target_chars and cur_len >= 220):
            paragraphs.append(" ".join(cur).strip())
            cur = [s]
            cur_len = len(s)
        else:
            cur.append(s)
            cur_len += (1 if cur_len else 0) + len(s)
    if cur:
        paragraphs.append(" ".join(cur).strip())
    return paragraphs


def split_paragraphs_into_chapters(
    paragraphs: list[str],
    start_ch: int = 1,
    end_ch: int | None = None,
    target_chars: int = 6500,
) -> list[tuple[int, str, list[str]]]:
    """Chia văn bản sạch thành từng `[(so_chuong, ten_phu, list_doan)]` chuẩn không cắt ngang câu."""
    clean_paras = [p.strip() for p in paragraphs if p and p.strip()]
    if not clean_paras:
        return []

    # Ưu tiên 1: Nếu trong văn bản có mốc đọc "Chương N" tuần tự (>= 3 mốc) -> cắt đúng ranh giới đó
    markers: list[tuple[int, int, str]] = []
    for idx, p in enumerate(clean_paras):
        m = SPOKEN_CHAPTER_HEAD_RE.match(p) if len(p) < 120 else None
        if m:
            markers.append((idx, int(m.group(1)), (m.group(2) or "").strip()))
    if len(markers) >= 3:
        nums = [m[1] for m in markers]
        inc = sum(1 for a, b in zip(nums, nums[1:]) if b > a)
        if inc >= len(markers) * 0.7:
            chapters: list[tuple[int, str, list[str]]] = []
            first_idx = markers[0][0]
            if first_idx > 0 and markers[0][1] > 1:
                chapters.append((max(1, markers[0][1] - 1), "", clean_paras[:first_idx]))
            for i, (p_idx, ch_n, sub) in enumerate(markers):
                nxt_idx = markers[i + 1][0] if i + 1 < len(markers) else len(clean_paras)
                body = clean_paras[p_idx + 1 : nxt_idx]
                if body:
                    chapters.append((ch_n, sub, body))
            if chapters:
                return chapters

    # Ưu tiên 2: Biết rõ khoảng chương (start_ch..end_ch) hoặc ước lượng theo độ dài nếu end_ch=None
    total_chars = sum(len(p) for p in clean_paras)
    if end_ch is not None and end_ch >= start_ch:
        count = end_ch - start_ch + 1
    elif total_chars > target_chars * 1.8:
        count = max(1, round(total_chars / max(1000, target_chars)))
    else:
        return [(start_ch, "", clean_paras)]

    if count == 1:
        return [(start_ch, "", clean_paras)]

    expanded = False
    units = list(clean_paras)
    if len(units) < count:
        sents: list[str] = []
        for p in units:
            sents.extend(split_sentences(p) or [p])
        units = sents
        expanded = True

    if len(units) <= count:
        return [(start_ch + i, "", [units[i]]) for i in range(len(units))]

    cum: list[int] = [0]
    for u in units:
        cum.append(cum[-1] + len(u))
    total = cum[-1]

    out: list[tuple[int, str, list[str]]] = []
    pos = 0
    for k in range(count):
        if k == count - 1:
            slice_units = units[pos:]
        else:
            target = total * (k + 1) / count
            min_end = pos + 1
            max_end = len(units) - (count - 1 - k)
            best_end = min_end
            best_diff = abs(cum[min_end] - target)
            for cand in range(min_end, max_end + 1):
                diff = abs(cum[cand] - target)
                if diff < best_diff:
                    best_diff = diff
                    best_end = cand
            slice_units = units[pos:best_end]
            pos = best_end
        paras_out = _regroup_sentences_to_paragraphs(slice_units) if expanded else slice_units
        out.append((start_ch + k, "", paras_out))
    return out


def plan_brand_insertions(
    chapter_nums: list[int],
    window: int = 20,
    min_per_window: int = 1,
    max_per_window: int = 2,
    seed: str | int | None = None,
) -> dict[int, dict]:
    """Chọn ngẫu nhiên 1-2 chương trong mỗi cụm 20 chương để chèn lời chào kênh mới."""
    if not chapter_nums or window <= 0 or max_per_window <= 0:
        return {}

    rng = random.Random(seed)
    buckets: dict[int, list[int]] = {}
    for ch in sorted(set(chapter_nums)):
        buckets.setdefault((ch - 1) // window, []).append(ch)

    slots_cycle = ["start", "end", "middle"]
    plan: dict[int, dict] = {}
    serial = 0

    for b_idx in sorted(buckets):
        chs = buckets[b_idx]
        max_k = min(max_per_window, 1 if len(chs) < 10 else max_per_window, len(chs))
        min_k = min(min_per_window, max_k)
        k = rng.randint(min_k, max_k)

        if k == 2 and len(chs) >= 8:
            c1 = rng.choice(chs)
            far = [c for c in chs if abs(c - c1) >= 4]
            c2 = rng.choice(far if far else [c for c in chs if c != c1])
            picked = sorted([c1, c2])
        else:
            picked = sorted(rng.sample(chs, k))

        w_start = b_idx * window + 1
        w_end = (b_idx + 1) * window
        for ch in picked:
            slot = slots_cycle[(serial + rng.randint(0, 2)) % len(slots_cycle)]
            plan[ch] = {
                "window_index": b_idx + 1,
                "window_range": f"{w_start}-{w_end}",
                "slot": slot,
                "tone": STYLE_TONES[serial % len(STYLE_TONES)],
                "template_index": serial,
            }
            serial += 1
    return plan


def insert_greeting_into_paragraphs(paragraphs: list[str], greeting: str, slot: str) -> list[str]:
    """Chèn 1 đoạn lời chào vào vị trí đầu, giữa hoặc cuối chương."""
    clean_p = [p.strip() for p in paragraphs if p and p.strip()]
    g = (greeting or "").strip()
    if not g:
        return clean_p
    if slot == "start" or len(clean_p) <= 1:
        return [g] + clean_p
    if slot == "end":
        return clean_p + [g]
    mid = len(clean_p) // 2
    return clean_p[:mid] + [g] + clean_p[mid:]

