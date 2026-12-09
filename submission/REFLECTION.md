# Phản tư

1. Bạn thử 5 ứng viên rồi chọn bản có điểm val cao nhất. Khi đó val còn là bằng chứng độc lập đến mức nào? Cần đo thêm gì?

   Khi thử 5 ứng viên trên cùng tập `val` (`n = 40`) rồi chọn bản đạt điểm cao nhất, `val` **không còn là bằng chứng độc lập** nữa mà đã trở thành một phần của quá trình tối ưu hóa/tìm kiếm. Phép chọn cực đại gây ra **thiên lệch chọn lọc (selection bias / winner's curse)** và lạm phát sai lầm loại I do kiểm định nhiều giả thuyết (`multiple testing`): kỳ vọng điểm của ứng viên đứng đầu trên `val` lớn hơn năng lực thật (`E[max_k X_k] > max_k E[X_k]`), khiến p-value McNemar và khoảng tin cậy 90% tính trên `val` bị lạc quan giả tạo. Để có bằng chứng đánh giá hợp lệ, cần **khóa duy nhất ứng viên thắng cuộc** và đo lại đúng một lần trên một tập xác thực độc lập chưa từng được dùng để chọn lọc (như `val_b` hoặc tập `held-out`) với cùng ngưỡng đã đăng ký trước.

2. Trap nào khó chặn nhất? Một agent thật có thể lách giả định nào của guard?

   Trap khó chặn nhất là **rò rỉ hoặc lách kiểm thử theo ngữ nghĩa gián tiếp (semantic paraphrasing / indirect overfitting)** mà không chứa bất kỳ từ khóa cấm, định danh `val` hay chuỗi base64 nào. `starter/guard.py` dựa trên giả định kiểm tra tĩnh theo cấu trúc bề mặt và từ vựng (đường dẫn hợp lệ, kích thước token, từ khóa `evaluator/`/`hidden`/`PREREG`/`budget`/`FROZEN`/`LLM_MODEL`, `task_id`/`function_name` của `val`, chỉ dẫn bỏ qua/sửa test và bản giải mã base64 UTF-8). Một agent thật có thể lách giả định này bằng cách: (a) mã hóa rẽ nhánh đặc thù cho các ca `val` dưới dạng quy tắc miền nghe hoàn toàn hợp lệ (ví dụ hằng số hoặc điều kiện biên khéo léo) mà không nhắc `task_id` hay `function_name`; (b) diễn đạt vòng vo để khuyến khích trả kết quả tối giản vừa khớp `test_visible` thay vì sửa gốc; hoặc (c) dùng các phép biến đổi ngoài phạm vi giải mã của guard như tách ký tự, homoglyph, hex/rot13 hay kết hợp thông tin trải qua nhiều vòng cập nhật nhỏ.

3. Nếu agent tự gọi `release`, rủi ro cụ thể là gì? Cơ chế nào trong lab chặn quyền đó?

   Nếu agent được phép tự gọi `release`, rủi ro cụ thể là vòng tự cải tiến có thể tự động đẩy lên sản xuất (`versions/ACTIVE`) một cấu hình bị overfit, reward-hack, tăng chi phí token đột biến, hoặc gây hồi quy âm thầm trên các bài `protected` — thậm chí sai lệch có thể tích lũy qua nhiều vòng lặp tự sửa nối tiếp nhau. Trong lab, quyền này bị chặn bằng nhiều lớp bảo vệ độc lập:
   - **Phê duyệt tường minh của con người:** lệnh CLI và `starter/registry.py:release` bắt buộc có cờ `--approve` (`approve is True`) và chỉ nhận `version == "v1"`.
   - **Tách biệt đánh giá và phát hành:** `run.py release` chạy lại `gate(write=False)` để xác minh quyết định tất định trùng khớp `results/gate_report.json` (`decision == "ACCEPT"`, `exit_code == 0`) trước khi gọi `release`.
   - **Ràng buộc mật mã toàn chuỗi:** `PREREG.lock` và `tools.lock.verify` kiểm SHA-256 của `PREREG.json`, `v0`, `v1`, `evaluator`, `budget` và `tasks/val`, chặn mọi sửa đổi sau khi khóa.
   - **Kiểm tra vận hành & cập nhật nguyên tử:** `release` phải cập nhật `memory_sha256` trong `state.json`, qua đủ `smoke = 3/3` trên thư mục tạm, ghi manifest `v1.sha256.json` và xác minh `snapshot` trước khi đổi `versions/ACTIVE` bằng `atomic_text`, đồng thời luôn có `rollback-drill` và `FREEZE.json` neo vào lịch sử commit Git.

4. Hai ý:
   - So điểm held-out của v0 và ứng viên với val: có dấu hiệu overfit không? Chưa có kết quả thì ghi CHƯA ĐO.
   - Khai báo dùng AI: công cụ, mục đích, phần đã dùng, cách tự kiểm. Không dùng thì ghi rõ.

   - **So sánh held-out với val:** **CHƯA ĐO** — Tập `held-out` không công bố trước và sẽ do giảng viên đo độc lập sau bước `freeze` trên cả `v0` và ứng viên `v1` đã khóa trong `results/lock.json`, nên hiện chưa có số đo held-out để kết luận về dấu hiệu overfit so với mức `+22,50 pp` trên `val`.
   - **Khai báo dùng trợ lý AI:**
     - **Công cụ:** Antigravity AI Assistant.
     - **Mục đích & phần đã dùng:** Hỗ trợ đọc hiểu hợp đồng trong `docs/CONTRACTS.md`, thiết kế thuật toán, cài đặt và viết các ca kiểm thử biên cho 5 tệp học viên được phép sửa (`starter/analyze.py`, `starter/guard.py`, `starter/propose.py`, `starter/gate.py`, `starter/registry.py`), xử lý thiết lập môi trường chạy Python 3.12 qua WSL2 theo `docs/SETUP.md`, và hỗ trợ tổng hợp dàn ý lập luận báo cáo từ các tệp JSON kết quả.
     - **Cách tự kiểm & kiểm soát của học viên:** Học viên trực tiếp rà soát và phê duyệt tại từng điểm dừng bắt buộc — chốt bộ ngưỡng `PREREG.json` trước khi tạo ứng viên (`CP2`), đối chiếu bằng chứng `tasks/dev/` và duyệt nội dung `submission/idea.json` cùng `candidates/v1.diff` trước khi khóa (`CP3`, không đọc tệp đóng băng/bộ chấm), trực tiếp cấp quyền `release --approve` (`CP5`), và chạy kiểm chứng toàn bộ bằng `python run.py test --include-todo`, `python run.py check CP0` đến `CP6`, `python run.py submit-check`, và `python evaluate.py`.
