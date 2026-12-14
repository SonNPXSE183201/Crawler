#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Biên tập kịch bản/chương `Chuong_XXXX.txt` bằng AI CLI (`codex` / `agy` / `claude`):
  1. Lọc sạch lời chào, giới thiệu kênh, mô tả video, kêu gọi đăng ký của kênh nguồn (đầu/cuối video & đoạn nghi vấn giữa truyện).
  2. Chọn ngẫu nhiên 1-2 chương trong mỗi cụm 20 chương (1-20, 21-40...) để AI viết lời chào + kêu gọi đăng ký đa dạng cho kênh `Tiệm Truyện Đô Thị`.
  3. Hỗ trợ `--ai-mode edges` (siêu nhanh & tiết kiệm token) và `--ai-mode full` (hiệu đính cả chính tả ASR toàn bộ chương).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import threading
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
for p in (str(ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from novel_tool import youtube_cleaner as YC  # noqa: E402
from novel_tool.youtube import merge_youtube_files  # noqa: E402

CHUONG_RE = re.compile(r"^Chuong_(\d+)\.txt$", re.IGNORECASE)
CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff《》「」『』【】]")
QUOTA_PATTERNS = re.compile(
    r"429|resource_exhausted|exhausted your capacity|quota will reset|rate[_ ]?limit|"
    r"too many requests|credit balance|overloaded|usage limit|usage_limit_reached|"
    r"insufficient_quota|hit your usage limit",
    re.I,
)

LOCK = threading.Lock()
EXHAUSTED: set[str] = set()


def configure_utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def extract_tagged_block(raw_output: str) -> str:
    cleaned = (raw_output or "").strip()
    m = re.search(r"<<<SCRIPT_START>>>\s*([\s\S]*?)\s*<<<SCRIPT_END>>>", cleaned)
    if m:
        return m.group(1).strip()
    fence = re.search(r"```(?:\w+)?\s*([\s\S]*?)\s*```", cleaned)
    if fence:
        return fence.group(1).strip()
    return cleaned


def run_cli_provider(
    provider: str,
    work_dir: Path,
    prompt_file: Path,
    prompt_text: str,
    out_file: Path,
    codex_model: str,
    agy_model: str,
    claude_model: str,
    effort: str,
) -> tuple[bool, str, bool]:
    """Chạy 1 lượt gọi CLI (`codex`, `agy`, hoặc `claude`)."""
    stdin_data: str | None = None
    if provider == "agy":
        short_p = (
            f"Read `{prompt_file}` and follow all instructions strictly. "
            f"Do NOT modify files. Reply ONLY with the result wrapped between <<<SCRIPT_START>>> and <<<SCRIPT_END>>>."
        )
        cmd = [
            "agy",
            "--model", agy_model,
            "--dangerously-skip-permissions",
            "--disable-slash-commands",
            "--add-dir", str(work_dir),
        ]
        if not re.search(r"(-(low|medium|high|xhigh|max)|\((low|medium|high|xhigh|max)\))$", agy_model, re.I):
            cmd.extend(["--effort", effort])
        cmd.extend(["-p", short_p])
    elif provider == "codex":
        out_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            if out_file.exists():
                out_file.unlink()
        except OSError:
            pass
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
        stdin_data = prompt_text
    elif provider == "claude":
        cmd = [
            "claude",
            "-p", "Follow all instructions provided on stdin and output ONLY the result wrapped between <<<SCRIPT_START>>> and <<<SCRIPT_END>>>.",
            "--model", claude_model,
            "--effort", effort,
            "--no-session-persistence",
            "--dangerously-skip-permissions",
            "--add-dir", str(work_dir),
        ]
        stdin_data = prompt_text
    else:
        raise ValueError(f"Unsupported provider: {provider}")

    try:
        res = subprocess.run(
            cmd,
            input=stdin_data,
            stdin=None if stdin_data is not None else subprocess.DEVNULL,
            cwd=str(work_dir),
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=240,
        )
    except FileNotFoundError:
        return False, f"CLI `{provider}` chưa được cài đặt trong PATH", True
    except subprocess.TimeoutExpired:
        return False, f"CLI `{provider}` vượt quá thời gian chờ (240s)", False

    msg_text = out_file.read_text(encoding="utf-8", errors="replace") if (provider == "codex" and out_file.exists()) else ""
    reply_text = (msg_text or res.stdout or "").strip()
    extracted = extract_tagged_block(reply_text)
    if res.returncode == 0 and "<<<SCRIPT_START>>>" in reply_text and "<<<SCRIPT_END>>>" in reply_text and extracted:
        return True, extracted, False

    combined = (res.stdout or "") + "\n" + (res.stderr or "") + ("\n" + msg_text if msg_text else "")
    if QUOTA_PATTERNS.search(combined):
        return False, combined[-500:].strip(), True
    if res.returncode != 0:
        return False, f"Exit={res.returncode}: {combined[-500:].strip()}", False
    if extracted and len(extracted) >= 50:
        return True, extracted, False
    return False, f"Output empty or invalid: {combined[-300:].strip()}", False


def _invoke_with_fallback(
    providers: list[str],
    work_dir: Path,
    tag: str,
    prompt_text: str,
    codex_model: str,
    agy_model: str,
    claude_model: str,
    effort: str,
    validator=None,
) -> tuple[bool, str, str]:
    tmp_dir = work_dir / "_yt_edit_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    last_err = "Không có provider khả dụng"

    for prov in providers:
        with LOCK:
            if prov in EXHAUSTED:
                continue
        for attempt in range(1, 3):
            uid = uuid.uuid4().hex[:8]
            prompt_file = tmp_dir / f"in_{tag}_{prov}_{attempt}_{uid}.txt"
            out_file = tmp_dir / f"out_{tag}_{prov}_{attempt}_{uid}.txt"
            try:
                if prov == "agy":
                    prompt_file.write_text(prompt_text, encoding="utf-8")
                ok, payload, hit_quota = run_cli_provider(
                    prov, work_dir, prompt_file, prompt_text, out_file, codex_model, agy_model, claude_model, effort
                )
            finally:
                for p_tmp in (prompt_file, out_file):
                    try:
                        if p_tmp.exists():
                            p_tmp.unlink()
                    except OSError:
                        pass
            if hit_quota:
                with LOCK:
                    EXHAUSTED.add(prov)
                last_err = f"{prov} hết hạn mức / chưa cài"
                break
            if not ok:
                last_err = payload
                continue
            if validator:
                v_ok, reason = validator(payload)
                if not v_ok:
                    last_err = reason
                    prompt_text = prompt_text + f"\n\nLẦN THỬ TRƯỚC KHÔNG ĐẠT ({reason}). HÃY SỬA ĐÚNG YÊU CẦU TRÊN."
                    continue
            return True, payload, prov
    return False, last_err, ""


def _read_chapter(path: Path) -> tuple[str, list[str]]:
    raw = unicodedata.normalize("NFC", path.read_text(encoding="utf-8-sig", errors="replace"))
    lines = [ln.strip() for ln in raw.replace("\r\n", "\n").replace("\r", "\n").splitlines() if ln.strip()]
    if not lines:
        return "", []
    return lines[0], lines[1:]


def _write_chapter(path: Path, header: str, paragraphs: list[str]) -> None:
    body = header.strip() + "\n\n" + "\n\n".join(p.strip() for p in paragraphs if p and p.strip()) + "\n"
    tmp = path.with_suffix(".txt.tmp")
    tmp.write_text(unicodedata.normalize("NFC", body), encoding="utf-8")
    tmp.replace(path)


def _word_anchor_match(anchor_sentence: str, output_text: str) -> bool:
    words = [w.lower() for w in re.findall(r"[A-Za-zÀ-ỹ0-9]{2,}", anchor_sentence)]
    if len(words) < 3:
        return True
    sample = words[-12:] if len(words) > 12 else words
    out_lower = unicodedata.normalize("NFC", output_text).lower()
    return sum(1 for w in sample if w in out_lower) / len(sample) >= 0.65


def _scrub_chapter_edge_with_ai(
    paragraphs: list[str],
    which: str,
    ch_num: int,
    source_author: str,
    work_dir: Path,
    providers: list[str],
    codex_model: str,
    agy_model: str,
    claude_model: str,
    effort: str,
) -> list[str]:
    """Dùng AI rà sạch nốt lời chào/mời kênh nguồn nếu còn sót ở đầu/cuối video mà không làm mất truyện."""
    if not paragraphs:
        return paragraphs
    idx = 0 if which == "start" else len(paragraphs) - 1
    target_para = paragraphs[idx]
    src_hint = f"(hoặc tên kênh nguồn `{source_author}`)" if source_author else ""
    anchor_sents = YC.split_sentences(target_para)
    anchor = anchor_sents[-1] if (which == "start" and anchor_sents) else (anchor_sents[0] if anchor_sents else "")

    prompt = f"""Bạn đang rà soát đoạn {"mở đầu" if which == "start" else "kết thúc"} của Chương {ch_num} để đảm bảo đã xóa sạch lời chào, câu dẫn tập ("chương X tới chương Y", "hết chương X"), quảng cáo hoặc kêu gọi đăng ký kênh nguồn {src_hint}.
Không dùng công cụ hay đọc/ghi file.

QUY TẮC:
- Nếu đoạn chỉ có lời chào/quảng cáo kênh nguồn xen ở đầu hoặc cuối -> chỉ XÓA CÂU ĐÓ, GIỮ NGUYÊN 100% câu chữ nội dung truyện thật.
- KHÔNG chèn lời chào mới, KHÔNG tóm tắt, KHÔNG viết thêm tình tiết.
- Nếu cả đoạn hoàn toàn là nội dung truyện sạch -> giữ nguyên 100%.
- Bọc kết quả giữa `<<<SCRIPT_START>>>` và `<<<SCRIPT_END>>>`.

ĐOẠN CẦN RÀ SOÁT:
{target_para}"""

    def validator(out: str) -> tuple[bool, str]:
        if len(out.strip()) < 20:
            return False, "Đoạn sau rà soát quá ngắn"
        if source_author and len(source_author) >= 3 and source_author.lower() in out.lower():
            return False, f"Còn sót `{source_author}`"
        if anchor and not _word_anchor_match(anchor, out):
            return False, "Làm mất câu truyện gốc"
        return True, ""

    ok, res, _ = _invoke_with_fallback(
        providers, work_dir, f"scrub_c{ch_num:04d}_{which}", prompt,
        codex_model, agy_model, claude_model, effort, validator=validator,
    )
    if not ok:
        return paragraphs
    cleaned = " ".join(ln.strip() for ln in res.splitlines() if ln.strip())
    out = list(paragraphs)
    out[idx] = cleaned
    return out


def _clean_mid_suspects_with_ai(
    paragraphs: list[str],
    ch_num: int,
    source_author: str,
    work_dir: Path,
    providers: list[str],
    codex_model: str,
    agy_model: str,
    claude_model: str,
    effort: str,
    budget_left: int,
) -> tuple[list[str], int]:
    suspects = YC.find_suspicious_paragraphs(paragraphs, source_author=source_author)
    if not suspects or budget_left <= 0:
        return paragraphs, 0
    out = list(paragraphs)
    used = 0
    src_hint = f"(hoặc nhắc kênh `{source_author}`)" if source_author else ""
    for s_idx in suspects[:budget_left]:
        prompt = f"""Kiểm tra đoạn sau xem có câu quảng cáo kênh/nhắc like/subscribe/mô tả video nguồn {src_hint} xen vào mạch truyện hay không.
Không chạy công cụ hay đọc/ghi file.
- Nếu hoàn toàn là nội dung truyện (vd: "vốn đăng ký 30 vạn", "đăng ký biển số xe", "bình luận công phá"), HÃY GIỮ NGUYÊN 100%.
- Nếu có câu quảng cáo kênh nguồn xen vào -> XÓA đúng câu quảng cáo đó, giữ nguyên phần truyện.
- Nếu cả đoạn chỉ toàn quảng cáo kênh nguồn -> trả về `[REMOVE_PARAGRAPH]`.
- Bọc kết quả giữa `<<<SCRIPT_START>>>` và `<<<SCRIPT_END>>>`.

ĐOẠN CẦN KIỂM TRA:
{out[s_idx]}"""
        ok, res, _ = _invoke_with_fallback(
            providers, work_dir, f"mid_c{ch_num:04d}_{s_idx}", prompt,
            codex_model, agy_model, claude_model, effort,
        )
        used += 1
        if ok:
            if "[REMOVE_PARAGRAPH]" in res:
                out[s_idx] = ""
            else:
                out[s_idx] = " ".join(ln.strip() for ln in res.splitlines() if ln.strip())
    return [p for p in out if p], used


def _generate_unique_ai_greeting(
    ch_num: int,
    paragraphs: list[str],
    slot: str,
    tone: str,
    window_range: str,
    series_title: str,
    channel_name: str,
    source_author: str,
    previous_greetings: list[str],
    work_dir: Path,
    providers: list[str],
    codex_model: str,
    agy_model: str,
    claude_model: str,
    effort: str,
    fallback_index: int,
) -> tuple[str, str]:
    """Sinh 1 đoạn lời chào + kêu gọi đăng ký mới hoàn toàn, tự nhiên và không trùng lặp."""
    if slot == "start":
        ctx = paragraphs[0][:350] if paragraphs else ""
        slot_desc = "Đầu chương (mở lời tự nhiên rồi dẫn vào đoạn truyện)"
    elif slot == "end":
        ctx = paragraphs[-1][-350:] if paragraphs else ""
        slot_desc = "Cuối chương (tạm khép nhẹ nhàng sau diễn biến vừa rồi, mời đón nghe tiếp)"
    else:
        mid = len(paragraphs) // 2
        ctx = (paragraphs[mid][:300] if paragraphs else "")
        slot_desc = "Giữa chương (lời nhắc êm ái ngắn gọn khi chuyển cảnh/nghỉ nhịp)"

    prev_note = ""
    if previous_greetings:
        prev_samples = "\n".join(f"- {g}" for g in previous_greetings[-5:])
        prev_note = f"\nTRÁNH lặp lại câu chữ hoặc cấu trúc giống các câu đã dùng trước đó:\n{prev_samples}\n"

    prompt = f"""Bạn là MC đọc truyện audio của kênh `{channel_name}`.
Không chạy công cụ hay đọc/ghi file.
Hãy viết ĐÚNG 1 ĐOẠN VĂN NGẮN (1 đến 2 câu, khoảng 100 đến 260 ký tự) để chèn vào **{slot_desc}** tại Chương {ch_num} (cụm chương {window_range}) của bộ "{series_title}".

YÊU CẦU:
- Bắt buộc nhắc đúng tên kênh `{channel_name}`.
- Kêu gọi thính giả thích/đăng ký kênh/bật chuông hoặc bình luận một cách tự nhiên, duyên dáng (KHÔNG sáo rỗng, KHÔNG nhắc tên kênh cũ `{source_author or 'kênh nguồn'}`).
- Phong cách câu này: {tone}.{prev_note}
- Ngữ cảnh đoạn truyện lân cận (chỉ để khớp mạch cảm xúc, không tóm tắt truyện): "{ctx}"
- Bọc kết quả giữa `<<<SCRIPT_START>>>` và `<<<SCRIPT_END>>>`.

<<<SCRIPT_START>>>
(viết 1 đoạn 1-2 câu ở đây)
<<<SCRIPT_END>>>"""

    def validator(out: str) -> tuple[bool, str]:
        g = " ".join(ln.strip() for ln in out.splitlines() if ln.strip())
        if len(g) < 60 or len(g) > 420:
            return False, f"Độ dài lời chào ({len(g)}) không nằm trong 60..420 ký tự"
        if channel_name.lower() not in g.lower():
            return False, f"Thiếu tên kênh `{channel_name}`"
        if source_author and len(source_author) >= 3 and source_author.lower() in g.lower():
            return False, f"Nhắc nhầm tên kênh nguồn `{source_author}`"
        if g in previous_greetings:
            return False, "Bị trùng hoàn toàn với lời chào trước"
        return True, ""

    ok, res, prov = _invoke_with_fallback(
        providers, work_dir, f"greet_c{ch_num:04d}", prompt,
        codex_model, agy_model, claude_model, effort, validator=validator,
    )
    if ok:
        return " ".join(ln.strip() for ln in res.splitlines() if ln.strip()), prov
    return YC.pick_brand_for_slot(channel_name, f"{series_title} - Chương {ch_num}", slot, index=fallback_index), "template_fallback"


def _polish_full_chapter_asr(
    ch_num: int,
    header: str,
    paragraphs: list[str],
    source_author: str,
    work_dir: Path,
    providers: list[str],
    codex_model: str,
    agy_model: str,
    claude_model: str,
    effort: str,
) -> tuple[bool, list[str], str]:
    """Hiệu đính nhẹ chính tả/dấu câu ASR cho 1 chương trong chế độ `full`."""
    chunks: list[list[str]] = []
    cur: list[str] = []
    cur_len = 0
    for p in paragraphs:
        if cur and cur_len + len(p) > 11000:
            chunks.append(cur)
            cur = [p]
            cur_len = len(p)
        else:
            cur.append(p)
            cur_len += len(p)
    if cur:
        chunks.append(cur)

    out_paras: list[str] = []
    used_provs: list[str] = []
    src_hint = f"(hoặc `{source_author}`)" if source_author else ""
    for idx, ch in enumerate(chunks):
        chunk_txt = "\n\n".join(ch)
        orig_len = max(1, len(chunk_txt))
        orig_paras = max(1, len(ch))
        prompt = f"""Bạn là biên tập viên hiệu đính chính tả script truyện audio ({header}).
Không dùng công cụ, không chạy lệnh hay đọc/ghi file.
Nhiệm vụ:
1. Sửa các lỗi chính tả nghe nhầm của phụ đề tự động ASR (vd: "nệnh thình thịt" -> "nện thình thịch", "dữ tận" -> "dữ tợn", "c nát" -> "cũ nát", "trước mặt" bị tách sai, từ đồng âm sai chính tả) và chuẩn hóa dấu câu tiếng Việt tự nhiên.
2. Nếu có câu quảng cáo kênh nguồn/kêu gọi đăng ký/mô tả video {src_hint} xen vào -> XÓA câu quảng cáo đó.
3. TUYỆT ĐỐI giữ nguyên 100% nội dung, cốt truyện, thứ tự sự kiện, lời thoại, số liệu, và tên nhân vật/địa danh (giữ nguyên các câu truyện như "vốn đăng ký", "đăng ký xe", "bình luận"). Cấm tóm tắt hoặc cắt bỏ đoạn.
4. Giữ các đoạn phân tách bằng dòng trống (không gộp nát đoạn) và bọc kết quả giữa `<<<SCRIPT_START>>>` và `<<<SCRIPT_END>>>`.

VĂN BẢN:
{chunk_txt}"""

        def _validate_asr(out: str, o_len=orig_len, o_p=orig_paras) -> tuple[bool, str]:
            stripped = out.strip()
            ratio = len(stripped) / o_len
            if ratio < 0.72 or ratio > 1.32:
                return False, f"Tỷ lệ độ dài {ratio:.2f} nằm ngoài [0.72, 1.32]"
            if CJK_RE.search(stripped):
                return False, "Còn sót ký tự CJK chưa dịch"
            new_p = len([ln for ln in stripped.splitlines() if ln.strip()])
            min_p = 1 if o_p <= 1 else max(2, int(o_p * 0.60))
            if new_p < min_p:
                return False, f"Số đoạn bị giảm quá nhiều ({new_p} < {min_p} của {o_p})"
            return True, ""

        ok, res, prov = _invoke_with_fallback(
            providers, work_dir, f"full_c{ch_num:04d}_{idx:02d}", prompt,
            codex_model, agy_model, claude_model, effort,
            validator=_validate_asr,
        )
        if not ok:
            return False, paragraphs, res
        out_paras.extend(p.strip() for p in res.splitlines() if p.strip())
        used_provs.append(prov)
    return True, out_paras, (used_provs[0] if used_provs else "unknown")


def main(argv: list[str] | None = None) -> int:
    configure_utf8_streams()
    parser = argparse.ArgumentParser(
        description="Lọc watermark kênh nguồn và chèn lời chào AI đa dạng ngẫu nhiên 1-2 lần / 20 chương cho Chuong_XXXX.txt."
    )
    parser.add_argument("target", help="Thư mục chứa Chuong_XXXX.txt hoặc 1 file .txt")
    parser.add_argument("--channel-name", default=YC.DEFAULT_CHANNEL_NAME, help="Tên kênh thay thế (mặc định: Tiệm Truyện Đô Thị)")
    parser.add_argument("--no-brand", action="store_true", help="Chỉ lọc bỏ kênh nguồn, không chèn lời chào kênh mới")
    parser.add_argument("--brand-window", type=int, default=20, help="Số chương mỗi cụm chèn lời chào (mặc định: 20)")
    parser.add_argument("--brand-min", type=int, default=1, help="Số lần chèn tối thiểu mỗi cụm (mặc định: 1)")
    parser.add_argument("--brand-max", type=int, default=2, help="Số lần chèn tối đa mỗi cụm (mặc định: 2)")
    parser.add_argument("--brand-seed", default=None, help="Seed cố định vị trí ngẫu nhiên nếu muốn lặp lại")
    parser.add_argument("--ai-mode", choices=["edges", "full"], default="edges", help="edges = lọc rìa/nghi vấn + lời chào thưa (nhanh); full = hiệu đính cả chính tả toàn bộ chương")
    parser.add_argument("--providers", default="codex,agy,claude", help="Thứ tự CLI ưu tiên (mặc định: codex,agy,claude)")
    parser.add_argument("--codex-model", default="gpt-6-luna", help="Model Codex CLI (mặc định: gpt-6-luna)")
    parser.add_argument("--agy-model", default="Gemini 4 Carbon (Medium)", help="Model agy CLI")
    parser.add_argument("--claude-model", default="sonnet", help="Model Claude CLI")
    parser.add_argument("--effort", default="low", help="Mức effort tiết kiệm token (mặc định: low)")
    parser.add_argument("--workers", type=int, default=2, help="Số luồng khi dùng --ai-mode full")
    parser.add_argument("--limit", type=int, default=0, help="Giới hạn số chương xử lý (0 = tất cả)")
    parser.add_argument("--force", action="store_true", help="Chạy lại toàn bộ kể cả khi đã có _yt_edit_state.json / _asr_polish_state.json")
    parser.add_argument("--preserve-schedule", action="store_true", help="Giữ nguyên _brand_schedule.json hiện có và bật resume từng chương qua _asr_polish_state.json")
    parser.add_argument("--rebuild-full", action="store_true", help="Gộp lại *_FULL.txt sau khi xong")
    args = parser.parse_args(argv)

    target = Path(args.target).resolve()
    if not target.exists():
        print(f"Không tìm thấy đường dẫn: {target}", file=sys.stderr)
        return 1

    providers = [p.strip().lower() for p in args.providers.split(",") if p.strip()]
    add_brand = not args.no_brand

    if target.is_file():
        hdr, paras = _read_chapter(target)
        clean_p, _ = YC.clean_youtube_transcript(paras)
        if args.ai_mode == "full":
            ok_p, polished_p, _ = _polish_full_chapter_asr(
                1, hdr or target.stem, clean_p, "", target.parent, providers,
                args.codex_model, args.agy_model, args.claude_model, args.effort,
            )
            if ok_p:
                clean_p = polished_p
        if add_brand and args.channel_name:
            g, _ = _generate_unique_ai_greeting(
                1, clean_p, "start", YC.STYLE_TONES[0], "1-20", hdr or target.stem,
                args.channel_name, "", [], target.parent, providers,
                args.codex_model, args.agy_model, args.claude_model, args.effort, 0,
            )
            clean_p = YC.insert_greeting_into_paragraphs(clean_p, g, "start")
        out_path = target.with_name(f"{target.stem}_TIEM_TRUYEN{target.suffix}")
        _write_chapter(out_path, hdr or "Chương 1", clean_p)
        print(f"Đã biên tập: {out_path}")
        return 0

    files = sorted(
        (p for p in target.iterdir() if p.is_file() and CHUONG_RE.match(p.name)),
        key=lambda p: int(CHUONG_RE.match(p.name).group(1)),
    )
    if not files:
        print(f"Không thấy file Chuong_XXXX.txt trong {target}", file=sys.stderr)
        return 1
    if args.limit > 0:
        files = files[: args.limit]

    meta_path = target / "_nguon_youtube.json"
    yt_meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    series_title = yt_meta.get("series_title") or target.name.removesuffix("_YT")
    videos_meta = yt_meta.get("videos", {})

    raw_ch_dir = target / "_raw_youtube" / "chapters"
    raw_ch_dir.mkdir(parents=True, exist_ok=True)

    # Bảo đảm mọi chương đều có bản nền chưa gắn lời chào trong _raw_youtube/chapters/
    base_data: dict[int, tuple[str, list[str]]] = {}
    for fp in files:
        num = int(CHUONG_RE.match(fp.name).group(1))
        raw_fp = raw_ch_dir / fp.name
        if not raw_fp.exists():
            hdr0, p0 = _read_chapter(fp)
            p0_clean, _ = YC.clean_youtube_transcript(p0)
            _write_chapter(raw_fp, hdr0 or f"Chương {num}", p0_clean)
            base_data[num] = (hdr0 or f"Chương {num}", p0_clean)
        else:
            hdr0, p0 = _read_chapter(raw_fp)
            base_data[num] = (hdr0 or f"Chương {num}", p0)

    # Xác định ranh giới đầu/cuối của từng video nguồn (nếu có)
    edge_authors: dict[int, str] = {}
    boundary_starts: dict[int, str] = {}
    boundary_ends: dict[int, str] = {}
    for v in videos_meta.values():
        auth = v.get("source_channel", "")
        s_ch, e_ch = v.get("start_chapter"), v.get("end_chapter")
        if s_ch and s_ch in base_data:
            boundary_starts[s_ch] = auth
        if e_ch and e_ch in base_data:
            boundary_ends[e_ch] = auth
        if s_ch and e_ch:
            for c in range(s_ch, e_ch + 1):
                edge_authors[c] = auth

    print(
        f"Biên tập AI Script: {target.name} | Số chương={len(base_data)} | "
        f"Kênh={args.channel_name if add_brand else 'NO-BRAND'} "
        f"({args.brand_min}-{args.brand_max} lần / {args.brand_window} chương) | Mode={args.ai_mode}"
        f"{' | PreserveSchedule' if args.preserve_schedule else ''}",
        flush=True,
    )

    yt_state_path = target / "_yt_edit_state.json"
    existing_yt_state = json.loads(yt_state_path.read_text(encoding="utf-8")) if yt_state_path.exists() else {}
    sched_path = target / "_brand_schedule.json"
    existing_sched = json.loads(sched_path.read_text(encoding="utf-8")) if sched_path.exists() else {}

    # Pha A: Lọc rìa video & rà soát đoạn nghi vấn bằng AI (bỏ qua nếu --preserve-schedule và edges đã sạch từ trước)
    skip_phase_a = args.preserve_schedule and existing_yt_state.get("mode") in {"edges", "full"} and not args.force
    if not skip_phase_a:
        mid_budget = 8
        for ch_num in sorted(base_data):
            hdr, paras = base_data[ch_num]
            auth = edge_authors.get(ch_num, "")
            paras, _ = YC.clean_youtube_transcript(paras, source_author=auth)
            if ch_num in boundary_starts:
                paras = _scrub_chapter_edge_with_ai(
                    paras, "start", ch_num, boundary_starts[ch_num], target, providers,
                    args.codex_model, args.agy_model, args.claude_model, args.effort,
                )
            if ch_num in boundary_ends:
                paras = _scrub_chapter_edge_with_ai(
                    paras, "end", ch_num, boundary_ends[ch_num], target, providers,
                    args.codex_model, args.agy_model, args.claude_model, args.effort,
                )
            if mid_budget > 0:
                paras, used = _clean_mid_suspects_with_ai(
                    paras, ch_num, auth, target, providers,
                    args.codex_model, args.agy_model, args.claude_model, args.effort,
                    budget_left=mid_budget,
                )
                mid_budget -= used
            base_data[ch_num] = (hdr, paras)
            _write_chapter(raw_ch_dir / f"Chuong_{ch_num:04d}.txt", hdr, paras)

    schedule_report: dict[str, dict] = {}
    if args.preserve_schedule and existing_sched:
        schedule_report = existing_sched
        print(f"Giữ nguyên {len(schedule_report)} lời chào trong _brand_schedule.json.", flush=True)
    elif add_brand and args.channel_name:
        schedule = YC.plan_brand_insertions(
            sorted(base_data),
            window=args.brand_window,
            min_per_window=args.brand_min,
            max_per_window=args.brand_max,
            seed=args.brand_seed,
        )
        generated_greetings: list[str] = []
        for ch_num in sorted(schedule):
            info = schedule[ch_num]
            _, paras = base_data[ch_num]
            auth = edge_authors.get(ch_num, "")
            greeting, prov = _generate_unique_ai_greeting(
                ch_num, paras, info["slot"], info["tone"], info["window_range"],
                series_title, args.channel_name, auth, generated_greetings,
                target, providers, args.codex_model, args.agy_model, args.claude_model, args.effort,
                fallback_index=info["template_index"],
            )
            generated_greetings.append(greeting)
            schedule_report[f"Chuong_{ch_num:04d}"] = {
                **info,
                "provider": prov,
                "greeting": greeting,
            }
            print(f"[BRAND] Chuong_{ch_num:04d} ({info['window_range']}, {info['slot']}, {prov}): {greeting}", flush=True)

    if args.ai_mode == "full":
        asr_state_path = target / "_asr_polish_state.json"
        asr_state = json.loads(asr_state_path.read_text(encoding="utf-8")) if (asr_state_path.exists() and not args.force) else {}
        todo_chs = [c for c in sorted(base_data) if asr_state.get(f"Chuong_{c:04d}", {}).get("status") != "done"]
        total_todo = len(todo_chs)
        print(f"[ASR-POLISH] Cần biên tập: {total_todo}/{len(base_data)} chương | Đã xong trước đó: {len(base_data) - total_todo}", flush=True)
        done_cnt = 0
        ok_cnt = 0
        fail_cnt = 0

        def polish_worker(ch_num: int):
            try:
                hdr, paras = base_data[ch_num]
                auth = edge_authors.get(ch_num, "")
                ok_p, polished, prov_or_err = _polish_full_chapter_asr(
                    ch_num, hdr, paras, auth, target, providers,
                    args.codex_model, args.agy_model, args.claude_model, args.effort,
                )
                return ch_num, ok_p, polished, prov_or_err
            except Exception as exc:
                return ch_num, False, [], f"Exception: {exc}"

        if todo_chs:
            with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
                futs = [ex.submit(polish_worker, c) for c in todo_chs]
                for f in as_completed(futs):
                    ch_num, ok_p, polished, prov_or_err = f.result()
                    key = f"Chuong_{ch_num:04d}"
                    with LOCK:
                        done_cnt += 1
                        if ok_p:
                            ok_cnt += 1
                            hdr, _ = base_data[ch_num]
                            base_data[ch_num] = (hdr, polished)
                            _write_chapter(raw_ch_dir / f"{key}.txt", hdr, polished)
                            out_paras = (
                                YC.insert_greeting_into_paragraphs(polished, schedule_report[key]["greeting"], schedule_report[key]["slot"])
                                if (add_brand and key in schedule_report)
                                else list(polished)
                            )
                            _write_chapter(target / f"{key}.txt", hdr, out_paras)
                            asr_state[key] = {"status": "done", "provider": prov_or_err}
                            if done_cnt % 10 == 0 or done_cnt == total_todo or ok_cnt <= 3:
                                print(f"[ASR-POLISH] {key} ({done_cnt}/{total_todo}, ok={ok_cnt}, fail={fail_cnt}) via {prov_or_err}", flush=True)
                        else:
                            fail_cnt += 1
                            asr_state[key] = {"status": "failed", "error": str(prov_or_err)[:200]}
                            print(f"[ASR-FAIL] {key} ({done_cnt}/{total_todo}): {str(prov_or_err)[:160]}", flush=True)
                        tmp_s = asr_state_path.with_suffix(".json.tmp")
                        tmp_s.write_text(json.dumps(asr_state, ensure_ascii=False, indent=2), encoding="utf-8")
                        tmp_s.replace(asr_state_path)
        print(f"[ASR-POLISH] Hoàn tất đợt chạy: ok={ok_cnt}, fail={fail_cnt}, total_done={sum(1 for v in asr_state.values() if v.get('status') == 'done')}/{len(base_data)}", flush=True)
    else:
        for ch_num in sorted(base_data):
            hdr, paras = base_data[ch_num]
            key = f"Chuong_{ch_num:04d}"
            out_paras = (
                YC.insert_greeting_into_paragraphs(paras, schedule_report[key]["greeting"], schedule_report[key]["slot"])
                if (add_brand and key in schedule_report)
                else list(paras)
            )
            _write_chapter(target / f"{key}.txt", hdr, out_paras)

    if schedule_report:
        sched_path.write_text(json.dumps(schedule_report, ensure_ascii=False, indent=2), encoding="utf-8")
    yt_state_path.write_text(
        json.dumps(
            {
                "mode": args.ai_mode,
                "channel_name": args.channel_name if add_brand else "",
                "total_chapters": len(base_data),
                "branded_chapters": sorted(schedule_report),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    if args.rebuild_full:
        nums = sorted(base_data)
        full_p, cnt = merge_youtube_files(str(target), series_title, nums[0], nums[-1])
        print(f"Đã gộp lại {cnt} chương vào: {full_p}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
