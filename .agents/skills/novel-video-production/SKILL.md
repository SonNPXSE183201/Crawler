---
name: novel-video-production
description: >-
  Quy trình tự động trọn gói biến một bộ truyện đã cào trong `output/<Tên Truyện>` thành
  văn bản sạch (lọc watermark, lọc lặp tiêu đề `Chương xxxx:`/đoạn, biên tập mượt chương
  bản convert qua CLI giữ nguyên tên nhân vật & sự kiện), kịch bản phân cảnh, bộ ảnh
  scene sạch không chữ (ưu tiên Antigravity CLI `agy`, hết quota tự fallback sang Codex CLI
  / Claude CLI với model và effort tiết kiệm token), bộ thumbnail tiếng Việt chuẩn style
  `thumbnails_v3`, và video `.mp4` 1080p 30fps không âm thanh có nhãn tên truyện ở góc trên
  bên phải. Kích hoạt khi người dùng yêu cầu biên tập/tạo thumbnail, kịch bản scene và video
  cho một bộ truyện bất kỳ trong thư mục `output/`.
---

# Quy trình sản xuất trọn gói: Biên tập sạch truyện, Kịch bản, Thumbnails & Video Scene

Quy trình này chuyển bất kỳ bộ truyện nào nằm trong `output/<Tên Truyện>` thành:
1. Văn bản chương sạch hoàn chỉnh (`0` watermark/spam, `0` lặp tiêu đề `Chương xxxx:` hay lặp nửa chương, `0` chương bản convert thô — tự khóa tên riêng qua `_glossary.json`, backup gốc vào `_raw_backup/`, qua cổng QA và gộp lại `*_FULL.txt`).
2. Kịch bản phân cảnh chi tiết (`production/kich_ban_scenes.md`, `parts_manifest.json`, `thumbnails.json`).
3. Bộ ảnh minh họa 16:9 sạch, **tuyệt đối không chữ** (`art/p01.png`..`pNN.png`).
4. Bộ thumbnail YouTube 1920x1080 có chữ hook tiếng Việt + badge `PHẦN XX` đặt tên theo chuẩn `thumbnails/Chuong_<start:04d>-<end:04d>_Tap<tap:03d>.png` (ví dụ `Chuong_0001-0040_Tap001.png`, `Chuong_0941-0956_Tap048.png`).
5. Video `.mp4` 1920x1080 30fps không âm thanh (Ken Burns + crossfade `0.5s`) kèm nhãn tên truyện ở góc trên bên phải.

---

## Chính sách tiết kiệm token & thứ tự CLI

Tự động ưu tiên model/effort tiết kiệm nhất cho từng công đoạn và tự fallback khi chạm giới hạn quota (`429` / `RESOURCE_EXHAUSTED` / `usage limit`):

| Công đoạn | CLI ưu tiên (Primary) | Model & Effort tiết kiệm | CLI dự phòng (Fallback khi hết quota) |
| :--- | :--- | :--- | :--- |
| **Biên tập mượt chương convert (Bước 1B)** | `codex` | `gpt-6-luna` (`model_reasoning_effort="low"`) | `agy` (`Gemini 4 Carbon (Medium)`) → `claude` (`sonnet`, `--effort low`) |
| **Viết kịch bản / tóm tắt JSON (Bước 2)** | `agy` *(hoặc `codex`)* | `Gemini 4 Carbon (Medium)` / `codex` (`--effort low`) | `claude` (`--model sonnet --effort low`) |
| **Sinh ảnh scene sạch không chữ (Bước 3)** | `agy` (`image-generator`) | `Gemini 4 Carbon (Low)` | `codex exec` (`-s read-only`, `image_gen__imagegen`, `model_reasoning_effort="low"`) |

*(Lưu ý: `claude` CLI hiện không có công cụ sinh ảnh tích hợp nên Bước 3 fallback sang `codex exec`.)*

---

## Prompt `/goal` trọn gói (chỉ cần 1 prompt duy nhất)

Người dùng chỉ cần copy đúng 1 prompt sau để agent tự làm từ khâu lọc rác + biên tập nội dung đến kịch bản, thumbnails và video hoàn chỉnh:

```text
/goal Dùng skill novel-video-production làm trọn gói (biên tập làm sạch nội dung + kịch bản + thumbnails + video) cho bộ @output/<Tên Truyện>, chia 20 chương/phần. Chỉ kết thúc khi đã: (1) lọc sạch 0 watermark, 0 lặp tiêu đề/đoạn và biên tập mượt toàn bộ chương bản convert bằng Codex CLI (gpt-6-luna, effort low; giữ nguyên 100% nội dung, tên nhân vật, sự kiện) + gộp lại _FULL.txt, (2) sinh xong kịch bản JSON (ưu tiên agy, hết quota sang codex/claude), (3) sinh và kiểm tra QA đủ toàn bộ ảnh scene sạch không chữ (ưu tiên agy, hết quota sang codex), (4) render đủ bộ thumbnails chuẩn Chuong_XXXX-YYYY_TapZZZ.png, và (5) xuất xong video .mp4 1080p 30fps không âm thanh có nhãn tên truyện góc trên bên phải đã kiểm tra bằng ffprobe và ảnh khung hình.
```

