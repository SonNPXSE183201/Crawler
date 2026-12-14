#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Biên tập mượt các chương bản convert thô bằng CLI sẵn có (agy/codex/claude), khóa tên riêng & kiểm duyệt QA tự động."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import threading
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from clean_chapters import clean_novel_chapters, rebuild_full_file  # noqa: E402
from detect_convert import (  # noqa: E402
    CJK_RE,
    END_PUNCT,
    HARD_VIETPHRASE_RE,
    configure_utf8_streams,
    format_ranges,
    list_chapter_files,
    scan_novel,
)
from novel_tool import extract as X  # noqa: E402

QUOTA_PATTERNS = re.compile(
    r"429|resource_exhausted|exhausted your capacity|quota will reset|rate[_ ]?limit|"
    r"too many requests|credit balance|overloaded|usage limit|usage_limit_reached|"
    r"insufficient_quota|hit your usage limit",
    re.I,
)

ENTITY_RE = re.compile(
    r"\b([A-ZÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬĐÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴ]"
    r"[a-zàáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]+"
    r"(?:\s+[A-ZÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬĐÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴ]"
    r"[a-zàáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]+){1,3})\b"
)

STOP_ENTITIES = {
    "Lúc Này", "Bất Quá", "Tuy Nhiên", "Nhưng Mà", "Thế Nhưng", "Sau Khi", "Trước Khi",
    "Hiện Tại", "Ngày Thứ", "Một Chút", "Không Có", "Không Biết", "Có Thể", "Chỉ Là",
    "Cũng Không", "Đương Nhiên", "Bởi Vì", "Nếu Như", "Cho Nên", "Mặc Dù", "Đột Nhiên",
    "Kỳ Thật", "Thật Ra", "Mọi Người", "Nghe Vậy", "Nói Xong", "Vừa Dứt", "Nói Thật",
    "Thế Là", "Sau Đó", "Hơn Nữa", "Ngoài Ra", "Mặt Khác", "Đồng Thời", "Còn Về",
    "Về Phần", "Thậm Chí", "Chẳng Qua", "Chỉ Có", "Không Phải", "Không Chỉ", "Trừ Phi",
    "Ngoại Trừ", "Càng Không", "Chính Là", "Cũng Chỉ", "Chỉ Thấy", "Chỉ Nghe", "Vừa Mới",
    "Chẳng Lẽ", "Quả Nhiên", "Quả Thật", "Rất Nhanh", "Lập Tức", "Sau Này", "Trước Đây",
    "Bây Giờ", "Hôm Nay", "Ngày Mai", "Ngày Hôm", "Sáng Sớm", "Buổi Sáng", "Buổi Trưa",
    "Buổi Chiều", "Buổi Tối", "Đêm Nay", "Nửa Đêm", "Ngày Đầu", "Mấy Ngày", "Vài Ngày",
    "Một Ngày", "Tháng Giêng", "Tháng Hai", "Tháng Ba", "Tháng Tư", "Tháng Năm",
    "Tháng Sáu", "Tháng Bảy", "Tháng Tám", "Tháng Chín", "Tháng Mười", "Cuối Cùng",
    "Cười Cười", "Gật Đầu", "Lắc Đầu", "Thở Dài", "Nhíu Mày", "Trầm Mặc", "Hừ Lạnh",
    "Nói Rồi", "Vừa Nói", "Nghĩ Tới", "Nghĩ Vậy", "Nhìn Xem", "Trong Lòng", "Bên Cạnh",
    "Đối Diện", "Phía Trước", "Phía Sau", "Trên Mặt", "Trên Tay", "Trong Tay", "Nói Chung",
    "Tổng Cộng", "Kết Quả", "Thực Tế", "Kỳ Thực", "Chính Mình", "Bản Thân", "Cả Hai",
    "Hai Người", "Ba Người", "Mấy Người", "Một Đám", "Tất Cả", "Mọi Thứ", "Đều Là",
}

LOCK = threading.Lock()
EXHAUSTED: set[str] = set()


