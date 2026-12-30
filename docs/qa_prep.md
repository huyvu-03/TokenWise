# TokenWise — Technical Q&A

20 câu hỏi luyện bảo vệ. ★ đánh dấu 10 câu ưu tiên nhất.

## Kiến trúc và execution flow

### 1. ★ TokenWise hoạt động end-to-end như thế nào?

Em cài `PreToolUse` hook ở cấp project để kiểm tra lệnh shell của Codex và rewrite những lệnh đủ điều kiện sang Python wrapper. Wrapper chạy lệnh gốc một lần, lưu raw output, lọc stdout và trả kết quả về Codex. SQLite lưu telemetry để Streamlit dashboard hiển thị.

### 2. ★ Tại sao dùng PreToolUse thay vì PostToolUse?

Trong thử nghiệm ban đầu, lệnh exit code 7 nhưng payload của `PostToolUse` chỉ chứa stdout và khi thay kết quả thì mất thông tin exit code. Với `PreToolUse`, wrapper trực tiếp nhận exit code, stdout và stderr của child process để lưu và xử lý trước khi trả về Codex.

### 3. TokenWise nhận diện, kiểm tra và rewrite lệnh như thế nào?

Hook đọc `tool_input.command`, parse cú pháp PowerShell đơn giản và dùng allowlist theo executable, subcommand và arguments, gồm pytest, Git status/log/diff, Cargo/Go test và Python log script đã đăng ký. Nó chuyển argv đã xác thực thành Base64 JSON để gọi wrapper, kiểm tra lại executable và working directory trong PowerShell, rồi wrapper validate payload lần nữa trước khi chạy với `shell=False`. Lệnh có pipeline, redirection hoặc tham số ngoài allowlist đi theo luồng native.

### 4. Wrapper, storage và dashboard giao tiếp bằng cách nào?

Wrapper lưu `stdout.raw`, `stderr.raw` và `stdout.optimized` theo run ID trong `.tokenwise/outputs/`, còn SQLite lưu metadata, số token ước tính và timing. Dashboard đọc các file và database này, cập nhật `state.json` khi người dùng bật/tắt, có hiệu lực ở lệnh tiếp theo. Wrapper vẫn chạy khi dashboard đóng.

## Filtering và information preservation

### 5. ★ TokenWise định nghĩa thông tin quan trọng và dư thừa như thế nào? Có hiểu task của agent không?

Em dùng quy tắc theo từng loại lệnh, giữ diagnostics, summary, trạng thái và nội dung chưa nhận diện được, đồng thời loại bỏ các mẫu output đã biết là lặp lại hoặc dư thừa. Đây là command-aware filtering dựa trên category, argv và mẫu stdout. TokenWise hiện chưa phân tích prompt, lịch sử hội thoại hay mục tiêu cụ thể của task.

### 6. ★ Bộ lọc pytest loại bỏ và giữ lại những gì?

Bộ lọc bỏ header metadata, các dòng test `PASSED` và progress chỉ gồm dấu chấm, đồng thời giữ final summary, warnings, skips, xfails và các dòng lạ. Ví dụ, một danh sách dài test thành công có thể rút còn số dòng đã bỏ và `100 passed in 2.00s`. Nếu exit code khác 0 hoặc không nhận diện được final summary thì trả raw output.

### 7. ★ Bộ lọc Git có làm mất thông tin về thay đổi code không?

`git status` bỏ advice như `use "git add ..."`, giữ branch, file paths và trạng thái staged/unstaged/untracked. `git log` gộp commit hash, author, date thành header ngắn và giữ commit message. `git diff` chỉ bỏ cặp nhãn `--- a/...` và `+++ b/...` trùng thông tin trước hunk, giữ mọi hunk, blob hash, lockfile và metadata khác.

### 8. ★ Bộ lọc application logs xử lý log lặp như thế nào?

