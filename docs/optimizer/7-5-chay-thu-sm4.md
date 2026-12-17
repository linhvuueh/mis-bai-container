# Chạy thử MIS với bộ tối ưu MIP thật (SM-4, story 7.5)

SM-4: bộ tối ưu thật của nhóm nhận và nộp job qua API ngoài của MIS, mỗi loại job có ít nhất một job đúng hạn sinh gợi ý nguồn `MIP`, đề xuất vi phạm bị loại kèm mã, bãi không có container nằm sai ô. Chạy bằng `bash scripts/optimizer_trial.sh` (xem README, mục "Bộ tối ưu").

## Lần chạy 16/12/2026

**Kết quả: ĐẠT.** Cả ba loại job chạy thật qua HTTP, 59/59 job được trả lời đúng hạn (57 có kết quả, 2 báo không giải được). 126/132 ô bộ tối ưu được hỏi (95%) đã thành ô đích của lệnh. Không container nào nằm sai ô. Cuối lần chạy còn 2 xe lấy hàng phải chờ Điều độ xử lý (xem "Kiểm bãi").

| Loại job | Số job | Có kết quả | Ô được hỏi | MIS nhận lúc nộp | Ô dùng thật | Bị loại lúc nộp | Job dùng luật dự phòng |
|---|---|---|---|---|---|---|---|
| `SINGLE` (xe hạ hàng) | 38 | 38 | 38 | 38 | 38 | 0 | 0 |
| `RESHUFFLE` (đảo chuyển) | 20 | 18 | 34 | 28 | 28 | 3 | 3 |
| `VESSEL_BATCH` (dỡ tàu, 60 container) | 1 | 1 | 60 | 60 | 60 | 0 | 0 |
| **Tổng** | **59** | **57** | **132** | **126** | **126** | **3** | **3** |

Thời gian trả lời tính từ lúc MIS tạo job tới lúc có kết quả, gồm cả thời gian chờ bộ tối ưu hỏi job:

| Loại job | Trung vị | p95 | Lớn nhất | Hạn | Riêng phần giải, trung vị / lớn nhất |
|---|---|---|---|---|---|
| `SINGLE` | 0,36 giây | 0,58 giây | 0,59 giây | 5 giây | 7 / 48 ms |
| `RESHUFFLE` | 0,44 giây | 0,58 giây | 0,63 giây | 5 giây | 8 / 98 ms |
| `VESSEL_BATCH` | 13,7 giây | (một job) | 13,7 giây | 120 giây | 13,5 giây |

Với `SINGLE` và `RESHUFFLE`, phần lớn thời gian là chờ tới lượt hỏi job kế tiếp, không phải giải. p95 tính theo hạng gần nhất.

Ba job `RESHUFFLE` dùng luật dự phòng (6 ô):

- Hai job (3 ô): bộ tối ưu báo không giải được, vì phía trên container cần lấy đã có ô giữ chỗ của một chuỗi đảo khác.
- Một job (3 ô): bộ tối ưu nộp chuỗi 3 bước, trong đó một bước vào ô vừa có lệnh khác giữ. MIS loại cả chuỗi với mã `HC-1`. Ở một lần chạy khác, chuỗi của job này được nhận lúc nộp rồi bị thay lúc áp dụng: MIS kiểm ở cả hai thời điểm.

## Trước và sau khi sửa bộ tối ưu

Cùng kịch bản, cùng hạt giống ngẫu nhiên, mỗi lần chạy trên một CSDL mới. Bản gốc là code nhóm gửi, chạy 2 lần; bản sửa chạy 3 lần. Số ô dùng được giống hệt nhau giữa các lần của cùng một bản. Bảng lấy lần cuối của mỗi bản.

| | Bản gốc | Bản sửa |
|---|---|---|
| `SINGLE`: ô dùng / ô hỏi | 33/38 | 38/38 |
| `RESHUFFLE`: ô dùng / ô hỏi | 16/33 | 28/34 |
| `VESSEL_BATCH`: ô dùng / ô hỏi | 38/60 | 60/60 |
| **Tổng** | **87/131 (66%)** | **126/132 (95%)** |
| Chuỗi đảo bị loại vì `HC-1` | 6 | 1 |
| Job báo không giải được | 3 | 2 |
| Job trễ hạn | 0 | 0 |
| Container nằm sai ô | 0 | 0 |
| Ô giữ chỗ hỏng cuối lần chạy | 3 | 2 |
| Lệnh bị MIS tạm dừng | 8 | 6 |
| Xe lấy hàng phải chờ Điều độ | 3 | 2 |

Bản gốc cũng đạt tiêu chí SM-4 (mỗi loại job có ít nhất một đề xuất được dùng, bãi không có ô sai). Phần sửa làm tăng số đề xuất dùng được, không phải điều kiện để đạt.

