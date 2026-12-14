# 📚 Crawler – Tool cào truyện chữ đa nguồn

Dán link truyện → tool tự nhận diện trang web, lấy **danh sách chương đúng thứ tự**, tải toàn bộ nội dung và lưu thành các file `Chuong_0001.txt`, `Chuong_0002.txt`… sẵn sàng để biên tập, chuyển giọng đọc AI hoặc dựng video. Không cần mở web copy/paste tay.

> 👉 Hướng dẫn từng bước cho người mới: xem **[HUONG_DAN.md](HUONG_DAN.md)**

---

## ✨ Tính năng

| | |
|---|---|
| 🌐 **Đa nguồn** | Có sẵn cấu hình cho TruyenFull, Tàng Thư Viện (`.vn` / `.org`), SSTruyen, WikiDịch, 69shu… và **YouTube** (lấy phụ đề/script video lẻ hoặc cả playlist); web khác tự nhận diện vùng nội dung và nút "Chương sau". |
| 🎙️ **Script YouTube sạch** | Tự tách thành từng file **`Chuong_0001.txt`, `Chuong_0002.txt`…** để tiện ghép 20/40 chương/phần; lọc bỏ lời chào, mô tả video, kêu gọi đăng ký/like của kênh nguồn, và dùng AI CLI chèn lời chào đa dạng cho **`Tiệm Truyện Đô Thị`** ngẫu nhiên **1–2 lần mỗi 20 chương**. |
| 🔢 **Đúng thứ tự chương** | Tự bỏ ô "chương mới nhất" mà nhiều web chèn trên danh sách, sắp theo số chương; web đánh số lại theo từng quyển vẫn giữ đúng thứ tự. |
| 🛡️ **Vượt chặn bot** | HTTP giả lập trình duyệt Chrome (`curl_cffi`) qua được phần lớn Cloudflare; gặp tường chống bot hoặc trang dựng bằng JavaScript thì **tự mở Chrome thật** (Playwright). |
| ⚡ **Nhanh & an toàn** | Tải đa luồng, giới hạn tốc độ theo từng web, tự nghỉ khi bị 403/429, tự thử lại. |
| ♻️ **Chạy tiếp (resume)** | Chạy lại lệnh cũ chỉ tải chương còn thiếu; chương nào đổi link nguồn sẽ tự tải lại; chương lỗi ghi vào `_loi.txt`. |
| 🧹 **Nội dung sạch** | Tự động lọc quảng cáo, nút điều hướng, watermark (`Truyện FULL`, `tunghoanh`...), **lọc lặp tiêu đề `Chương xxxx:` / lặp nửa chương**, spam nhắc nghỉ ngơi; tự khôi phục từ che dấu `*`. |
| ✍️ **Biên tập bản convert** | Phát hiện chương bản convert thô (`detect_convert.py`) & tự động dịch mượt qua CLI (`agy` / `codex` / `claude`), tự khóa tên riêng (`_glossary.json`), backup bản gốc (`_raw_backup/`) và kiểm duyệt QA tự động. |
| 🇨🇳 **Dịch raw Trung → Việt** | Chế độ `--translate-zh` / `scripts/translate_raw_zh.py` dùng **duy nhất Codex CLI (`gpt-6-luna`, `effort low`, không fallback `agy`/`claude`)** dịch truyện raw tiếng Trung (`69shu`, `uukanshu`, `piaotia`…), khóa từ điển tăng dần `_zh_glossary.json` giữ chuẩn tên nhân vật, địa danh, chức vụ, sự kiện và backup `_raw_zh/`. |
| 📄 **Gộp file & Thống kê** | Tuỳ chọn `--merge` gộp các chương thành 1 file FULL; bộ script `scripts/count_*_chars.py` đếm ký tự, từ, đoạn văn cho 1 chương hoặc toàn bộ các bộ truyện. |
| 🧩 **Thêm web không cần code** | Khai báo CSS selector trong `site_rules.json`. |
| 🎬 **Tự động dựng Thumbnails & Video** | Skill `.agents/skills/novel-video-production/` biến truyện đã cào thành kịch bản phân cảnh, ảnh scene sạch không chữ, bộ thumbnail tiếng Việt và video `.mp4` 1080p không âm thanh. |

Đã kiểm chứng: **truyenhoan.com**, **truyenfull.live** (bộ *Đại Niết Bàn* 956/956 chương, bộ *Bí Thư Trùng Sinh* 2.771/2.771 chương, đúng thứ tự, không trùng, không thiếu).

---

## 🚀 Bắt đầu nhanh

```bash
git clone https://github.com/SonNPXSE183201/Crawler.git
cd Crawler
pip install -r requirements.txt
```

