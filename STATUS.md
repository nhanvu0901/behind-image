# Tiến độ

- Đã đọc TASK.md, đặc tả nguồn BIO trong prompt dàn ý và cách tính mã băm thẻ kết.
- Kế hoạch kiểm tra: cache và thứ tự nguồn, tích hợp brief và thẻ kết, thời hạn và cảnh báo của job dàn ý.
- Đã nối tra cứu Wikipedia/Wikidata và You.com vào job dàn ý. Cache được ghi nguyên tử, dùng lại giữa các dự án của cùng họa sĩ và lưu cả kết quả rỗng. Lỗi dịch vụ được ghi vào kết quả job để lần chạy sau có thể thử lại.
- BIO được hiển thị kèm URL trong brief và giao diện Kịch bản. Thẻ kết chỉ đọc và băm nguồn sách. Lượt You.com được ghi theo cấu trúc `result.web.searches` của pipeline.
- Đã kiểm tra media và giao diện với dữ liệu giả lập. Bản đối chứng từ HEAD tái hiện các lỗi fixture trong các bộ script, editor và auto.

## Tệp thay đổi

- Tra cứu và tạo kịch bản: `bti/script/painter_bio.py`, `bti/script/brief.py`, `bti/script/generate.py`
- Thẻ kết: `bti/script/endcard.py`, `bti/script/endcard_job.py`
- You.com và API: `bti/media/sources/web.py`, `bti/editor/script_api.py`, `bti/editor/state_api.py`
- Giao diện: `bti/editor/static/js/views/script.js`, `bti/editor/static/js/views/artwork.js`, `bti/editor/static/js/labels.js`, `bti/editor/static/js/errmsg.js`, `bti/editor/static/js/websearchswitch.js`
- Kiểm thử và tiến độ: `tests/script/test_painter_bio.py`, `tests/editor_frontend/websearchswitch.test.mjs`, `STATUS.md`

## Kiểm thử

- `tests/script`: 581 qua, 3 lỗi thiếu thư mục `projects/arnolfini-from-books/source/`, tái hiện trên HEAD trước thay đổi.
- `tests/media`: 461 qua. `tests/editor_frontend`: 500 qua, 1 bỏ qua.
- `tests/editor`: 458 qua, 17 bỏ qua, cùng 62 test lỗi ở đối chứng. `tests/auto`: 367 qua, cùng 8 test lỗi ở đối chứng.
- `tests/state`: 378 qua, 5 bỏ qua, cùng 15 test lỗi ở đối chứng.
- Đã chạy `git diff --check`. Phản hồi mạng trong các test tra cứu đều được giả lập.

STUCK: Mã và kiểm thử mới đã hoàn tất, nhưng chưa đạt điều kiện toàn bộ test xanh vì worktree thiếu nguồn Arnolfini và các bộ editor, state, auto còn lỗi đã tái hiện ở HEAD trước thay đổi.