Ba lỗi đã sửa trong bộ tối ưu:

1. **Coi ô nguồn của chuỗi đảo là trống khi Lái RTG chưa dời.** Lúc MIS nhận chuỗi, container vẫn nằm nguyên chỗ cũ; bộ tối ưu lại đề xuất container khác vào đúng ô đó. MIS loại với mã `HC-1`.
2. **Đòi khu có ổ cắm cho container lạnh rỗng.** Container lạnh rỗng không cần điện và MIS gửi `reefer = false`, nhưng bộ tối ưu suy từ loại hàng nên không tìm được ô: cả 5 xe hạ lạnh rỗng và 6 container lạnh rỗng của tàu không có đề xuất.
3. **Xếp chồng ngược thứ tự danh sách dỡ.** MIS giữ ô của kế hoạch tàu theo thứ tự danh sách. Bộ tối ưu đặt container đứng trước lên trên container đứng sau, nên lúc áp dụng chưa có gì đỡ (`HC-2`). Ở bản gốc, MIS nhận 54 ô nhưng chỉ dùng được 38.

Ở mọi lần chạy, kể cả với bản gốc, đề xuất sai đều bị MIS chặn trước khi thành lệnh.

Bản vá đầy đủ: `7-5-sua-bo-toi-uu.patch` (cùng thư mục), áp trong thư mục `mis_optimizer` bản gốc bằng `patch -p1`. Code bộ tối ưu không nằm trong repo này.

Phía MIS có một lỗi: settings local không chấp nhận tên máy `django` của mạng compose, nên bộ tối ưu chạy trong Docker (thật hay giả) bị từ chối mọi request. Đã thêm vào `ALLOWED_HOSTS`.

## Kiểm bãi

Sau mỗi bước, kịch bản kiểm 8 ràng buộc cứng trên toàn bãi.

| Sau bước | Ô đang dùng hoặc giữ chỗ | Container nằm sai | Ô giữ chỗ hỏng |
|---|---|---|---|
| Trước khi chạy | 1.000 | 0 | 0 |
| 1. 30 xe hạ hàng | 1.030 | 0 | 0 |
| 2. 10 xe lấy container bị đè, RTG chưa dời | 1.045 | 0 | 1 |
| 3. Tàu dỡ 60 container, thêm 8 xe vào lúc đang giải | 1.117 | 0 | 2 |
| 4. Duyệt kế hoạch, RTG làm hết lệnh, xe ra cổng | 1.084 | 0 | 2 |
| 5. Thêm 10 xe | 1.084 | 0 | 2 |

Hai "ô giữ chỗ hỏng" là chỗ đã giữ cho container chưa dời tới. Chúng xuất hiện khi bộ tối ưu báo không giải được và chuỗi dự phòng của MIS dời đúng container đang làm đế cho ô giữ chỗ của một chuỗi khác. MIS tự tạm dừng các lệnh liên quan (6 lệnh, thuộc 2 xe lấy hàng) để Điều độ xử lý, nên không container nào bị đặt vào chỗ không có đế. Hai xe đó chưa ra cổng trong lần chạy. Tình huống này do kịch bản cố ý dồn nhiều chuỗi đảo trong lúc RTG đứng yên.

## Chạy lại sau khi sửa MIS (17/12/2026)

Các mục trên giữ nguyên số liệu ngày 16/12. Sau đó MIS được sửa: phía trên container cần lấy có ô đã giữ cho chuỗi đảo của lệnh khác, hoặc cho xe hạ bãi, thì lệnh sau chờ và không dựng chuỗi đảo. Khi lệnh giữ ô làm xong hoặc nhả ô, bước quét định kỳ tự xin chuỗi mới cho lệnh lấy hàng, lệnh xếp tàu và lệnh dời đang chờ.

**Kết quả: ĐẠT.** Cùng kịch bản, cùng hạt giống và cùng bản sửa của bộ tối ưu, chạy 3 lần (09:10, 09:14 và 10:08). Số job và số ô giống hệt nhau giữa ba lần. Cột "Sau" lấy lần cuối, chạy trên bản code cuối cùng của nhánh `fix/chuoi-dao-du-phong` (hai lần đầu chạy trước vài chỉnh sửa sau review).

| | Trước (16/12) | Sau (17/12) |
|---|---|---|
| Lệnh bị MIS tạm dừng | 6 | 0 |
| Xe lấy hàng phải chờ Điều độ | 2 | 0 |
| Xe lấy hàng đã lấy được container | 18/20 | 20/20 |
| Ô giữ chỗ hỏng, ở mọi bước kiểm | 2 (nhiều nhất) | 0 |
| Container nằm sai ô | 0 | 0 |
| Job `RESHUFFLE` | 20 | 21 |
| `RESHUFFLE`: ô dùng / ô hỏi | 28/34 | 32/34 |
| Job `RESHUFFLE` dùng luật dự phòng | 3 | 0 |
| Tổng ô dùng / ô hỏi, cả ba loại job | 126/132 (95%) | 130/132 (98%) |