**Windows:** nhấp đúp `run_cao_truyen.bat` → dán link truyện → trả lời vài câu hỏi.

**Dòng lệnh:**

```bash
python cao_truyen.py https://truyenhoan.com/dai-niet-ban.853/           # tải cả bộ
python cao_truyen.py <link> --start 1 --end 200 --merge                  # 1 đoạn + gộp file FULL
python cao_truyen.py <link> --merge --polish --providers "codex,agy,claude" # cào + lọc lặp + dịch mượt bản convert + gộp FULL
python cao_truyen.py <link> --info                                       # chỉ xem tên, tác giả, số chương
python cao_truyen.py <link CHƯƠNG đầu> --chapter                         # web không có danh sách chương
python cao_truyen.py --batch ds_link.txt                                 # nhiều truyện, mỗi dòng 1 link
python cao_truyen.py <link> --browser --show-browser                     # web chặn bot nặng / cần bấm captcha
python cao_truyen.py "https://www.youtube.com/watch?v=...&list=..." --start 1 --end 5 --merge --polish  # cào script YouTube + AI lọc & thay lời chào Tiệm Truyện Đô Thị
python cao_truyen.py https://www.69shuba.com/book/12345.htm --translate-zh --zh-genre "đô thị, quan trường" --merge  # cào raw Trung + Codex dịch chuẩn -> Việt
```

---

## ⚙️ Tham số

| Tham số | Ý nghĩa | Mặc định |
|---|---|---|
| `url` | Link trang truyện (có danh sách chương) hoặc link 1 chương | – (không có = chế độ hỏi đáp) |
| `--start` / `--end` | Khoảng chương cần tải | 1 → hết |
| `--workers` | Số luồng tải song song | theo từng web |
| `--delay` | Số giây nghỉ giữa các request | theo từng web |
| `--output` | Thư mục lưu | `output/<Tên truyện>/` |
| `--merge` | Gộp các chương đã tải thành 1 file FULL | tắt |
| `--clean` | Chạy lọc lặp tiêu đề, lặp đoạn và watermark ngay sau khi cào | tắt |
| `--polish` | Tự lọc lặp, phát hiện & dịch mượt chương convert qua CLI sau khi cào | tắt |
| `--providers` | Thứ tự CLI khi dùng `--polish` | `agy,codex,claude` |
| `--polish-workers` | Số luồng biên tập khi dùng `--polish` | `2` |
| `--polish-limit` | Giới hạn số chương biên tập mỗi lần chạy (`0` = tất cả) | `0` |
| `--overwrite` | Tải lại cả các chương đã có | tắt |
| `--info` | Chỉ xem thông tin truyện, không tải | tắt |
| `--chapter` | Coi link là 1 chương, đi theo nút "Chương sau" | tự đoán |
| `--batch` | File `.txt` chứa nhiều link | – |
| `--proxy` | Proxy, vd `http://127.0.0.1:8080`, `socks5://127.0.0.1:1080` | – |
| `--browser` | Luôn dùng Chrome thật | tự động |
| `--http` | Chỉ dùng HTTP, không bao giờ mở trình duyệt | tự động |
| `--show-browser` | Hiện cửa sổ Chrome (để tự bấm captcha / đăng nhập) | ẩn |
| `--channel-name` | Tên kênh thay thế lời chào khi cào YouTube | `Tiệm Truyện Đô Thị` |
| `--brand-window` / `--brand-min` / `--brand-max` | Tần suất chèn lời chào ngẫu nhiên trong cụm chương YouTube | `1–2` lần / `20` chương |
| `--no-brand` | YouTube: chỉ lọc kênh nguồn, không chèn lời chào kênh mới | tắt |
| `--single` / `--ai-mode` | YouTube: chỉ tải 1 video (`--single`) hoặc chọn AI mode `edges` / `full` | cả playlist / `edges` |
| `--translate-zh` / `--zh-genre` | Dịch truyện raw Trung → Việt **chỉ dùng Codex CLI** sau khi cào | tắt / `đô thị, hiện đại` |
| `--zh-workers` / `--zh-batch-size` / `--seed-vi-dir` | Số luồng Codex, kích thước lô khóa tên riêng, thư mục Việt tham khảo âm tên | `4` / `20` / – |

---

## 📁 Kết quả

```
output/
└── Đại Niết Bàn/
    ├── Chuong_0001.txt      # dòng 1: "Chương 1: Thời gian đảo ngược", sau đó các đoạn văn cách nhau 1 dòng trống
    ├── Chuong_0002.txt
    ├── ...
    ├── _nguon.json          # link nguồn + link từng chương (dùng để chạy tiếp)
    ├── _loi.txt             # danh sách chương lỗi (nếu có)
    ├── _glossary.json       # từ điển khóa tên nhân vật/địa danh khi dùng --polish
    ├── _convert_report.json # báo cáo chương convert từ detect_convert.py
    ├── _polish_state.json   # tiến độ biên tập để resume an toàn
    ├── _raw_backup/         # bản gốc trước khi biên tập lại
    └── Đại Niết Bàn_C1-956_FULL.txt   # khi dùng --merge / --rebuild-full
```