def _is_valid_entity(candidate: str) -> bool:
    if candidate in STOP_ENTITIES or candidate == "Tàng Thư Viện":
        return False
    first_word = candidate.split()[0]
    if first_word in {
        "Chương", "Quyển", "Hồi", "Tiết", "Ngày", "Tháng", "Năm",
        "Mà", "Là", "Và", "Còn", "Nhưng", "Nếu", "Vì", "Khi",
        "Tại", "Ở", "Của", "Với", "Bị", "Được", "Nhìn", "Thấy", "Nghe", "Nói", "Tàng",
    }:
        return False
    return True


def build_or_load_glossary(novel_dir: Path, report: dict | None = None, force: bool = False) -> dict:
    """Tạo hoặc tải <novel_dir>/_glossary.json để khóa danh sách tên riêng khi dịch."""
    glossary_path = novel_dir / "_glossary.json"
    if glossary_path.exists() and not force:
        try:
            data = json.loads(glossary_path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict) and isinstance(data.get("locked_entities"), list):
                return data
        except Exception:
            pass

    files = list_chapter_files(novel_dir)
    rep_map = {c["chapter"]: c for c in (report or {}).get("chapters", [])}
    clean_files = [fp for num, fp in files if num in rep_map and not rep_map[num]["is_convert"]]
    sample_pool = clean_files if len(clean_files) >= 20 else [fp for _, fp in files]
    if len(sample_pool) > 250:
        step = max(1, len(sample_pool) // 250)
        sample_pool = sample_pool[::step][:250]

    counter: Counter[str] = Counter()
    for fp in sample_pool:
        text = unicodedata.normalize("NFC", fp.read_text(encoding="utf-8-sig", errors="replace"))
        for match in ENTITY_RE.findall(text):
            if _is_valid_entity(match):
                counter[match] += 1

    locked = [ent for ent, cnt in counter.most_common(150) if cnt >= 4]
    data = {
        "novel": novel_dir.name,
        "style_rules": [
            "Chuyển văn phong convert/QT sang tiếng Việt tự nhiên, mạch lạc, đúng ngữ pháp và đủ dấu câu (. , ? ! \"...\").",
            "TUYỆT ĐỐI giữ nguyên 100% nội dung, thứ tự sự kiện, lời thoại, số liệu, ngày tháng và toàn bộ tên riêng trong locked_entities.",
            "Cấm tóm tắt, cấm cắt bỏ đoạn, cấm thêm thắt chi tiết không có trong bản gốc.",
            "Nếu có từ hoặc câu tiếng Trung sót lại thì dịch nghĩa mượt mà sang tiếng Việt.",
        ],
        "locked_entities": locked,
    }
    glossary_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def extract_chapter_entities(text: str, global_entities: list[str]) -> list[str]:
    """Lọc danh sách tên riêng xuất hiện trong chương hiện tại để ép AI giữ nguyên."""
    nfc_text = unicodedata.normalize("NFC", text)
    found: list[tuple[int, str]] = []
    seen: set[str] = set()
    for ent in global_entities:
        cnt = nfc_text.count(ent)
        if cnt >= 1:
            found.append((cnt, ent))
            seen.add(ent)

    local_counts = Counter(m for m in ENTITY_RE.findall(nfc_text) if _is_valid_entity(m))
    for ent, cnt in local_counts.most_common(40):
        if cnt >= 2 and ent not in seen:
            found.append((cnt, ent))
            seen.add(ent)

    found.sort(key=lambda item: (-item[0], -len(item[1]), item[1]))
    return [ent for _, ent in found[:40]]


def build_polish_prompt(
    chapter_num: int,
    raw_text: str,
    locked_entities: list[str],
    style_rules: list[str],
    qa_feedback: list[str] | None = None,
    inline_warning: bool = False,
) -> str:
    """Tạo prompt biên tập chương với thẻ bao <<<CHAPTER_START>>> ... <<<CHAPTER_END>>>."""
    entities_str = ", ".join(locked_entities) if locked_entities else "(giữ nguyên mọi tên riêng trong văn bản gốc)"
    rules_block = "\n".join(f"- {r}" for r in style_rules)
    retry_note = ""
    if qa_feedback:
        retry_note = (
            "\n\nLẦN THỬ TRƯỚC BỊ TỪ CHỐI VÌ CÁC LỖI SAU (PHẢI SỬA TRIỆT ĐỂ):\n"
            + "\n".join(f"- {err}" for err in qa_feedback)
        )
    tool_note = (
        "All chapter text is provided inline below. Do NOT run any tools, shell commands, or read/write files.\n"
        if inline_warning
        else ""
    )

    return f"""Bạn là biên tập viên dịch thuật tiểu thuyết tiếng Việt chuyên nghiệp.
{tool_note}Nhiệm vụ: Biên tập và dịch mượt lại toàn bộ Chương {chapter_num} dưới đây từ bản convert thô (QT) sang văn phong tiểu thuyết tiếng Việt tự nhiên, trôi chảy, rõ nghĩa, khôi phục đầy đủ dấu câu.

QUY TẮC BẮT BUỘC:
{rules_block}
- Dòng đầu tiên PHẢI bắt đầu bằng đúng `Chương {chapter_num}: <Tên chương mượt, tự nhiên>`.
- Danh sách tên riêng/thuật ngữ PHẢI giữ nguyên chính xác từng chữ: {entities_str}
- Giữ định dạng các đoạn văn cách nhau bằng 1 dòng trống.
- Bọc toàn bộ kết quả chương hoàn chỉnh ở giữa hai dòng đánh dấu chính xác:
<<<CHAPTER_START>>>
(nội dung chương đã biên tập)
<<<CHAPTER_END>>>
- Không thêm lời bình luận hay giải thích ngoài hai thẻ đánh dấu trên.{retry_note}

NỘI DUNG GỐC CẦN BIÊN TẬP:
{raw_text.strip()}"""


def extract_polished_chapter(raw_output: str) -> str:
    """Tách văn bản chương sạch từ giữa thẻ <<<CHAPTER_START>>> và <<<CHAPTER_END>>>."""
    cleaned = (raw_output or "").strip()
    m = re.search(r"<<<CHAPTER_START>>>\s*([\s\S]*?)\s*<<<CHAPTER_END>>>", cleaned)
    if m:
        return m.group(1).strip()
    fence = re.search(r"```(?:\w+)?\s*([\s\S]*?)\s*```", cleaned)
    if fence:
        return fence.group(1).strip()
    return cleaned


def validate_polished(
    orig_text: str,
    polished_text: str,
    chapter_num: int,
    locked_entities: list[str],
) -> tuple[bool, list[str], dict]:
    """Cổng kiểm duyệt QA: kiểm tra tiêu đề, độ dài, số đoạn, dấu câu, chữ Hán và tên nhân vật."""
    reasons: list[str] = []
    orig_nfc = unicodedata.normalize("NFC", orig_text.replace("\r\n", "\n").replace("\r", "\n"))
    new_nfc = unicodedata.normalize("NFC", polished_text.replace("\r\n", "\n").replace("\r", "\n"))

    orig_lines = [ln.strip() for ln in orig_nfc.splitlines() if ln.strip()]
    new_lines = [ln.strip() for ln in new_nfc.splitlines() if ln.strip()]
    if len(new_lines) < 4:
        return False, ["Số dòng nội dung quá ít (< 4 dòng)."], {}

    if not re.match(rf"^Chương\s+{chapter_num}(?:\b|:|$)", new_lines[0], re.I):
        reasons.append(f"Dòng đầu tiên không bắt đầu bằng 'Chương {chapter_num}'.")

    orig_body = "\n".join(orig_lines[1:]) if len(orig_lines) > 1 else orig_nfc
    new_body = "\n".join(new_lines[1:])
    len_ratio = len(new_body) / max(1, len(orig_body))
    if len_ratio < 0.72:
        reasons.append(f"Nội dung bị rút ngắn bất thường (tỷ lệ độ dài {len_ratio:.2f} < 0.72).")
    elif len_ratio > 1.32:
        reasons.append(f"Nội dung bị kéo dài bất thường (tỷ lệ độ dài {len_ratio:.2f} > 1.32).")

    orig_paras = max(1, len(orig_lines) - 1)
    new_paras = max(1, len(new_lines) - 1)
    if new_paras < max(4, int(orig_paras * 0.50)):
        reasons.append(f"Số đoạn văn bị giảm quá nhiều ({new_paras} < 50% của {orig_paras}).")

    cjk_left = len(CJK_RE.findall(new_nfc))
    if cjk_left > 0:
        reasons.append(f"Vẫn còn {cjk_left} ký tự Hán/ngoặc Trung chưa dịch.")

    long_new = [ln for ln in new_lines[1:] if len(ln) > 20]
    no_punct_ratio = sum(1 for ln in long_new if ln[-1] not in END_PUNCT) / max(1, len(long_new))
    if no_punct_ratio > 0.15:
        reasons.append(f"Tỷ lệ dòng thiếu dấu chấm câu vẫn cao ({no_punct_ratio:.0%} > 15%).")

    orig_vp = len(HARD_VIETPHRASE_RE.findall(orig_body))
    new_vp = len(HARD_VIETPHRASE_RE.findall(new_body))
    if new_vp > 2 and (orig_vp <= 2 or new_vp >= orig_vp):
        reasons.append(f"Vẫn còn nhiều cụm từ convert thô VietPhrase ({new_vp} cụm).")

    freq_entities = [ent for ent in locked_entities if orig_nfc.count(ent) >= 3][:10]
    if freq_entities:
        missing_high = [ent for ent in freq_entities if orig_nfc.count(ent) >= 5 and ent.lower() not in new_nfc.lower()]
        present_cnt = sum(1 for ent in freq_entities if ent.lower() in new_nfc.lower())
        if missing_high:
            reasons.append(f"Thiếu tên riêng quan trọng: {', '.join(missing_high)}.")
        elif present_cnt / len(freq_entities) < 0.85:
            missing_all = [ent for ent in freq_entities if ent.lower() not in new_nfc.lower()]
            reasons.append(f"Mất quá nhiều tên riêng: {', '.join(missing_all)}.")

    metrics = {
        "len_ratio": round(len_ratio, 3),
        "orig_paras": orig_paras,
        "new_paras": new_paras,
        "no_punct_ratio": round(no_punct_ratio, 3),
    }
    return len(reasons) == 0, reasons, metrics


def run_provider(
    provider: str,
    novel_dir: Path,
    prompt_file: Path,
    prompt_text: str,
    out_file: Path,
    agy_model: str,
    claude_model: str,
    codex_model: str,
    effort: str,
) -> tuple[bool, str, bool]:
    """Chạy 1 lượt biên tập qua CLI (`agy`, `codex`, hoặc `claude`)."""
    stdin_data: str | None = None
    if provider == "agy":
        short_p = (
            f"Read `{prompt_file}` and follow all instructions strictly. "
            f"Do NOT modify files. Reply ONLY with the polished text wrapped between <<<CHAPTER_START>>> and <<<CHAPTER_END>>>."
        )
        cmd = [
            "agy",
            "--model", agy_model,
            "--dangerously-skip-permissions",
            "--disable-slash-commands",
            "--add-dir", str(novel_dir),
        ]
        if not re.search(r"(-(low|medium|high|xhigh|max)|\((low|medium|high|xhigh|max)\))$", agy_model, re.I):
            cmd.extend(["--effort", effort])
        cmd.extend(["-p", short_p])
    elif provider == "codex":
        out_file.parent.mkdir(parents=True, exist_ok=True)
        if out_file.exists():
            out_file.unlink()
        cmd = [
            "codex", "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "-s", "read-only",
            "-C", str(novel_dir),
            "-c", f'model_reasoning_effort="{effort}"',
        ]
        if codex_model:
            cmd.extend(["-m", codex_model])
        cmd.extend(["-o", str(out_file), "-"])
        stdin_data = prompt_text
    elif provider == "claude":
        cmd = [
            "claude",
            "-p", "Follow all instructions provided on stdin and output ONLY the polished chapter wrapped between <<<CHAPTER_START>>> and <<<CHAPTER_END>>>.",
            "--model", claude_model,
            "--effort", effort,
            "--no-session-persistence",
            "--dangerously-skip-permissions",
            "--add-dir", str(novel_dir),
        ]
        stdin_data = prompt_text
    else:
        raise ValueError(f"Unsupported provider: {provider}")

    res = subprocess.run(
        cmd,
        input=stdin_data,
        stdin=None if stdin_data is not None else subprocess.DEVNULL,
        cwd=str(novel_dir),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=240,
    )

    msg_text = out_file.read_text(encoding="utf-8", errors="replace") if (provider == "codex" and out_file.exists()) else ""
    reply_text = (msg_text or res.stdout or "").strip()
    extracted = extract_polished_chapter(reply_text)
    if res.returncode == 0 and "<<<CHAPTER_START>>>" in reply_text and "<<<CHAPTER_END>>>" in reply_text and len(extracted) > 200:
        return True, extracted, False

    combined = (res.stdout or "") + "\n" + (res.stderr or "") + ("\n" + msg_text if msg_text else "")
    if QUOTA_PATTERNS.search(combined):
        return False, combined[-500:].strip(), True
    if res.returncode != 0:
        return False, f"Exit={res.returncode}: {combined[-500:].strip()}", False
    if len(extracted) > 200:
        return True, extracted, False
    return False, f"Output empty or invalid: {combined[-300:].strip()}", False


def normalize_polished_output(chapter_num: int, polished_text: str) -> str:
    """Chuẩn hóa định dạng file Chuong_XXXX.txt sau khi AI biên tập xong."""
    text = unicodedata.normalize("NFC", polished_text.replace("\r\n", "\n").replace("\r", "\n"))
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    title = X.clean_chapter_title(lines[0])
    body_paras = X.deduplicate_repeated_blocks(lines[1:])
    header = f"Chương {chapter_num}: {title}" if title else f"Chương {chapter_num}"
    return header + "\n\n" + "\n\n".join(body_paras) + "\n"


def polish_one_chapter(
    chapter_num: int,
    chapter_path: Path,
    novel_dir: Path,
    backup_dir: Path,
    tmp_dir: Path,
    glossary: dict,
    providers: list[str],
    agy_model: str,
    claude_model: str,
    codex_model: str,
    effort: str,
) -> tuple[int, bool, str, dict | str]:
    """Biên tập và QA một chương cụ thể."""
    orig_text = chapter_path.read_text(encoding="utf-8-sig", errors="replace")
    locked_entities = extract_chapter_entities(orig_text, glossary.get("locked_entities", []))
    style_rules = glossary.get("style_rules", [])

    prompt_file = tmp_dir / f"in_c{chapter_num:04d}.txt"
    out_file = tmp_dir / f"out_c{chapter_num:04d}.txt"
    qa_feedback: list[str] | None = None
    last_err = "No providers available"
    attempted_any = False

    for prov in providers:
        with LOCK:
            if prov in EXHAUSTED:
                continue
        attempted_any = True
        for attempt in range(1, 3):
            try:
                inline_prompt = build_polish_prompt(
                    chapter_num,
                    orig_text,
                    locked_entities,
                    style_rules,
                    qa_feedback=qa_feedback,
                    inline_warning=(prov == "codex"),
                )
                if prov == "agy":
                    prompt_file.parent.mkdir(parents=True, exist_ok=True)
                    prompt_file.write_text(inline_prompt, encoding="utf-8")

                ok, payload, hit_quota = run_provider(
                    prov,
                    novel_dir,
                    prompt_file,
                    inline_prompt,
                    out_file,
                    agy_model,
                    claude_model,
                    codex_model,
                    effort,
                )
                if hit_quota:
                    with LOCK:
                        EXHAUSTED.add(prov)
                    print(f"[QUOTA] {prov} exhausted -> switching provider (Chuong_{chapter_num:04d})", flush=True)
                    last_err = f"{prov} quota exhausted"
                    break
                if not ok:
                    last_err = payload
                    continue

                normalized = normalize_polished_output(chapter_num, payload)
                qa_ok, qa_reasons, metrics = validate_polished(orig_text, normalized, chapter_num, locked_entities)
                if not qa_ok:
                    qa_feedback = qa_reasons
                    last_err = f"{prov} QA failed (attempt {attempt}): {'; '.join(qa_reasons)}"
                    print(f"[QA RETRY] Chuong_{chapter_num:04d} ({prov}): {'; '.join(qa_reasons)}", flush=True)
                    continue

                backup_dir.mkdir(parents=True, exist_ok=True)
                bak_path = backup_dir / chapter_path.name
                if not bak_path.exists():
                    bak_path.write_text(orig_text, encoding="utf-8")

                tmp_save = chapter_path.with_suffix(".txt.tmp")
                tmp_save.write_text(normalized, encoding="utf-8")
                tmp_save.replace(chapter_path)
                return chapter_num, True, prov, metrics
            except Exception as exc:
                last_err = f"{prov} attempt {attempt}: {exc}"

    if not attempted_any:
        return chapter_num, False, "exhausted", "all_providers_exhausted"
    return chapter_num, False, "none", last_err


def load_state(state_path: Path) -> dict:
    if state_path.exists():
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("completed", {})
                data.setdefault("failed", {})
                return data
        except Exception:
            pass
    return {"completed": {}, "failed": {}}


def save_state(state_path: Path, state: dict) -> None:
    tmp = state_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(state_path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Phát hiện và biên tập mượt lại các chương bản convert thô bằng CLI sẵn có (agy/codex/claude)."
    )
    parser.add_argument("target", help="Thư mục bộ truyện (VD: output/Ten_Truyen)")
    parser.add_argument("--providers", default="agy,codex,claude", help="Thứ tự CLI ưu tiên (mặc định: agy,codex,claude)")
    parser.add_argument("--agy-model", default="Gemini 4 Carbon (Medium)", help="Model cho agy (mặc định: Gemini 4 Carbon (Medium))")
    parser.add_argument("--claude-model", default="sonnet", help="Model cho claude (mặc định: sonnet)")
    parser.add_argument("--codex-model", default="", help="Model cho codex (mặc định: dùng cấu hình codex mặc định)")
    parser.add_argument("--effort", default="low", help="Mức reasoning effort tiết kiệm token (mặc định: low)")
    parser.add_argument("--workers", type=int, default=2, help="Số luồng biên tập song song (mặc định: 2)")
    parser.add_argument("--threshold", type=float, default=0.40, help="Ngưỡng phát hiện convert (mặc định: 0.40)")
    parser.add_argument("--start", type=int, help="Chỉ xử lý từ chương >= START")
    parser.add_argument("--end", type=int, help="Chỉ xử lý đến chương <= END")
    parser.add_argument("--chapters", nargs="*", type=int, help="Chỉ định đích danh danh sách số chương cần biên tập")
    parser.add_argument("--limit", type=int, default=0, help="Giới hạn tối đa số chương xử lý trong lượt này (0 = không giới hạn)")
    parser.add_argument("--all-chapters", action="store_true", help="Biên tập lại mọi chương trong phạm vi lọc thay vì chỉ các chương convert")
    parser.add_argument("--force", action="store_true", help="Biên tập lại cả các chương đã đánh dấu hoàn thành trước đó")
    parser.add_argument("--clean-first", action="store_true", help="Chạy clean_chapters (lọc lặp tiêu đề/đoạn/watermark) trước khi quét")
    parser.add_argument("--rebuild-glossary", action="store_true", help="Tạo lại file _glossary.json từ đầu")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ báo cáo danh sách chương sẽ biên tập, không gọi CLI")
    parser.add_argument("--rebuild-full", action="store_true", help="Gộp lại file *_FULL.txt sau khi biên tập xong")
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_utf8_streams()
    parser = build_parser()
    args = parser.parse_args(argv)

    novel_dir = Path(args.target).resolve()
    if not novel_dir.is_dir():
        print(f"Lỗi: Không tìm thấy thư mục: {novel_dir}", file=sys.stderr)
        return 1

    if args.clean_first:
        clean_stats = clean_novel_chapters(novel_dir, dry_run=args.dry_run)
        print(
            f"[CLEAN] Quét {clean_stats['scanned']:,} | Sửa {clean_stats['modified']:,} | "
            f"Tiêu đề lặp: {clean_stats['dup_headings_removed']:,} | Đoạn lặp: {clean_stats['dup_blocks_removed']:,}",
            flush=True,
        )

    report = scan_novel(novel_dir, threshold=args.threshold)
    all_pairs = dict(list_chapter_files(novel_dir))

    if args.chapters:
        candidates = [c for c in sorted(set(args.chapters)) if c in all_pairs]
    elif args.all_chapters:
        candidates = sorted(all_pairs)
    else:
        candidates = list(report["convert_chapters"])

    if args.start is not None:
        candidates = [c for c in candidates if c >= args.start]
    if args.end is not None:
        candidates = [c for c in candidates if c <= args.end]

    state_path = novel_dir / "_polish_state.json"
    state = load_state(state_path)
    todo = [c for c in candidates if args.force or str(c) not in state["completed"]]
    if args.limit and args.limit > 0:
        todo = todo[: args.limit]

    print(
        f"Truyện: {novel_dir.name} | Tổng={report['total_chapters']:,} | Nghi convert={report['convert_count']:,} | "
        f"Cần biên tập={len(todo):,} ({format_ranges(todo) or 'không có'})",
        flush=True,
    )
    if args.dry_run or not todo:
        if args.rebuild_full and not args.dry_run:
            full_path, count = rebuild_full_file(novel_dir)
            print(f"Đã gộp lại {count:,} chương vào: {full_path}", flush=True)
        return 0

    glossary = build_or_load_glossary(novel_dir, report=report, force=args.rebuild_glossary)
    print(f"Glossary khóa {len(glossary.get('locked_entities', []))} thực thể từ _glossary.json", flush=True)

    providers = [p.strip().lower() for p in args.providers.split(",") if p.strip()]
    backup_dir = novel_dir / "_raw_backup"
    tmp_dir = novel_dir / "_polish_tmp"
    ok_cnt = 0
    fail_cnt = 0
    skipped_quota = 0

    try:
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {
                ex.submit(
                    polish_one_chapter,
                    cnum,
                    all_pairs[cnum],
                    novel_dir,
                    backup_dir,
                    tmp_dir,
                    glossary,
                    providers,
                    args.agy_model,
                    args.claude_model,
                    args.codex_model,
                    args.effort,
                ): cnum
                for cnum in todo
            }
            for fut in as_completed(futs):
                cnum, ok, used_prov, info = fut.result()
                with LOCK:
                    if ok:
                        ok_cnt += 1
                        state["completed"][str(cnum)] = {"provider": used_prov, "metrics": info}
                        state["failed"].pop(str(cnum), None)
                        print(f"[OK] Chuong_{cnum:04d} via {used_prov} ({info})", flush=True)
                    elif used_prov == "exhausted" or "quota exhausted" in str(info):
                        skipped_quota += 1
                    else:
                        fail_cnt += 1
                        state["failed"][str(cnum)] = str(info)[:500]
                        print(f"[FAIL] Chuong_{cnum:04d}: {str(info)[:240]}", flush=True)
                    save_state(state_path, state)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    print(
        f"Hoàn tất đợt biên tập: {ok_cnt} thành công, {fail_cnt} thất bại, "
        f"{skipped_quota} tạm hoãn do hết quota.",
        flush=True,
    )
    if args.rebuild_full and ok_cnt > 0:
        full_path, count = rebuild_full_file(novel_dir)
        print(f"Đã gộp lại {count:,} chương vào: {full_path}", flush=True)

    return 1 if (fail_cnt > 0 and ok_cnt == 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
