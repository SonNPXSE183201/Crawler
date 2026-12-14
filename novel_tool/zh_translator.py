# -*- coding: utf-8 -*-
"""
Bộ dịch truyện raw tiếng Trung -> tiếng Việt CHỈ DÙNG Codex CLI (không fallback agy/claude).

Tính năng cốt lõi:
  - Giữ nguyên 100% nội dung, tình tiết, sự kiện, số liệu, ngày tháng từ bản gốc; cấm bịa đặt hay tóm tắt.
  - Khóa từ điển tăng dần `_zh_glossary.json` (characters, locations, organizations, titles_positions, terms)
    nên tên nhân vật, địa danh, chức vụ, tổ chức nhất quán tuyệt đối xuyên suốt hàng nghìn chương.
  - Sao lưu bản raw tiếng Trung vào `_raw_zh/Chuong_XXXX.txt`, lưu tiến độ `_translate_state.json` (resume),
    và kiểm duyệt 5 cổng QA (0 chữ Hán, tỷ lệ độ dài, khớp số đoạn, đủ tên riêng đã khóa).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import engine as E

CHUONG_RE = re.compile(r"^Chuong_(\d+)\.txt$", re.IGNORECASE)
CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]")
CJK_ALL_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff《》「」『』【】、。！？；：]")

HARD_QUOTA_RE = re.compile(
    r"usage_limit_reached|hit your usage limit|insufficient_quota|quota will reset|exhausted your capacity|credit balance",
    re.IGNORECASE,
)
TRANSIENT_RATE_RE = re.compile(
    r"429|rate[_ ]?limit|too many requests|overloaded|timed out|timeout|connection reset|403 Forbidden",
    re.IGNORECASE,
)

ZH_WATERMARK_RE = re.compile(
    r"(?:"
    r"请收藏|天才一秒记住|最新章节|手机阅读|本章未完|点击下一页|求月票|求推荐票|求订阅|"
    r"笔趣阁|69书吧|69中文|飘天文学|UU看书|顶点小说|纵横中文网|起点中文网|加入书签|投推荐票|"
    r"一秒记住.*?为您提供|阅读最新章节请|wap\.|m\.69|www\.69"
    r")",
    re.IGNORECASE,
)

ZH_TITLE_RE = re.compile(r"^\s*(?:正文\s*)?第\s*[\d一二三四五六七八九十百千零〇两]+\s*[章节回节](?:\s*[:\-–.]?\s*(.*))?$")
VI_CH_TITLE_RE = re.compile(r"^\s*Chương\s*\d+\s*[:\-–.]?\s*(.*)$", re.IGNORECASE)

GLOSSARY_SECTIONS = ("characters", "locations", "organizations", "titles_positions", "terms")
LOCK = threading.Lock()


def is_raw_chinese_text(text: str) -> bool:
    """Trả về True nếu văn bản chủ yếu là tiếng Trung raw cần dịch."""
    s = re.sub(r"\s+", "", text or "")
    if not s:
        return False
    cjk_n = len(CJK_CHAR_RE.findall(s))
    return cjk_n >= 80 and (cjk_n / len(s)) >= 0.25


def has_raw_chinese_chapters(novel_dir: str | Path, sample_limit: int = 10) -> bool:
    """Kiểm tra nhanh thư mục truyện có chứa chương tiếng Trung raw hay không."""
    root = Path(novel_dir)
    if not root.is_dir():
        return False
    files = sorted(
        (p for p in root.iterdir() if p.is_file() and CHUONG_RE.match(p.name)),
        key=lambda p: int(CHUONG_RE.match(p.name).group(1)),
    )
    if not files:
        return False
    step = max(1, len(files) // max(1, sample_limit))
    sampled = files[::step][:sample_limit]
    for fp in sampled:
        txt = fp.read_text(encoding="utf-8-sig", errors="replace")
        if is_raw_chinese_text(txt):
            return True
    return False


def clean_raw_zh_chapter(text: str) -> tuple[str, list[str]]:
    """Tách tiêu đề và các đoạn văn tiếng Trung sạch, bỏ dòng rác quảng cáo web Trung."""
    norm = unicodedata.normalize("NFC", (text or "").replace("\r\n", "\n").replace("\r", "\n"))
    lines = [ln.strip() for ln in norm.splitlines() if ln.strip()]
    if not lines:
        return "", []

    raw_hdr = lines[0]
    zh_sub = raw_hdr
    m_vi = VI_CH_TITLE_RE.match(raw_hdr)
    if m_vi:
        zh_sub = m_vi.group(1).strip()
    m_zh = ZH_TITLE_RE.match(zh_sub)
    if m_zh:
        zh_sub = (m_zh.group(1) or "").strip()

    paras: list[str] = []
    for ln in lines[1:]:
        if len(ln) < 120 and ZH_WATERMARK_RE.search(ln):
            continue
        cleaned = ZH_WATERMARK_RE.sub("", ln).strip()
        if cleaned:
            paras.append(cleaned)
    return zh_sub, paras


def _default_pronoun_rules(genre: str) -> str:
    g = (genre or "").lower()
    if any(k in g for k in ("quan trường", "đô thị", "hiện đại", "kinh doanh", "học đường")):
        return (
            "Phong cách đô thị/hiện đại/quan trường: dùng xưng hô tự nhiên 'tôi - anh/cô/ông/bà', "
            "cấp dưới gọi 'lãnh đạo / thủ trưởng / bí thư / chủ tịch / tổng giám đốc', bạn bè thân 'cậu - tớ / mày - tao' tùy ngữ cảnh; "
            "hạn chế dùng 'ta - ngươi - tại hạ' trừ khi bản gốc mang sắc thái cổ trang."
        )
    if any(k in g for k in ("tiên hiệp", "huyền huyễn", "kiếm hiệp", "cổ đại", "lịch sử")):
        return (
            "Phong cách cổ trang/tu tiên/kiếm hiệp: dùng xưng hô phù hợp bối cảnh như 'ta - ngươi / tại hạ - các hạ / huynh - đệ / tiền bối - vãn bối', "
            "giữ chuẩn thuật ngữ cảnh giới, công pháp, tông môn theo âm Hán-Việt."
        )
    return "Xưng hô nhất quán theo vai vế, quan hệ và thể loại trong văn bản gốc."


def load_glossary(novel_dir: Path, genre: str = "đô thị, hiện đại", pronoun_rules: str = "") -> dict:
    """Tải hoặc khởi tạo _zh_glossary.json để khóa tên nhân vật, địa danh, tổ chức, chức vụ."""
    path = novel_dir / "_zh_glossary.json"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                for sec in GLOSSARY_SECTIONS:
                    if not isinstance(data.get(sec), dict):
                        data[sec] = {}
                if genre and not data.get("genre"):
                    data["genre"] = genre
                if pronoun_rules:
                    data["pronoun_rules"] = pronoun_rules
                elif not data.get("pronoun_rules"):
                    data["pronoun_rules"] = _default_pronoun_rules(data.get("genre", genre))
                return data
        except Exception:
            pass

    data = {
        "novel": novel_dir.name,
        "genre": genre or "đô thị, hiện đại",
        "pronoun_rules": pronoun_rules or _default_pronoun_rules(genre),
        "characters": {},
        "locations": {},
        "organizations": {},
        "titles_positions": {},
        "terms": {},
    }
    save_glossary(novel_dir, data)
    return data


def save_glossary(novel_dir: Path, glossary: dict) -> None:
    path = novel_dir / "_zh_glossary.json"
    with LOCK:
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(glossary, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)


def merge_glossary_append_only(glossary: dict, new_items: dict) -> int:
    """Chỉ thêm mới các thực thể chưa tồn tại; tuyệt đối không ghi đè khóa đã có."""
    added = 0
    existing_zh: set[str] = set()
    for sec in GLOSSARY_SECTIONS:
        existing_zh.update(glossary.get(sec, {}).keys())

    for sec in GLOSSARY_SECTIONS:
        incoming = new_items.get(sec)
        if not isinstance(incoming, dict):
            continue
        target_sec = glossary.setdefault(sec, {})
        for zh_k, vi_v in incoming.items():
            zh = re.sub(r"\s+", "", str(zh_k or "")).strip()
            vi = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(vi_v or ""))).strip()
            if not zh or not vi or zh in existing_zh:
                continue
            if not CJK_CHAR_RE.search(zh) or CJK_CHAR_RE.search(vi):
                continue
            if len(zh) > 25 or len(vi) > 90:
                continue
            target_sec[zh] = vi
            existing_zh.add(zh)
            added += 1
    return added


def filter_glossary_for_text(glossary: dict, raw_text: str) -> dict[str, dict[str, str]]:
    """Chỉ lọc các thực thể có mặt thực sự trong văn bản raw để tối ưu token."""
    raw = unicodedata.normalize("NFC", raw_text or "")
    filtered: dict[str, dict[str, str]] = {}
    for sec in GLOSSARY_SECTIONS:
        sec_map = glossary.get(sec, {})
        hits = [(zh, vi) for zh, vi in sec_map.items() if zh and zh in raw]
        hits.sort(key=lambda it: (-len(it[0]), it[0]))
        if hits:
            filtered[sec] = {zh: vi for zh, vi in hits}
    return filtered


def seed_vietnamese_hints(seed_vi_dir: str | Path, max_entities: int = 80) -> list[str]:
    """Đọc chỉ-đọc thư mục truyện tiếng Việt sẵn có để lấy gợi ý tên riêng chuẩn."""
    root = Path(seed_vi_dir)
    if not root.is_dir():
        return []
    ent_re = re.compile(
        r"\b([A-ZÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬĐÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴ]"
        r"[a-zàáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]+"
        r"(?:\s+[A-ZÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬĐÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴ]"
        r"[a-zàáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]+){1,2})\b"
    )
    files = sorted(
        (p for p in root.iterdir() if p.is_file() and CHUONG_RE.match(p.name)),
        key=lambda p: int(CHUONG_RE.match(p.name).group(1)),
    )
    step = max(1, len(files) // 120) if len(files) > 120 else 1
    cnt: Counter[str] = Counter()
    for fp in files[::step][:120]:
        txt = unicodedata.normalize("NFC", fp.read_text(encoding="utf-8-sig", errors="replace"))
        for m in ent_re.findall(txt):
            if not m.startswith(("Chương ", "Lúc Này", "Tuy Nhiên", "Nhưng Mà", "Sau Khi", "Trước Khi", "Hiện Tại")):
                cnt[m] += 1
    return [name for name, c in cnt.most_common(max_entities) if c >= 3]


def _extract_tagged(raw_output: str, start_tag: str, end_tag: str) -> str:
    txt = (raw_output or "").strip()
    m = re.search(rf"{re.escape(start_tag)}\s*([\s\S]*?)\s*{re.escape(end_tag)}", txt)
    if m:
        return m.group(1).strip()
    fence = re.search(r"```(?:\w+)?\s*([\s\S]*?)\s*```", txt)
    if fence:
        return fence.group(1).strip()
    return txt


def run_codex_exec(
    work_dir: Path,
    tag: str,
    prompt_text: str,
    codex_model: str = "gpt-6-luna",
    effort: str = "low",
    timeout: int = 240,
) -> tuple[bool, str, bool]:
    """Chạy Codex CLI (`codex exec`) duy nhất — tuyệt đối không dùng agy hay claude."""
    tmp_dir = work_dir / "_zh_translate_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    last_err = "Codex CLI không phản hồi"

    for attempt in range(1, 4):
        uid = uuid.uuid4().hex[:8]
        out_file = tmp_dir / f"out_{tag}_{attempt}_{uid}.txt"
        cmd = [
            "codex", "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "-s", "read-only",
            "-C", str(work_dir),
            "-c", f'model_reasoning_effort="{effort}"',
        ]
        if codex_model:
            cmd.extend(["-m", codex_model])
        cmd.extend(["-o", str(out_file), "-"])

        try:
            res = subprocess.run(
                cmd,
                input=prompt_text,
                cwd=str(work_dir),
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=timeout,
            )
            msg_text = out_file.read_text(encoding="utf-8", errors="replace") if out_file.exists() else ""
            reply = (msg_text or res.stdout or "").strip()
            combined = (res.stdout or "") + "\n" + (res.stderr or "") + ("\n" + msg_text if msg_text else "")

            if res.returncode == 0 and reply:
                return True, reply, False
            if HARD_QUOTA_RE.search(combined):
                return False, combined[-500:].strip(), True
            if TRANSIENT_RATE_RE.search(combined):
                last_err = combined[-400:].strip()
                time.sleep(min(60, 15 * attempt))
                continue
            last_err = f"Exit={res.returncode}: {combined[-400:].strip()}"
        except FileNotFoundError:
            return False, "Không tìm thấy lệnh `codex` trong PATH.", True
        except subprocess.TimeoutExpired:
            last_err = f"Codex quá thời gian ({timeout}s) lần {attempt}"
        finally:
            try:
                if out_file.exists():
                    out_file.unlink()
            except OSError:
                pass
    return False, last_err, False


def extract_batch_glossary_codex(
    batch_items: list[tuple[int, str, list[str]]],
    glossary: dict,
    work_dir: Path,
    codex_model: str = "gpt-6-luna",
    effort: str = "low",
    vi_hints: list[str] | None = None,
) -> tuple[bool, int, str, bool]:
    """Lượt 1: Nhờ Codex trích xuất tên riêng mới từ lô chương raw Trung để khóa trước khi dịch."""
    samples: list[str] = []
    total_c = 0
    for ch_num, title, paras in batch_items:
        head = f"[Chương {ch_num}: {title}]\n" if title else f"[Chương {ch_num}]\n"
        body = "\n".join(paras)
        snippet = head + (body[:1400] + ("\n...\n" + body[-600:] if len(body) > 2000 else body[1400:]))
        if total_c + len(snippet) > 12000 and samples:
            break
        samples.append(snippet)
        total_c += len(snippet)

    if not samples:
        return True, 0, "", False

    locked_preview = {
        sec: glossary.get(sec, {})
        for sec in GLOSSARY_SECTIONS
        if glossary.get(sec)
    }
    hints_block = ""
    if vi_hints:
        hints_block = "\nGợi ý tên tiếng Việt đã xuất hiện ở phần trước (hãy ưu tiên khớp âm này nếu gặp chữ Hán tương ứng): " + ", ".join(vi_hints[:50])

    prompt = f"""Bạn là chuyên gia từ điển Hán-Việt cho tiểu thuyết thể loại `{glossary.get('genre', 'đô thị')}`.