---

## Bước 0 — Xác định thông số đầu vào

Trước khi chạy, xác định rõ các thông số sau:
- **Thư mục truyện nguồn:** `output/<Tên Truyện>` (chứa `Chuong_*.txt`).
- **Tên hiển thị trên video:** chữ in hoa có dấu tiếng Việt (ví dụ `"BÍ THƯ TRÙNG SINH"`).
- **Thư mục đầu ra dự án:** `video_<slug_ten_truyen>/` ở gốc workspace.
- **Số chương mỗi phần (`--chapters-per-part`):** **không cố định** — lấy đúng số chương/phần mà người dùng chỉ định trong prompt (ví dụ 20, 30, 40, 50 chương/phần). Nếu người dùng chưa nói rõ một phần bao nhiêu chương, **phải hỏi người dùng trước khi chạy Bước 2**.

---

## Bước 1 — Làm sạch lặp, watermark & biên tập mượt bản convert (giữ nguyên cốt truyện)

### Bước 1A — Lọc watermark, tiêu đề `Chương xxxx:` lặp và đoạn lặp nửa chương

```powershell
python scripts/clean_chapters.py "output/<Tên Truyện>" --rebuild-full
```

Kiểm tra nhanh còn sót watermark (`truyenfull`, `tangthuvien`, `nhắc nhở nghỉ ngơi`), lặp tiêu đề ở dòng `>= 2` hay lặp nửa chương hay không (phải ra `0` kết quả). *(Có thể chạy bổ sung `python clean_watermark.py --path "output/<Tên Truyện>" --dry-run` nếu muốn.)*

### Bước 1B — Phát hiện & biên tập mượt các chương bản convert thô (QT)

1. Quét phát hiện các chương đang ở bản convert (thiếu dấu câu cuối dòng, cụm QT hoặc chữ Hán sót):

```powershell
python scripts/detect_convert.py "output/<Tên Truyện>" --save-report
```

2. Nếu `convert_count > 0` (hoặc người dùng yêu cầu biên tập nội dung), chạy biên tập mượt tự động qua CLI (tự tạo `_glossary.json` khóa tên riêng, sao lưu bản gốc vào `_raw_backup/`, kiểm duyệt QA độ dài/số đoạn/tên nhân vật/`0` chữ Hán, hỗ trợ resume qua `_polish_state.json`, và gộp lại `*_FULL.txt`):

```powershell
python -u scripts/polish_convert.py "output/<Tên Truyện>" `
  --providers "codex,agy,claude" `
  --codex-model "gpt-6-luna" `
  --agy-model "Gemini 4 Carbon (Medium)" `
  --claude-model "sonnet" `
  --effort "low" `
  --workers 4 `
  --rebuild-full
```

3. Chạy lại `python scripts/detect_convert.py "output/<Tên Truyện>" --save-report` để xác nhận toàn bộ các chương đã chuyển sang sạch (`0` chương convert còn sót, `0` chữ Hán sót) trước khi chuyển sang Bước 2.

---

## Bước 2 — Tạo digest nguồn & biên soạn kịch bản từng phần

1. Tách digest bằng [build_digests.py](./scripts/build_digests.py):

```powershell
python ".agents/skills/novel-video-production/scripts/build_digests.py" `
  --novel-dir "output/<Tên Truyện>" `
  --work-dir "video_<slug>" `
  --chapters-per-part <SO_CHUONG_MOI_PHAN>
```

2. Sinh `production/summaries/p01.json..pNN.json` bằng [generate_summaries_cli.py](./scripts/generate_summaries_cli.py) (mặc định ưu tiên `agy` model `Gemini 4 Carbon (Medium)`, hoặc truyền `--providers "codex,agy,claude"` / `--providers "agy,codex,claude"`):

```powershell
python -u ".agents/skills/novel-video-production/scripts/generate_summaries_cli.py" `
  --work-dir "video_<slug>" `
  --novel-title "<Tên Truyện>" `
  --source-chapters <TONG_CHUONG> `
  --chapters-per-part <SO_CHUONG_MOI_PHAN> `
  --protagonist-brief "<Mô tả ngoại hình, tuổi tác, trang phục nhân vật chính theo từng giai đoạn>" `
  --providers "agy,codex,claude" `
  --agy-model "Gemini 4 Carbon (Medium)" `
  --claude-model "sonnet" `
  --effort "low"