---

## 🧹 Làm sạch lặp, Biên tập bản convert & Thống kê (`scripts/`)

Tool cào tự động lọc watermark và lặp tiêu đề/đoạn ngay lúc lưu chương (`extract.py`, `engine.py`). Với các bộ truyện đã tải sẵn, dùng bộ script trong `scripts/`:

```bash
# 1. Lọc watermark, xóa tiêu đề "Chương xxxx:" lặp, khử lặp nửa chương & gộp lại _FULL.txt
python scripts/clean_chapters.py "output/<Tên Truyện>" --rebuild-full
python clean_watermark.py --path "output/<Tên Truyện>" --dry-run

# 2. Quét phát hiện các chương còn ở bản convert thô (QT, thiếu dấu câu, sót chữ Hán)
python scripts/detect_convert.py "output/<Tên Truyện>" --save-report

# 3. Biên tập mượt lại các chương convert qua CLI (khóa tên riêng, giữ nguyên sự kiện, QA tự động, hỗ trợ resume)
python -u scripts/polish_convert.py "output/<Tên Truyện>" --providers "codex,agy,claude" --codex-model "gpt-6-luna" --effort "low" --workers 4 --rebuild-full

# 4. Đếm ký tự cho 1 chương hoặc toàn bộ tất cả bộ truyện trong output/
python scripts/count_chapter_chars.py "output/<Tên Truyện>/Chuong_0001.txt"
python scripts/count_novel_chars.py --all --csv tong_hop.csv

# 5. Cào script YouTube -> tách chuẩn Chuong_XXXX.txt + AI lọc nguồn & chèn ngẫu nhiên 1-2 lời chào/20 chương
python scripts/crawl_youtube.py "https://www.youtube.com/watch?v=...&list=..." --start 1 --end 5 --ai-edit --merge
python -u scripts/edit_youtube_script.py "output/<Tên Truyện>_YT" --channel-name "Tiệm Truyện Đô Thị" --brand-window 20 --brand-min 1 --brand-max 2 --rebuild-full

# 6. Dịch truyện raw tiếng Trung -> Việt CHỈ DÙNG Codex CLI (khóa tên nhân vật/địa danh/chức vụ qua _zh_glossary.json)
python -u scripts/translate_raw_zh.py "output/<Tên Truyện>" --genre "đô thị, quan trường" --workers 4 --rebuild-full
```

---

## 🎬 Workflow tự động dựng Kịch bản, Thumbnails & Video (`novel-video-production`)

Skill dựng sẵn tại [`.agents/skills/novel-video-production/SKILL.md`](.agents/skills/novel-video-production/SKILL.md) tự động biến một bộ truyện trong `output/<Tên Truyện>` thành:
- **Kịch bản phân cảnh** chia theo số chương/phần tuỳ chọn (`kich_ban_scenes.md`, `parts_manifest.json`, `thumbnails.json`).
- **Bộ ảnh scene sạch (không chữ)** 16:9 (`art/p01.png`…) + **bảng QA**.
- **Bộ thumbnails 1920×1080** chuẩn style chữ hook tiếng Việt + badge `PHẦN XX` đặt tên `thumbnails/Chuong_XXXX-YYYY_TapZZZ.png`.
- **Video `.mp4` 1080p 30fps không âm thanh** (Ken Burns + crossfade `0.5s`) có nhãn tên truyện ở góc trên bên phải.

**Yêu cầu bổ sung:** `pip install pillow numpy`, `ffmpeg` trong PATH, và bộ CLI đã đăng nhập (`agy`, `codex`, `claude`):

| Công đoạn | CLI ưu tiên | Model & Effort tiết kiệm | CLI dự phòng (khi hết quota) |
|---|---|---|---|
| Làm sạch & biên tập convert (Bước 1B) | `codex` | `gpt-6-luna` (`reasoning_effort="low"`) | `agy` (`Gemini 4 Carbon (Medium)`) → `claude` (`sonnet`) |
| Viết kịch bản / JSON (Bước 2) | `agy` / `codex` | `Gemini 4 Carbon (Medium)` / `low` | `claude` (`--model sonnet --effort low`) |
| Sinh ảnh scene không chữ (Bước 3) | `agy` (`image-generator`) | `Gemini 4 Carbon (Low)` | `codex exec` (`image_gen__imagegen`, `low`) |