Tất cả văn bản nằm dưới đây; KHÔNG dùng công cụ, KHÔNG chạy lệnh, KHÔNG đọc/ghi file.

NHIỆM VỤ: Trích xuất CÁC TÊN RIÊNG & THUẬT NGỮ MỚI (chưa có trong BẢNG ĐÃ KHÓA) từ đoạn mẫu các chương tiếng Trung bên dưới, ánh xạ chuẩn sang tiếng Việt / âm Hán-Việt để khóa đồng nhất tên suốt cả bộ truyện.

BẢNG ĐÃ KHÓA HIỆN CÓ (KHÔNG thay đổi, KHÔNG lặp lại các khóa này):
{json.dumps(locked_preview, ensure_ascii=False)}
{hints_block}

QUY TẮC:
- Chỉ lấy thực thể riêng lặp lại hoặc quan trọng: `characters` (tên người), `locations` (tỉnh, thành phố, huyện, xã, đường, địa danh), `organizations` (công ty, cơ quan, nhà máy, ban ngành, tông môn), `titles_positions` (chức vụ hành chính/quân đội/công ty như 市委书记 -> Bí thư Thành ủy), `terms` (thuật ngữ/biệt danh đặc thù).
- Tiếng Việt phải chuẩn Hán-Việt tự nhiên (vd: 林峰 -> Lâm Phong, 青江市 -> thành phố Thanh Giang, 红星机械厂 -> Nhà máy Cơ khí Hồng Tinh), tuyệt đối không để sót chữ Hán trong giá trị tiếng Việt.
- Chỉ trả về JSON hợp lệ đặt đúng giữa hai thẻ:
<<<GLOSSARY_START>>>
{{"characters": {{}}, "locations": {{}}, "organizations": {{}}, "titles_positions": {{}}, "terms": {{}}}}
<<<GLOSSARY_END>>>

