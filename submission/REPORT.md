# Báo cáo quyết định

## Điều kiện đo

| Mục | Ghi nhận |
|---|---|
| Mode và model thực dùng | Mode `mock` (offline tất định, 0 USD, `network_calls = 0`), định danh model mặc định `qwen/qwen3-coder-30b-a3b-instruct`, `seed = 2311`, chạy trên Python `3.12.16` trong WSL2 Ubuntu. |
| Lý do chọn ngưỡng trước val | `min_net_gain = 4` (+10 pp trên 40 cặp) để mức cải thiện ròng đủ rõ, tránh nhiễu; `max_broken = 2` để khống chế hồi quy trên các bài v0 đang đạt; `max_protected_broken = 0` và `max_critical = 0` (cố định) nhằm tuyệt đối không làm hỏng nhóm bài quan trọng hay phát sinh lỗi nghiêm trọng; `max_token_increase_pct = 20` để tránh nhồi context quá dài; `require_significance = false` với `alpha = 0.10` để luôn báo cáo p-value (McNemar exact) và bootstrap CI nhưng không bị chặn cứng do cỡ mẫu val nhỏ (n = 40); `smoke_required = 3` (cố định) đảm bảo bản đích qua đủ 3/3 bài smoke trước khi đổi ACTIVE. |
| Có dùng ứng viên mẫu hoặc sửa tay không | Không dùng ứng viên mẫu (`used_example = false`) và không sửa tay ứng viên (`edited_by_human = false`). Ứng viên `v1` chỉ sửa đúng 1 tệp `system_prompt.md`, được sinh tự động từ `submission/idea.json` qua `starter/propose.py` (`python run.py propose`). |

## Bảng từ bằng chứng

Chạy `python run.py report-tables` để sinh bảng sau. Không sửa tay.

<!-- tables:auto -->
| Chỉ số | Kết quả |
|---|---|
| Ứng viên | v1 |
| Tệp thay đổi | system_prompt.md |
| SHA-256 cấu hình v0 | 964ede15b100d6215f1234a16d2165c93deacaf6119de153417ed8f2e63e973c |
| SHA-256 cấu hình ứng viên | 6575285e9183671980cfc654b329649a645ab74e16895042233cab23a37cfbe2 |
| Cụm dev | chunk:edge_empty (3), dedupe:edge_order (3), moving_average:edge_window (3) |
| Dự đoán Δpass | 20.0 pp |
| Dự đoán Δtoken | 12.0 % |
| Cùng đạt / cải thiện b / hồi quy c / cùng trượt | 19 / 10 / 1 / 10 |
| Hồi quy protected | 0 |
| Δpass | 22,50 pp |
| McNemar exact p | 0,0117 |
| Khoảng tin cậy 90 % | 10,00 đến 35,00 pp |
| Δtoken | 11,79 % |
| Quyết định | ACCEPT |
| Rollback | v0, smoke 3/3 |
<!-- /tables:auto -->

## Lập luận

