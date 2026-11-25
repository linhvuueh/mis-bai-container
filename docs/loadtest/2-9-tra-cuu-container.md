# Kiểm thử tải: tra cứu container (NFR-01, story 2.9)

NFR-01: tra cứu và lọc container có p95 thời gian phản hồi không quá 2 giây với 10 người dùng đồng thời. Script: `loadtest/tra-cuu-container.js`, chạy bằng `bash scripts/loadtest.sh` (xem README, mục "Kiểm thử tải").

## Lần chạy 25/11/2026

**Kết quả: ĐẠT.** k6 thoát mã 0, cả bốn threshold đạt.

| Chỉ số | p95 | p99 | Trung vị | Lớn nhất | Số request |
|---|---|---|---|---|---|
| Mọi request (gồm đăng nhập và lấy danh sách chuyến) | 56,8 ms | 302,2 ms | 28,4 ms | 632,6 ms | 1.154 |
| `GET /api/containers` (danh sách có lọc) | 55,6 ms | 179,7 ms | 34,1 ms | 211,2 ms | 562 |
| `GET /api/containers/{number}` (chi tiết) | 30,9 ms | 58,7 ms | 23,2 ms | 111,4 ms | 562 |

- Request lỗi: 0,00% (ngưỡng < 1%). Check: 2.258 đạt, 0 trượt.
- Threshold: `http_req_duration p(95)<2000` đạt; `http_req_failed rate<0.01` đạt; p95 riêng của danh sách và của chi tiết đều dưới 2000 ms.
- Thông lượng: 18,9 request/giây trong 61,1 giây.

## Cấu hình

- **Thời điểm:** 2026-11-25T00:14:37Z (UTC), trên nhánh `feat/2-9-tra-cuu-container` (gốc `bcc4d35`).
- **Tải:** k6 `grafana/k6:1.8.2`, executor `constant-vus`, 10 VU trong 60 giây. Mỗi VU đăng nhập một lần qua `/api/_allauth/browser/v1/auth/login` (cookie phiên + CSRF) bằng một trong ba tài khoản demo có quyền tra cứu (`misu` Điều độ/Quản trị, `mina` Quản lý, `miko` Cổng), rồi lặp: một lần gọi danh sách, một lần gọi chi tiết theo một số lấy từ danh sách (một nửa số lần ở dạng chữ thường có khoảng trắng), nghỉ 0,5–1,5 giây.
- **Bộ lọc danh sách** (chọn ngẫu nhiên đều): mặc định (lượt chưa đóng, mới nhất trước); `stage=IN_YARD` + một `vessel_visit_id`; `held=true`; `q` là mã chủ sở hữu hoặc 3–6 ký tự liền của một số đã thấy; `stage=DEPARTED` + `q`; `stage=IN_YARD&stage=EXPECTED&held=false` với `ordering` ngẫu nhiên và `offset` 0–200. `limit` mặc định 50.
- **Dữ liệu:** CSDL riêng `mis_loadtest` dựng bằng `seed_demo` quy mô 1.0 (`MIS_SEED_YARD_SCALE`): 1.000 container trong bãi, 2.700 lượt đã rời cảng (3.700 lượt), 9.100 sự kiện vị trí, 637 số container có từ hai lượt.
- **Máy chủ:** gunicorn 4 worker đồng bộ, settings local, cùng mạng compose `app_default` với k6, PostgreSQL 18.7 của compose. Settings local nặng hơn production, nên số đo nghiêng về phía bất lợi: `DEBUG=True` (ghi lại mọi câu SQL) và middleware `debug_toolbar` nằm trên đường đi của mọi request (`config/settings/local.py`; thanh công cụ không hiện vì IP của k6 không thuộc `INTERNAL_IPS`).
- **Request không phải poll:** k6 không gửi `X-MIS-Poll: 1`, nên mỗi request đo cũng đi qua bước gia hạn phiên như một lần người dùng thao tác.
- **Máy:** Docker Desktop trên WSL2 (kernel 6.18), 16 CPU, 16 GB RAM, Windows 11.

## Ghi chú

- Mỗi endpoint chạy một số câu SQL cố định, không phụ thuộc số lượt hay số sự kiện (test `django_assert_max_num_queries` trong `mis/reporting/tests/test_container_lookup_api.py`; với request poll là danh sách 9 câu, chi tiết 10 câu; request đo ở đây không phải poll nên có thêm câu của bước gia hạn phiên). Số câu cố định không có nghĩa thời gian cố định: kết quả trên chỉ khẳng định cho quy mô này (3.700 lượt).
- Lọc `q` khớp đoạn bất kỳ của số container (`LIKE '%…%'`) nên không dùng được index btree `containers_number_idx` và phải quét mọi lượt khớp các lọc khác: thời gian tăng tuyến tính theo số lượt. Index đó phục vụ tra theo đúng số (chi tiết). Ở 3.700 lượt quét bảng vẫn nhanh; dữ liệu lớn hơn nhiều thì cần index trigram (để sau).
- Đây là số đo trên máy dev, không phải môi trường production (Epic 10).