**Prompt `/goal` trọn gói (1 prompt duy nhất — tự biên tập nội dung lẫn dựng thumbnails & video):**
```text
/goal Dùng skill novel-video-production làm trọn gói (biên tập làm sạch nội dung + kịch bản + thumbnails + video) cho bộ @output/<Tên Truyện>, chia 20 chương/phần. Chỉ kết thúc khi đã: (1) lọc sạch 0 watermark, 0 lặp tiêu đề/đoạn và biên tập mượt toàn bộ chương bản convert bằng Codex CLI (gpt-6-luna, effort low; giữ nguyên 100% nội dung, tên nhân vật, sự kiện) + gộp lại _FULL.txt, (2) sinh xong kịch bản JSON (ưu tiên agy, hết quota sang codex/claude), (3) sinh và kiểm tra QA đủ toàn bộ ảnh scene sạch không chữ (ưu tiên agy, hết quota sang codex), (4) render đủ bộ thumbnails chuẩn Chuong_XXXX-YYYY_TapZZZ.png, và (5) xuất xong video .mp4 1080p 30fps không âm thanh có nhãn tên truyện góc trên bên phải đã kiểm tra bằng ffprobe và ảnh khung hình.
```

---

## 🗂️ Cấu trúc mã nguồn

```
Crawler/
├── cao_truyen.py          # điểm chạy: CLI + chế độ hỏi đáp
├── run_cao_truyen.bat     # nhấp đúp để chạy trên Windows
├── novel_tool/
│   ├── fetcher.py         # tải trang: curl_cffi, tự chuyển Chrome (Playwright), rate-limit, retry
│   ├── extract.py         # bóc nội dung, lọc watermark inline, tiêu đề, nút chương sau, danh sách chương
│   ├── sites.py           # cấu hình từng web + bộ cào tự nhận diện
│   ├── youtube.py         # cào phụ đề/script video & playlist YouTube (không cần yt-dlp)
│   ├── youtube_cleaner.py # lọc watermark/lời dẫn kênh YouTube nguồn & bộ lời chào Tiệm Truyện Đô Thị
│   ├── zh_translator.py   # engine dịch raw Trung -> Việt chỉ dùng Codex CLI + khóa _zh_glossary.json
│   └── engine.py          # điều phối: chọn chương, tải đa luồng, resume, lọc & lưu file, gộp file
├── site_rules.json        # thêm/sửa web bằng CSS selector
├── clean_censor.py        # khôi phục từ bị che (*) khi lưu chương
├── clean_watermark.py     # lọc watermark quảng cáo web truyện khỏi các file Chuong_*.txt
├── scripts/
│   ├── crawl_youtube.py       # CLI cào script YouTube (video lẻ hoặc playlist)
│   ├── edit_youtube_script.py # dùng AI CLI lọc lời chào nguồn & tạo lời chào đa dạng cho kênh đích
│   ├── translate_raw_zh.py    # dịch truyện raw Trung -> Việt chỉ dùng Codex CLI (khóa tên riêng + QA 5 lớp)
│   ├── clean_chapters.py      # lọc lặp tiêu đề, lặp đoạn, watermark & gộp lại _FULL.txt
│   ├── detect_convert.py      # phát hiện chương bản convert thô (QT, thiếu dấu câu, sót Hán)
│   ├── polish_convert.py      # biên tập mượt chương convert qua CLI (khóa tên riêng + QA)
│   ├── count_chapter_chars.py # đếm ký tự, từ, đoạn văn cho 1 chương
│   └── count_novel_chars.py   # đếm ký tự cho 1 hoặc tất cả bộ truyện (--all, --csv, --json)
├── .agents/skills/novel-video-production/
│   ├── SKILL.md           # hướng dẫn & quy trình skill dựng kịch bản, thumbnails, video
│   ├── resources/         # font Anton-Regular.ttf & ảnh tham chiếu phong cách style_ref.png
│   └── scripts/           # 6 script tự động (digest, sinh kịch bản, sinh ảnh, thumbnail, video)
└── requirements.txt
```

---

## ⚠️ Lưu ý

- Một số web dựng chương bằng nút JavaScript, không có link thật (vd truyenchu.com.vn), nên hiện chưa cào được.
- **truyendich.space tự đăng trùng nhiều chương** (vd chương 383 có nội dung giống chương 226), nên lấy nguồn khác.
- Một số web bị nhà mạng chặn: bật 1.1.1.1 / WARP hoặc dùng `--proxy`.
- Chương VIP / cần đăng nhập sẽ bị đánh dấu lỗi trong `_loi.txt`.
- Chỉ dùng cho mục đích cá nhân, tôn trọng bản quyền của tác giả và dịch giả.