DỮ LIỆU MẪU TIẾNG TRUNG:
{chr(10).join(samples)}"""

    tag = f"gl_{batch_items[0][0]:04d}_{batch_items[-1][0]:04d}"
    ok, reply, hit_quota = run_codex_exec(work_dir, tag, prompt, codex_model=codex_model, effort=effort, timeout=240)
    if not ok:
        return False, 0, reply, hit_quota

    raw_json = _extract_tagged(reply, "<<<GLOSSARY_START>>>", "<<<GLOSSARY_END>>>")
    try:
        parsed = json.loads(raw_json)
        if not isinstance(parsed, dict):
            return False, 0, "JSON glossary không phải object", False
    except Exception as e:
        return False, 0, f"Lỗi parse JSON glossary: {e}", False

    added = merge_glossary_append_only(glossary, parsed)
    return True, added, "", False


def _entity_present(vi_val: str, vi_low: str, exact: bool = True) -> bool:
    """Kiểm tra thực thể tiếng Việt có mặt; cho phép chèn tối đa 1-2 từ nối đối với địa danh/tổ chức/chức vụ."""
    val = re.sub(r"\s+", " ", vi_val.strip().lower())
    hay = re.sub(r"\s+", " ", vi_low)
    if val in hay:
        return True
    if exact:
        return False
    tokens = val.split()
    if len(tokens) < 2:
        return False
    pattern = r"\b" + r"(?:\s+\S+){0,2}\s+".join(re.escape(t) for t in tokens) + r"\b"
    return bool(re.search(pattern, hay))


def validate_zh_translation(
    zh_paras: list[str],
    vi_text: str,
    chapter_num: int,
    filtered_glossary: dict[str, dict[str, str]],
) -> tuple[bool, list[str], dict]:
    """Cổng kiểm duyệt 5 lớp: định dạng tiêu đề, 0 CJK, tỷ lệ độ dài, số đoạn, đủ tên riêng đã khóa."""
    reasons: list[str] = []
    vi_nfc = unicodedata.normalize("NFC", (vi_text or "").replace("\r\n", "\n").replace("\r", "\n"))
    lines = [ln.strip() for ln in vi_nfc.splitlines() if ln.strip()]
    if len(lines) < max(2, min(4, len(zh_paras) + 1)):
        return False, ["Số dòng bản dịch quá ít."], {}

    if not re.match(rf"^Chương\s+{chapter_num}(?:\b|:|$)", lines[0], re.IGNORECASE):
        reasons.append(f"Dòng đầu tiên phải bắt đầu bằng 'Chương {chapter_num}'.")

    cjk_left = CJK_ALL_RE.findall(vi_nfc)
    if cjk_left:
        reasons.append(f"Còn sót {len(cjk_left)} ký tự/dấu câu tiếng Trung ({''.join(cjk_left[:8])}).")

    zh_body = "\n".join(zh_paras)
    vi_body = "\n".join(lines[1:])
    zh_cjk_len = max(1, len(CJK_CHAR_RE.findall(zh_body)))
    ratio = len(vi_body) / zh_cjk_len
    min_r = 1.8 if zh_cjk_len < 300 else 2.0
    max_r = 6.8 if zh_cjk_len < 300 else 5.8
    if ratio < min_r:
        reasons.append(f"Bản dịch quá ngắn/có dấu hiệu tóm tắt (tỷ lệ Việt/Trung {ratio:.2f} < {min_r}).")
    elif ratio > max_r:
        reasons.append(f"Bản dịch dài bất thường/có dấu hiệu thêm thắt (tỷ lệ Việt/Trung {ratio:.2f} > {max_r}).")

    orig_p = len(zh_paras)
    new_p = len(lines) - 1
    if orig_p >= 3:
        min_p = max(2, int(orig_p * 0.70))
        max_p = max(orig_p + 3, int(orig_p * 1.40))
        if new_p < min_p:
            reasons.append(f"Số đoạn bị gộp/mất quá nhiều ({new_p} < {min_p} của {orig_p}).")
        elif new_p > max_p:
            reasons.append(f"Số đoạn bị tách dư bất thường ({new_p} > {max_p} của {orig_p}).")

    vi_low = vi_nfc.lower()
    missing_entities: list[str] = []
    for sec in ("characters", "locations", "organizations", "titles_positions"):
        is_exact = sec == "characters"
        for zh_k, vi_v in filtered_glossary.get(sec, {}).items():
            if len(zh_k) >= 2 and not _entity_present(vi_v, vi_low, exact=is_exact):
                missing_entities.append(f"{zh_k} -> {vi_v}")
    if missing_entities:
        reasons.append("Thiếu hoặc dịch sai tên đã khóa: " + "; ".join(missing_entities[:8]))

    metrics = {
        "zh_cjk": zh_cjk_len,
        "vi_chars": len(vi_body),
        "ratio": round(ratio, 2),
        "orig_paras": orig_p,
        "new_paras": new_p,
    }
    return len(reasons) == 0, reasons, metrics


def _chunk_zh_paragraphs(zh_paras: list[str], max_cjk: int = 4200) -> list[list[str]]:
    chunks: list[list[str]] = []
    cur: list[str] = []
    cur_cjk = 0
    for p in zh_paras:
        p_cjk = len(CJK_CHAR_RE.findall(p))
        if cur and cur_cjk + p_cjk > max_cjk:
            chunks.append(cur)
            cur = [p]
            cur_cjk = p_cjk
        else:
            cur.append(p)
            cur_cjk += p_cjk
    if cur:
        chunks.append(cur)
    return chunks


def _build_translation_prompt(
    ch_num: int,
    zh_title: str,
    zh_paras: list[str],
    glossary: dict,
    filtered_glossary: dict[str, dict[str, str]],
    prev_summary: str = "",
    qa_feedback: list[str] | None = None,
    chunk_note: str = "",
    include_header: bool = True,
) -> str:
    glossary_lines: list[str] = []
    for sec, label in (
        ("characters", "Nhân vật"),
        ("locations", "Địa danh"),
        ("organizations", "Tổ chức/Cơ quan"),
        ("titles_positions", "Chức vụ/Danh xưng"),
        ("terms", "Thuật ngữ"),
    ):
        items = filtered_glossary.get(sec)
        if items:
            glossary_lines.append(f"- {label}: " + "; ".join(f"{k} = {v}" for k, v in items.items()))
    glossary_block = "\n".join(glossary_lines) if glossary_lines else "- (Chưa có mục khóa riêng trong chương này; hãy dịch tên riêng/chức vụ/địa danh theo đúng âm Hán-Việt chuẩn.)"

    ctx_block = (
        f"\nBỐI CẢNH THAM KHẢO TỪ CHƯƠNG TRƯỚC (chỉ dùng để hiểu đúng quan hệ/xưng hô, TUYỆT ĐỐI KHÔNG chép lại vào bản dịch):\n{prev_summary}\n"
        if prev_summary
        else ""
    )
    retry_block = (
        "\n\nLẦN THỬ TRƯỚC BỊ TỪ CHỐI VÌ CÁC LỖI SAU (PHẢI SỬA TRIỆT ĐỂ):\n" + "\n".join(f"- {r}" for r in qa_feedback)
        if qa_feedback
        else ""
    )

    header_rule = (
        f"- Dòng đầu tiên PHẢI bắt đầu bằng đúng `Chương {ch_num}: <Tiêu đề dịch tiếng Việt>`"
        + (f" (dịch chính xác từ `{zh_title}`)." if zh_title else ".")
        if include_header
        else "- Không lặp lại tiêu đề `Chương ...` ở đầu đoạn nối này; dịch thẳng từng đoạn tương ứng."
    )

    raw_block = (f"Tiêu đề gốc: {zh_title}\n\n" if (include_header and zh_title) else "") + "\n\n".join(zh_paras)
    return f"""Bạn là dịch giả văn học Trung-Việt chuyên nghiệp (thể loại: {glossary.get('genre', 'đô thị')}).