```

3. Kiểm tra & xuất bộ tài liệu kịch bản bằng [validate_and_export_script.py](./scripts/validate_and_export_script.py):

```powershell
python ".agents/skills/novel-video-production/scripts/validate_and_export_script.py" `
  --work-dir "video_<slug>" `
  --novel-title "<Tên Truyện>" `
  --source-chapters <TONG_CHUONG> `
  --chapters-per-part <SO_CHUONG_MOI_PHAN> `
  --forbidden-names "<Tên nhân vật chính>,<Tên phụ>"
```

---

## Bước 3 — Sinh ảnh scene sạch (không chữ) qua `agy` → fallback `codex`

1. **Sinh ảnh chuẩn `p01.png` trước** bằng [generate_art.py](./scripts/generate_art.py):

```powershell
python -u ".agents/skills/novel-video-production/scripts/generate_art.py" `
  --work-dir "video_<slug>" `
  --parts 1 `
  --ref ".agents/skills/novel-video-production/resources/style_ref.png" `
  --style-only `
  --providers "agy,codex" `
  --agy-model "Gemini 4 Carbon (Low)" `
  --effort "low"
```

   Mở `video_<slug>/art/p01.png` bằng `read_file` để kiểm tra: đúng 16:9, tạo hình nhân vật chính sắc nét ở bên phải, bên trái tối thoáng, **0 chữ**.

2. **Sinh toàn bộ các phần còn lại (`p02..pNN`)** dùng chính `art/p01.png` làm chuẩn khuôn mặt & phong cách (ưu tiên `agy`, tự chuyển `codex` ngay khi `agy` chạm quota):

```powershell
python -u ".agents/skills/novel-video-production/scripts/generate_art.py" `
  --work-dir "video_<slug>" `
  --workers 4 `
  --providers "agy,codex" `
  --agy-model "Gemini 4 Carbon (Low)" `
  --effort "low"
```

3. **Kiểm tra QA ảnh scene:** script tự tạo các bảng `production/qa_art_01.jpg..`. Bắt buộc dùng `read_file` xem toàn bộ các bảng QA; nếu cảnh nào dính chữ, lỗi giải phẫu hoặc nhân vật dạt sang trái quá nhiều, chạy lại bằng `--parts <số> --force`.

---

## Bước 4 — Render bộ Thumbnails (`thumbnails/Chuong_XXXX-YYYY_TapZZZ.png`)

Chạy [render_thumbnails.py](./scripts/render_thumbnails.py) (tự dùng font [Anton-Regular.ttf](./resources/Anton-Regular.ttf) đã đóng gói sẵn, căn chữ không rớt chữ lẻ, xuất tên file theo chuẩn `Chuong_<start:04d>-<end:04d>_Tap<tap:03d>.png`):

```powershell
python ".agents/skills/novel-video-production/scripts/render_thumbnails.py" `
  --work-dir "video_<slug>"
```

Mở thumbnail đầu tiên (`Chuong_0001-..._Tap001.png`), thumbnail thứ hai và các bảng `production/qa_thumbnails_*.jpg` bằng `read_file` để kiểm tra chuẩn dấu tiếng Việt, không cắt dấu, không che mặt nhân vật, badge đỏ `PHẦN XX` rõ nét.

---

## Bước 5 — Ghép video MP4 không âm thanh + nhãn tên truyện góc trên bên phải

Chạy [build_video.py](./scripts/build_video.py) (chỉ ghép từ `art/p01.png..pNN.png`, tuyệt đối không lấy thumbnail, tự tạo overlay `production/title_badge.png` ở góc trên bên phải rồi ghép bằng `ffmpeg` + `ffprobe` + trích xuất khung hình QA):

```powershell
python ".agents/skills/novel-video-production/scripts/build_video.py" `
  --work-dir "video_<slug>" `
  --title "<TÊN TRUYỆN IN HOA>"
```

*(Nếu đã có file `.mp4` và chỉ cần đóng dấu hoặc đổi nhãn tên truyện góc trên bên phải mà không muốn render lại từng clip, dùng thêm cờ `--overlay-only "<đường_dẫn_mp4>"`.)*

**Kiểm tra hoàn tất:**
- Xác nhận đầu ra `ffprobe`: `codec_name=h264`, `width=1920`, `height=1080`, `avg_frame_rate=30/1`, `pix_fmt=yuv420p`, `nb_streams=1` (không có audio).
- Dùng `read_file` mở `production/qa_badge_crop.png` và `production/qa_video_frames.jpg` để xác nhận nhãn tên truyện ở góc trên bên phải sắc nét, cân đối, còn phần thân video sạch hoàn toàn không chữ.