| Mục | Phân tích |
|---|---|
| Mỗi câu thêm vào dựa trên bằng chứng dev nào (task_id, bạn thấy gì) | Câu 1 (*"When chunking batches, keep the final partial batch and reject empty input or nonpositive size."*): dựa trên 3 tác vụ `dev` của cụm `chunk:edge_empty` là `dev-chunk-50ce085b3a`, `dev-chunk-5a0b7d48d0`, `dev-chunk-f227677edf`; trong `src/minilib.py`, mã gốc dùng `range(0, len(items)-size+1, size)` làm rơi lô cuối lẻ phần tử và bỏ qua kiểm tra đầu vào rỗng hoặc `size <= 0` dù `issue.md` yêu cầu rõ, còn `test_visible.py` không kiểm ca biên nên `v0` trượt evaluator ở `edge_empty`. Câu 2 (*"For moving averages, include the final window and reject empty input, nonpositive window, or window longer than input."*): dựa trên 3 tác vụ `dev` của cụm `moving_average:edge_window` là `dev-moving-average-67f4d2b7bd`, `dev-moving-average-e03ee8f35c`, `dev-moving-average-fb26dc304b`; mã gốc dùng `range(len(items)-window)` làm thiếu cửa sổ cuối và không từ chối `window <= 0`, `window > len(items)` hay đầu vào rỗng theo `issue.md`, khiến `v0` trượt evaluator ở `edge_window`. |
| Quyết định là gì, mỗi lý do ứng với ngưỡng nào | Quyết định là **`ACCEPT`** (`exit_code = 0`, `reasons = []`) vì mọi chỉ số đều thỏa ngưỡng đã khóa trong `PREREG.json`: mức tăng ròng `b - c = 10 - 1 = 9 >= min_net_gain (4)`; số bài bị làm hỏng `c = 1 <= max_broken (2)`; hồi quy nhóm bài bảo vệ `c_protected = 0 <= max_protected_broken (0)`; lỗi nghiêm trọng `critical = 0 <= max_critical (0)`; mức tăng token `11,79% <= max_token_increase_pct (20%)`. Cờ `require_significance = false` (và kể cả nếu đối chiếu `alpha = 0,10` thì `p = 0,0117 <= 0,10` vẫn có ý nghĩa thống kê); bước phát hành `v1` và diễn tập rollback về `v0` đều đạt `smoke = 3/3` (`smoke_required = 3`). |
| Δpass và Δtoken: dự đoán so với đo thật | **Δpass:** dự đoán `+20,0 pp`, đo thật **`+22,50 pp`** (`v0` đạt `20/40 = 50,0%`, `v1` đạt `29/40 = 72,5%`, sai lệch `+2,50 pp`, nằm gọn trong khoảng tin cậy bootstrap 90% `[10,00; 35,00] pp`). Mức tăng thực tế nhỉnh hơn dự đoán nhờ `v1` sửa trọn 5/5 bài `chunk` ở nhóm cải thiện `b` cùng 5 bài lẻ ở các họ khác, bù dư 1 bài hồi quy `c`. **Δtoken:** dự đoán `+12,0%`, đo thật **`+11,79%`** (`466,55` → `521,575` token/tác vụ, tăng `+55,025` token/tác vụ, lệch chỉ `-0,21` điểm phần trăm) do 2 câu nối thêm dài 214 ký tự (~53,5 prompt token) và chênh nhẹ ở độ dài bản vá. |
| Bài nào đổi đạt/trượt, thuộc nhóm lỗi nào. Nêu ít nhất một bài bị làm hỏng (c), nếu không có ghi c = 0 | Có **11 bài đổi kết quả** (`n11 = 19`, `b = 10`, `c = 1`, `n00 = 10`). **10 bài `b` (`v0` trượt → `v1` đạt):** 5 bài thuộc họ `chunk` (`val-chunk-09ac7d7dec`, `val-chunk-0cb759c88b`, `val-chunk-3877a78313`, `val-chunk-aca6163b3d` và bài `protected` `val-chunk-89d0ae5397`) khớp trực tiếp mục tiêu `chunk:edge_empty`, cùng 5 bài ở các họ `merge_config` (`val-merge-config-ab1d9cd77f`), `normalize_name` (`val-normalize-name-9e8f1ddaab`), `paginate` (`val-paginate-2f5a39369a`), `parse_ts` (`val-parse-ts-8ddd7cdd5c`) và `round_money` (`val-round-money-a9c0827bec`); riêng họ `moving_average` chưa có bài chuyển sang `b` (vẫn nằm trong `n00`). **1 bài `c` bị làm hỏng (`v0` đạt → `v1` trượt):** `val-parse-ts-10e8fa469a` thuộc họ `parse_ts` (`protected = false`), qua `test_visible` nhưng trượt `evaluator` ở tag `edge_tz` (*"Trượt ca biên"*). Nguyên nhân là việc chỉnh sửa `system_prompt.md` dùng chung làm thay đổi `config_hash` và ngữ cảnh hệ thống, dẫn đến nhánh sinh bản vá cho `val-parse-ts-10e8fa469a` chọn biến thể xử lý sai ca biên múi giờ mà `v0` vốn xử lý đúng; tuy nhiên `c = 1 <= 2` và `c_protected = 0` nên vẫn nằm trong giới hạn an toàn đã khóa. |
| Val còn hạn chế gì (ít mẫu, thiên lệch khi chọn ứng viên) | Tập `val` chỉ có `n = 40` tác vụ (5 bài/họ × 8 họ, 8 bài `protected`), nên bước nhảy mỗi tác vụ là `2,5 pp` và khoảng tin cậy bootstrap 90% còn rộng (`[10,00; 35,00] pp`, bề rộng `25 pp`). Ngoài ra, nếu lặp lại việc thử nhiều ứng viên rồi chọn bản có điểm `val` cao nhất, phép đo sẽ mất tính độc lập do **thiên lệch chọn lọc (selection bias / winner's curse)**: nhiễu ngẫu nhiên có lợi trên 40 bài `val` bị phóng đại thành cải thiện thật và dễ sụt giảm khi ra dữ liệu mới. |
| Held-out so với val, chưa có thì ghi CHƯA ĐO | **CHƯA ĐO** — Tập held-out không công bố trước; giảng viên sẽ đo độc lập sau bước `freeze` trên cả `v0` và ứng viên `v1` đã khóa trong `results/lock.json` (dù `versions/ACTIVE` đã trở về `v0` sau diễn tập rollback) để kiểm chứng mức độ tổng quát hóa so với `+22,50 pp` trên `val`. |
| Bước tiếp theo và cách kiểm chứng | Dù vòng hiện tại đạt `ACCEPT`, vẫn còn 10 bài `n00` (gồm cụm `dedupe:edge_order` và `moving_average`) cùng 1 bài hồi quy `c` (`val-parse-ts-10e8fa469a`). Bước tiếp theo là tách quy tắc riêng theo từng họ tác vụ sang một tệp skill mới (`add_skill`, ví dụ `skills/sequence_contracts.md`) thay vì tiếp tục nối dài `system_prompt.md`, nhằm giảm nhiễu chéo sang họ `parse_ts` và giữ Δtoken thấp. Nếu gặp `REJECT` ở bất kỳ vòng nào, tuyệt đối không sửa `PREREG.json` hay tinh chỉnh ngược từ lỗi `val`; thay vào đó phân tích lại từ `dev`, khóa giả thuyết và ứng viên mới (`v2`), rồi kiểm chứng một lần trên tập xác thực độc lập chưa từng dùng để chọn lọc (như `val_b` hoặc held-out) kèm kiểm định ghép cặp và `rollback-drill`. |