Toàn bộ văn bản gốc đã nằm bên dưới. KHÔNG dùng công cụ, KHÔNG chạy lệnh, KHÔNG đọc/ghi file.

QUY TẮC TỐI QUAN TRỌNG:
1. Dịch ĐẦY ĐỦ VÀ TRUNG THỰC 100% từ văn bản tiếng Trung gốc {chunk_note} sang tiếng Việt tự nhiên, trôi chảy.
2. TUYỆT ĐỐI CẤM bịa đặt, thêm thắt chi tiết không có trong bản gốc, cấm cắt bỏ, cấm tóm tắt, cấm thay đổi trật tự sự kiện, số liệu, ngày tháng, tiền tệ, chức vụ, vị trí hay địa danh.
3. BẮT BUỘC dùng chính xác từng chữ mọi tên riêng/thuật ngữ trong BẢNG TỪ ĐIỂN KHÓA:
{glossary_block}
   (Lưu ý: nếu hai mục khóa gối lên nhau trong cùng một cụm chữ Hán — ví dụ `青江市委 = Thành ủy Thanh Giang` và `市委副书记 = Phó Bí thư Thành ủy` trong `青江市委副书记` — PHẢI giữ đầy đủ cả hai thành phần: `Phó Bí thư Thành ủy Thanh Giang`, tuyệt đối không bỏ sót phần địa danh/tổ chức.)