Nhật ký của cả lần chạy cuối không có lần tạm dừng lệnh nào, kể cả tạm dừng rồi gỡ.

Có một xe phải chờ ô: job `J-000036` (bộ tối ưu báo không giải được vì có ô giữ chỗ phía trên) không dựng chuỗi dự phòng như trước mà chờ lệnh `L-000041` của xe trước. Lệnh đó xong thì MIS xin job `J-000050`, bộ tối ưu trả chuỗi 3 bước, gồm cả container vừa đặt lên, và xe lấy hàng xong. Đây là job thứ 21. Hai ô không dùng trong bảng là hai ô của `J-000036`.

Hai job dùng luật dự phòng còn lại của lần trước (`J-000045`, `J-000046`) không lặp lại ở lần chạy này: bãi từ sau `J-000036` đã khác, nên hai lần chạy chỉ so được ở mức tổng, không so được từng job.

Cái giá của cách làm này là xe sau đứng chờ xe trước, có thể lâu hơn khi nhiều chuỗi cùng giữ ô trên một chồng. Kịch bản không đo thời gian chờ đó.

MIS chưa xử lý hai trường hợp gần giống, và lần chạy này không gặp:

- Ô phía trên giữ cho lệnh dỡ tàu hay lệnh dời do Điều độ tạo thì chuỗi đảo vẫn được dựng ngay, và lệnh giữ ô bị tạm dừng. Đây là chủ ý: chờ tàu có thể mất nhiều giờ, còn hai lệnh dời có thể chờ lẫn nhau.
- Container không bị đè nhưng có ô giữ chỗ ngay phía trên: tạo lệnh lấy container đó ra thì lệnh giữ ô vẫn bị tạm dừng.

Lần chạy này dùng nhánh `fix/chuoi-dao-du-phong`, cấu hình còn lại như mục dưới. Số liệu thô: `7-5-ket-qua-xe-sau-cho.json`, `7-5-log-xe-sau-cho.jsonl`.

Ngày 17/12/2026, nhánh `fix/lenh-bi-de-ket` thêm việc tự thử lại định kỳ cho lệnh bị đè (gồm cả lệnh dời); chạy lại cùng kịch bản lúc 11:11 trên bản code cuối của nhánh đó cho cùng số job và số ô như bảng trên.

## Cấu hình

- **Nhánh:** `feat/7-5-bo-toi-uu-that` (gốc `19394248`). Giờ chạy của hai lần trong bảng (giờ Việt Nam, 16/12/2026): bản gốc 20:24, bản sửa 20:27. Mỗi lần khoảng 70 giây, không kể dựng CSDL.
- **Dữ liệu:** CSDL riêng `mis_sm4` dựng bằng `seed_demo` quy mô 1.0, 1.000 container trong bãi.
- **Bộ tối ưu:** `MIS_optimizer_v2`, dịch vụ Docker `optimizer-mip`, Python 3.13.18, PuLP 2.9.0, highspy 1.16.1. `SINGLE` duyệt hết ô ứng viên (Model 2.2), `RESHUFFLE` giải MIP (Model 2.3), `VESSEL_BATCH` giải MIP hai bước (Model 2.1 và 2.2, chia 8 lô); 1 trong 60 container được xếp lại bằng tham lam của bộ tối ưu, vì bãi đổi trong lúc giải.
- **Máy chủ MIS:** gunicorn 4 worker, settings local, PostgreSQL 18 của compose. Docker Desktop trên WSL2, 16 CPU, 16 GB RAM, Windows 11.
- **Số liệu thô** (cùng thư mục): `7-5-ket-qua-ban-goc.json`, `7-5-ket-qua-ban-sua.json` (MIS ghi, từng job một); `7-5-log-ban-goc.jsonl`, `7-5-log-ban-sua.jsonl` (bộ tối ưu ghi, có thời gian giải).

## Giới hạn của lần thử

- Giao dịch, xe và Lái RTG do kịch bản giả lập, gọi đúng các hàm nghiệp vụ của MIS. Chỉ phần MIS và bộ tối ưu trao đổi job là qua HTTP thật.
- Chỉ có một job `VESSEL_BATCH` mỗi lần chạy, và các lần chạy dùng cùng một kịch bản. Số liệu cho thấy ba lỗi đã hết, chưa đủ để làm thống kê về hiệu năng.
- Lần thử đo việc MIS có dùng được đề xuất hay không, **không** so chất lượng xếp bãi (số lần đảo chuyển, quãng đường RTG) giữa MIP và luật dự phòng.
- Đây là số đo trên máy dev, không phải môi trường production.
