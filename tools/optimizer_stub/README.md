# Bộ tối ưu giả (optimizer stub)

Bộ tối ưu giả đứng thay bộ tối ưu MIP thật của nhóm, để kiểm cả đường tích hợp mà không
phải chờ bộ tối ưu thật (story 7.3). Nó chỉ gọi API ngoài `/api/ext/v1` của MIS bằng key
`optimizer`, giống hệt một hệ thống bên ngoài:

1. `POST /optimizer/jobs/claim`: nhận job kế tiếp (204 khi không có job).
2. Tính câu trả lời từ `snapshot` và `request` của job.
3. `POST /optimizer/jobs/{job_code}/result` (hoặc `/fail`).

Code chỉ dùng thư viện chuẩn của Python, không import gì từ `mis` hay `config`.
Cần **Python 3.14** (cùng bản với image của MIS; code dùng cú pháp chỉ có từ 3.14),
nên cách dễ nhất là chạy trong image django như dưới.

## Cấp key

1. Đăng nhập MIS bằng tài khoản Điều độ/Quản trị.
2. Vào **Quản trị › API key** (`/quan-tri/api-key`), bấm **Cấp key** cho phạm vi
   `optimizer`. Phạm vi đã có key đang hoạt động thì phải thu hồi key cũ trước.
3. Sao chép chuỗi key. Key chỉ hiện một lần.

## Chạy

Bộ tối ưu giả là service `optimizer-stub` trong `docker-compose.local.yml`, nằm dưới hồ
sơ (profile) `optimizer-stub` nên **không** chạy cùng `docker compose up` thường. Bật nó
khi stack đang chạy:

```bash
MIS_OPTIMIZER_KEY=<key> docker compose -f docker-compose.local.yml --profile optimizer-stub up optimizer-stub
```

Đổi chế độ bằng `OPTIMIZER_STUB_MODE` (mặc định `correct`):

```bash
MIS_OPTIMIZER_KEY=<key> OPTIMIZER_STUB_MODE=violate docker compose -f docker-compose.local.yml --profile optimizer-stub up optimizer-stub
```

Tắt: `Ctrl+C`, hoặc `docker compose -f docker-compose.local.yml --profile optimizer-stub stop optimizer-stub`.

Chạy tay trong container django (từ `/app`):

```bash
MIS_OPTIMIZER_KEY=<key> python -m tools.optimizer_stub --mode correct --kinds SINGLE,RESHUFFLE --interval 0.5
```

| Tham số | Mặc định | Ý nghĩa |
|---|---|---|
| `--base-url` | env `MIS_EXT_BASE_URL`, hoặc `http://django:8000/api/ext/v1` | Gốc API ngoài |
| `--mode` | env `OPTIMIZER_STUB_MODE`, hoặc `correct` | Chế độ trả lời (bảng dưới) |
| `--kinds` | mọi loại | Loại job nhận: `SINGLE`, `VESSEL_BATCH`, `RESHUFFLE`, cách nhau dấu phẩy |
| `--interval` | `0.5` | Số giây chờ giữa hai lần hỏi khi không có job |

Key luôn lấy từ biến môi trường `MIS_OPTIMIZER_KEY`. Thiếu key thì chương trình thoát
kèm hướng dẫn cấp key. Mỗi job được ghi một dòng log: mã job, loại, chế độ, kết quả.
Gặp 429 thì chờ đúng `retry_after_s` rồi gọi lại; lỗi mạng thì ghi log rồi thử lại ở
vòng sau.

## Các chế độ

| Chế độ | Bộ tối ưu giả làm gì | MIS phản ứng |
|---|---|---|
| `correct` | SINGLE/VESSEL_BATCH: chọn ô hợp lệ cho từng container theo thứ tự `request.place`. RESHUFFLE: dời các container phía trên (từ trên xuống) sang chồng khác, `seq` từ 1 | Gợi ý nguồn MIP; G2 đi `WAITING_OPTIMIZER → PLACED`, G3 hiện "MIP" |
| `violate` | Như `correct`, nhưng container đầu tiên vào một ô đang có container (HC-1). RESHUFFLE: bước 1 đặt lơ lửng (HC-2) | Đề xuất bị loại kèm mã HC; container đó dùng dự phòng (`MIP_REJECTED`). Không dựng được vi phạm (không có claim và không còn chồng trống; RESHUFFLE: không còn chồng trống) thì ghi cảnh báo vào log và nộp như `correct` |
| `late` | Như `correct`, nhưng chờ quá hạn job thêm 1 giây rồi mới nộp | 409 `JOB_EXPIRED`; kết quả lưu là kết quả muộn, không dùng; lệnh dùng dự phòng |
| `fail` | Báo lỗi với lý do "Bộ tối ưu giả: chế độ báo lỗi." | Job FAILED; dự phòng chạy ngay ở chu kỳ kế của worker |

Cách chọn ô (tham lam, chỉ đọc `snapshot`): thử block theo thứ tự của snapshot, trong
block thử từng chồng (bay, row), đặt ở tier thấp nhất còn trống ngay trên container đang
có. Tôn trọng giới hạn tier, khu (block xuất không nhận hàng nhập), reefer và số ổ cắm,
DG và khu DG, ô đã có container hoặc đang giữ chỗ. Ô đã chọn cho container trước được
tính cộng dồn. Không tìm được ô thì bỏ container đó, MIS dùng dự phòng cho nó. Chất
lượng tối ưu không phải mục tiêu: đó là việc của bộ tối ưu thật.

Giới hạn: stub không biết ô đích của lệnh được phục vụ (dữ liệu nội bộ của MIS), nên
chuỗi đảo chuyển hiếm khi bị loại `MOVE_INTO_SERVED_TARGET`; khi đó MIS dựng chuỗi dự
phòng. Stub không xét VGM (HC-8).

## Tắt bộ tối ưu giả

Không chạy service này (mặc định) thì không ai nhận job: job hết hạn (5 giây với
SINGLE/RESHUFFLE, 120 giây với VESSEL_BATCH) và **MIS dùng luật dự phòng** cho mọi
luồng (gate-in, kế hoạch tàu, đảo chuyển), như Epic 5/6.

## Test

- `mis/optimization/tests/test_optimizer_stub.py`: chạy stub thật trên API thật qua
  Django test client cho từng chế độ, và khi tắt stub.
- `mis/optimization/tests/test_optimizer_stub_rules.py`: thuật toán chọn ô, transport,
  CLI.