4. Quy tắc xưng hô: {glossary.get('pronoun_rules', '')}
5. {header_rule}
6. Giữ nguyên cấu trúc đoạn văn tương ứng 1-1 với bản gốc (mỗi đoạn cách nhau đúng 1 dòng trống), 0 ký tự hay dấu câu tiếng Trung sót lại.
7. Bọc kết quả giữa đúng hai thẻ:
<<<TRANSLATION_START>>>
(bản dịch tiếng Việt hoàn chỉnh)
<<<TRANSLATION_END>>>{ctx_block}{retry_block}

VĂN BẢN TIẾNG TRUNG GỐC:
{raw_block}"""


def translate_chapter_codex(
    ch_num: int,
    zh_title: str,
    zh_paras: list[str],
    glossary: dict,
    work_dir: Path,
    codex_model: str = "gpt-6-luna",
    effort: str = "low",
    prev_summary: str = "",
) -> tuple[bool, str, dict | str, bool]:
    """Dịch trọn vẹn 1 chương raw Trung -> Việt bằng Codex CLI kèm kiểm duyệt QA 5 lớp."""
    total_cjk = sum(len(CJK_CHAR_RE.findall(p)) for p in zh_paras) + len(CJK_CHAR_RE.findall(zh_title))
    chunks = _chunk_zh_paragraphs(zh_paras, max_cjk=4200) if total_cjk > 4500 else [zh_paras]

    combined_vi_paras: list[str] = []
    final_title = f"Chương {ch_num}"
    qa_metrics: dict = {}

    for c_idx, ch_paras in enumerate(chunks):
        is_first = c_idx == 0
        chunk_raw = (zh_title if is_first else "") + "\n" + "\n".join(ch_paras)
        f_gloss = filter_glossary_for_text(glossary, chunk_raw)
        c_note = f"(phần {c_idx + 1}/{len(chunks)})" if len(chunks) > 1 else ""
        qa_feedback: list[str] | None = None
        chunk_ok = False
        chunk_err = ""

        for attempt in range(1, 4):
            prompt = _build_translation_prompt(
                ch_num,
                zh_title if is_first else "",
                ch_paras,
                glossary,
                f_gloss,
                prev_summary=prev_summary if is_first else "",
                qa_feedback=qa_feedback,
                chunk_note=c_note,
                include_header=is_first,
            )
            ok, reply, hit_quota = run_codex_exec(
                work_dir, f"tr_c{ch_num:04d}_{c_idx:02d}", prompt, codex_model=codex_model, effort=effort, timeout=240
            )
            if hit_quota:
                return False, "", reply, True
            if not ok:
                chunk_err = reply
                continue

            extracted = _extract_tagged(reply, "<<<TRANSLATION_START>>>", "<<<TRANSLATION_END>>>")
            candidate_for_qa = extracted if is_first else f"Chương {ch_num}\n\n{extracted}"
            v_ok, reasons, metrics = validate_zh_translation(ch_paras, candidate_for_qa, ch_num, f_gloss)
            if v_ok:
                vi_lines = [ln.strip() for ln in unicodedata.normalize("NFC", extracted).splitlines() if ln.strip()]
                if is_first:
                    final_title = vi_lines[0]
                    combined_vi_paras.extend(vi_lines[1:])
                else:
                    combined_vi_paras.extend(vi_lines)
                qa_metrics = metrics
                chunk_ok = True
                break
            qa_feedback = reasons
            chunk_err = "; ".join(reasons)

        if not chunk_ok:
            return False, "", chunk_err, False

    full_vi = final_title + "\n\n" + "\n\n".join(combined_vi_paras) + "\n"
    return True, unicodedata.normalize("NFC", full_vi), qa_metrics, False


def translate_novel_dir(
    target_dir: str | Path,
    codex_model: str = "gpt-6-luna",
    effort: str = "low",
    genre: str = "đô thị, hiện đại",
    pronoun_rules: str = "",
    seed_vi_dir: str | Path | None = None,
    start: int = 1,
    end: int | None = None,
    limit: int = 0,
    batch_size: int = 20,
    workers: int = 4,
    wait_quota_min: int = 0,
    force: bool = False,
    rebuild_full: bool = False,
    dry_run: bool = False,
    log=print,
) -> dict:
    """Điều phối dịch toàn bộ thư mục chương raw tiếng Trung -> tiếng Việt bằng Codex CLI duy nhất."""
    root = Path(target_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Không tìm thấy thư mục: {root}")

    files = sorted(
        (p for p in root.iterdir() if p.is_file() and CHUONG_RE.match(p.name)),
        key=lambda p: int(CHUONG_RE.match(p.name).group(1)),
    )
    if not files:
        raise FileNotFoundError(f"Không tìm thấy file Chuong_XXXX.txt trong: {root}")

    raw_dir = root / "_raw_zh"
    state_path = root / "_translate_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if (state_path.exists() and not force) else {}

    # Xác định chương nào còn ở tiếng Trung raw (hoặc lấy lại từ _raw_zh khi --force)
    candidates: list[tuple[int, Path]] = []
    for fp in files:
        ch_num = int(CHUONG_RE.match(fp.name).group(1))
        if ch_num < start or (end is not None and ch_num > end):
            continue
        if not force and state.get(f"Chuong_{ch_num:04d}", {}).get("status") == "done":
            continue
        raw_fp = raw_dir / fp.name
        txt = (raw_fp if (force and raw_fp.exists()) else fp).read_text(encoding="utf-8-sig", errors="replace")
        if is_raw_chinese_text(txt) or (force and raw_fp.exists()):
            candidates.append((ch_num, fp))

    if limit > 0:
        candidates = candidates[:limit]

    log(f"Dịch Raw Trung -> Việt (CODEX ONLY: {codex_model}, effort={effort}) | Thư mục: {root.name}")
    log(f"Tổng file chương: {len(files)} | Cần dịch: {len(candidates)} | Đã hoàn thành: {sum(1 for v in state.values() if v.get('status') == 'done')}")

    if dry_run or not candidates:
        return {
            "ok": True,
            "translated": 0,
            "failed": 0,
            "pending": len(candidates),
            "quota_stopped": False,
            "out_dir": str(root),
        }

    raw_dir.mkdir(parents=True, exist_ok=True)
    glossary = load_glossary(root, genre=genre, pronoun_rules=pronoun_rules)
    vi_hints = seed_vietnamese_hints(seed_vi_dir) if seed_vi_dir else None

    # Chuẩn bị và backup _raw_zh/ trước khi dịch
    prepared: list[tuple[int, Path, str, list[str]]] = []
    for ch_num, fp in candidates:
        raw_fp = raw_dir / fp.name
        if not raw_fp.exists():
            raw_fp.write_text(fp.read_text(encoding="utf-8-sig", errors="replace"), encoding="utf-8")
        raw_text = raw_fp.read_text(encoding="utf-8-sig", errors="replace")
        zh_title, zh_paras = clean_raw_zh_chapter(raw_text)
        if not zh_paras:
            zh_paras = [zh_title] if zh_title else []
        prepared.append((ch_num, fp, zh_title, zh_paras))

    ok_cnt = 0
    fail_cnt = 0
    quota_stopped = False

    try:
        batches = [prepared[i : i + max(1, batch_size)] for i in range(0, len(prepared), max(1, batch_size))]
        for b_idx, batch in enumerate(batches, 1):
            if quota_stopped:
                break

            # Pha 1: Khóa từ điển tăng dần cho lô hiện tại trước khi dịch song song
            gl_inputs = [(ch, t, ps) for ch, _, t, ps in batch]
            while True:
                g_ok, added, g_err, g_quota = extract_batch_glossary_codex(
                    gl_inputs, glossary, root, codex_model=codex_model, effort=effort, vi_hints=vi_hints
                )
                if g_quota:
                    if wait_quota_min > 0:
                        log(f"⏸️  Codex chạm hạn mức khi trích từ điển lô {b_idx}; chờ {wait_quota_min} phút để tiếp tục...")
                        time.sleep(wait_quota_min * 60)
                        continue
                    log(f"⏸️  Codex chạm hạn mức ở lô {b_idx}/{len(batches)} -> đã lưu trạng thái để chạy tiếp lần sau.")
                    quota_stopped = True
                    break
                if g_ok:
                    save_glossary(root, glossary)
                    total_gl = sum(len(glossary.get(s, {})) for s in GLOSSARY_SECTIONS)
                    log(f"[GLOSSARY Lô {b_idx}/{len(batches)}] Thêm {added} thực thể mới (Tổng đã khóa: {total_gl})", flush=True)
                else:
                    log(f"⚠️  [GLOSSARY Lô {b_idx}] Bỏ qua trích mới ({g_err}), dùng {sum(len(glossary.get(s, {})) for s in GLOSSARY_SECTIONS)} khóa hiện có.", flush=True)
                break

            if quota_stopped:
                break

            # Pha 2: Dịch song song các chương trong lô bằng Codex CLI duy nhất
            def worker(item):
                ch_num, fp, zh_title, zh_paras = item
                try:
                    t_ok, vi_txt, info, hit_q = translate_chapter_codex(
                        ch_num, zh_title, zh_paras, glossary, root, codex_model=codex_model, effort=effort
                    )
                    return ch_num, fp, t_ok, vi_txt, info, hit_q
                except Exception as exc:
                    return ch_num, fp, False, "", f"Exception: {exc}", False

            with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
                futs = [ex.submit(worker, it) for it in batch]
                for f in as_completed(futs):
                    ch_num, fp, t_ok, vi_txt, info, hit_q = f.result()
                    key = f"Chuong_{ch_num:04d}"
                    if hit_q:
                        quota_stopped = True
                        log(f"⏸️  Codex chạm hạn mức ở {key} -> dừng an toàn để bạn chạy tiếp sau khi reset.", flush=True)
                        continue
                    with LOCK:
                        if t_ok:
                            ok_cnt += 1
                            tmp = fp.with_suffix(".txt.tmp")
                            tmp.write_text(vi_txt, encoding="utf-8")
                            tmp.replace(fp)
                            state[key] = {"status": "done", "provider": "codex", "metrics": info}
                            log(f"[DỊCH OK] {key} ({ok_cnt} xong | ratio={info.get('ratio')}, paras={info.get('new_paras')})", flush=True)
                        else:
                            fail_cnt += 1
                            state[key] = {"status": "failed", "error": str(info)[:240]}
                            log(f"[DỊCH LỖI] {key}: {str(info)[:180]}", flush=True)
                        tmp_s = state_path.with_suffix(".json.tmp")
                        tmp_s.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
                        tmp_s.replace(state_path)

            if quota_stopped and wait_quota_min > 0:
                quota_stopped = False
                log(f"⏸️  Đợi {wait_quota_min} phút trước khi thử lại lô {b_idx}...", flush=True)
                time.sleep(wait_quota_min * 60)

        if rebuild_full and not quota_stopped:
            nums = [int(CHUONG_RE.match(p.name).group(1)) for p in files]
            title_prefix = root.name
            existing_full = sorted(root.glob("*_FULL.txt"))
            if existing_full:
                m = re.match(r"^(.*)_C\d+-\d+_FULL\.txt$", existing_full[0].name)
                if m and m.group(1):
                    title_prefix = m.group(1)
            full_p, cnt = E.merge_files(str(root), title_prefix, min(nums), max(nums))
            log(f"📚 Đã gộp {cnt} chương vào: {full_p}", flush=True)
    finally:
        tmp_dir = root / "_zh_translate_tmp"
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)

    return {
        "ok": fail_cnt == 0 and not quota_stopped,
        "translated": ok_cnt,
        "failed": fail_cnt,
        "quota_stopped": quota_stopped,
        "glossary_total": sum(len(glossary.get(s, {})) for s in GLOSSARY_SECTIONS),
        "out_dir": str(root),
    }