Chỉ các Python log script hữu hạn đã đăng ký mới được lọc, và các dòng `INFO`/`DEBUG` phải giống hệt nhau, đứng liên tiếp mới được gộp. Ví dụ, 50 dòng `INFO: polling` trở thành `INFO: polling (repeated 50 times)`. Các dòng khác nhau, `WARNING`, `ERROR`, `CRITICAL`, traceback và dòng chứa từ khóa chẩn đoán được giữ lại.

### 9. ★ Nếu lọc nhầm và bỏ mất thông tin agent cần thì sao?

Wrapper lưu raw stdout và stderr đầy đủ trước khi phát optimized output, kèm recovery hint chỉ đến thư mục của run. Agent có thể đọc file trực tiếp hoặc dùng `tokenwise show <run_id>` để lấy lại output mà không chạy lại lệnh. Việc tự nhận biết khi nào cần phục hồi vẫn phụ thuộc agent, nên lọc theo quy tắc chưa bảo đảm giữ đủ thông tin cho mọi task.

### 10. ★ Khi nào TokenWise trả raw output?

Wrapper trả raw nếu child exit khác 0, stdout rỗng hoặc không phải UTF-8, một trong hai stream vượt 10 MiB, hoặc filter không áp dụng được. Kết quả cũng phải giảm cả byte và estimated token sau khi cộng recovery hint, nếu không thì giữ raw, ví dụ `git log --oneline` vốn đã ngắn. Lỗi filter, metrics hoặc persistence cũng kích hoạt raw fallback.

## Reliability và security

### 11. Exit code, stderr và failed command được xử lý ra sao?

Wrapper dùng `subprocess.Popen` với argv và `shell=False`, capture hai stream riêng bằng temporary files và giữ nguyên stderr dưới dạng bytes. Mọi exit code khác 0 đều trả raw stdout/stderr, đồng thời PowerShell dùng `exit $LASTEXITCODE` để truyền chính xác exit code của child. Vì vậy pytest collection error vẫn giữ đầy đủ diagnostics.

### 12. Rewrite có làm thay đổi sandbox và approval của Codex không?

Codex vẫn kiểm tra quyền và sandbox trên lệnh đã rewrite, wrapper và child chạy trong đường thực thi đó. TokenWise cài hook cấp project cần được review/trust, không thêm blanket approval hay sửa global configuration. Approval prompt có thể khác vì command classifier nhìn thấy lệnh wrapper.

### 13. Nếu TokenWise tự gặp lỗi thì chuyện gì xảy ra?

Hook gặp lỗi sẽ không rewrite, còn lỗi tạo storage trước khi chạy child khiến wrapper chạy lệnh một lần với stdio native. Nếu lỗi lưu file, filter hoặc SQLite xảy ra sau khi child chạy xong, wrapper phát lại raw streams và giữ exit code, không thực thi lại child. Nếu wrapper không khởi động được hoặc payload không hợp lệ, lệnh báo lỗi và cần sửa cài đặt hoặc tắt TokenWise.

## Evaluation

### 14. ★ Estimated tool-output tokens và actual model input tokens được đo thế nào?

Wrapper dùng `tiktoken:o200k_base` từ cache local hoặc fallback `ceil(bytes/4)` có ghi nhãn, so sánh raw với emitted stdout và stderr, tính cả recovery hint. Tỷ lệ tổng là tổng số token ước tính tiết kiệm chia tổng raw tokens, kể cả ca fallback. Actual model input lấy từ `turn.completed.usage.input_tokens` của `codex exec --json` trên các fresh session, đã bao gồm cached input và hiện chưa được thu thập trên dashboard.

### 15. ★ Các con số 65.3%, 9.70% và 17.31% có ý nghĩa gì?

65.3% là estimated tool-output reduction trên 15 ca deterministic và fixture, từ 6.124 xuống 2.127 tokens ở lần chạy mới nhất. 9.70% là actual model input reduction của 5 cặp synthetic tasks, từ 249.041 xuống 224.877 tokens. 17.31% là actual model input reduction của một cặp real-world R2 về dashboard maintenance đã hoàn thành, từ 538.055 xuống 444.936 tokens.

### 16. Vì sao actual input reduction nhỏ hơn tool-output reduction, và TokenWise bổ sung native truncation/compaction thế nào?

Model input còn chứa instructions, history, code và kết quả của những tool khác, đồng thời Codex có thể tự truncate output lớn. TokenWise lọc output đủ điều kiện ngay khi lệnh hoàn tất trước khi kết quả vào context, còn native truncation và compaction vẫn hoạt động trong Codex. Em chưa đo được số lần compaction giảm bao nhiêu.

### 17. Em kiểm chứng correctness và information retention như thế nào?

Các unit/integration tests kiểm tra mẫu diagnostics, raw recovery, stderr, exit code và single execution, còn benchmark đạt 49/49 retention checks đã định nghĩa trên 15 ca. Năm synthetic tasks đạt 5/5 native và 4/5 enabled theo automated checker, sau manual review câu trả lời Git đúng porcelain notation thì cả hai đạt 5/5. Với R2, cả hai checkout đạt 12/12 independent acceptance checks sau review.

### 18. Hạn chế chính của benchmark là gì?

Mỗi synthetic task chỉ có một cặp thử nghiệm và pytest có số tool calls khác nhau (6 native, 3 enabled), nên chưa thể quy toàn bộ mức giảm 9.70% cho filtering. Real-world chỉ có một cặp hoàn thành, R2 capture 2/8 shell calls và đủ 2/2 lệnh eligible, còn cả hai phiên R1 timeout, thiếu actual usage và checkout enabled thiếu regression tests được yêu cầu. Kết quả mang tính mô tả, chưa đủ để khẳng định mức tiết kiệm tổng quát hay mức giảm usage allowance.

## Design decisions và differentiation

### 19. Tại sao chọn deterministic filtering thay vì LLM summarization?

Với các output có cấu trúc như pytest và Git, em có thể viết pure functions dựa trên pattern cụ thể, kiểm thử trực tiếp thông tin cần giữ và cho kết quả nhất quán với cùng input. Cách này không cần thêm LLM call và giảm rủi ro tạo thông tin sai, nhưng độ bao phủ phụ thuộc vào phạm vi quy tắc.

### 20. RTK đã có rồi, TokenWise khác gì và còn hạn chế gì?

RTK là dự án tham khảo đã có command proxy và command-specific filters, còn TokenWise là implementation độc lập tập trung vào Windows PowerShell/Codex CLI với dashboard local, bật/tắt theo project và đối chiếu raw/emitted output phục vụ đánh giá. Em chưa benchmark trực tiếp với RTK, và allowlist hiện còn hẹp, có overhead từ wrapper, Cargo/Go mới được đánh giá bằng fixtures do thiếu toolchain. Hướng cải thiện là mở rộng command coverage, kiểm thử nhiều workload thực tế và bổ sung live model-usage telemetry.

---

**Nguồn đối chiếu khi cần giải thích sâu hơn**

- [README](../README.md), [Research](research.md), [Implementation plan — Architecture](plan.md#architecture), [Evaluation](evaluation.md) và [slides](presentation/index.html).
- [Hook](../tokenwise/hook.py), [command validation](../tokenwise/commands.py), [runner](../tokenwise/runner.py), [filters](../tokenwise/filters/), [storage](../tokenwise/storage.py), [metrics](../tokenwise/metrics.py), [dashboard](../dashboard.py).
- [Filter tests](../tests/test_filters.py), [runner tests](../tests/test_runner_m2.py), [edge cases](../tests/test_edge_cases.py), [evaluation harness](../benchmarks/evaluate.py), [real-world acceptance checks](../benchmarks/real_world_oracles.py).
