# MIS Quản lý và Điều phối Bãi Container – TCTT

Repo code của MIS: backend Django + Django Ninja (sinh từ cookiecutter-django), SPA React trong `frontend/`, CSDL PostgreSQL 18. Mọi thứ chạy local bằng Docker Compose.

## Cần có

- Docker Desktop (Windows dùng backend WSL2). Không cần cài Python hay Node trên máy: lệnh `uv`, `python`, `npm`, `npx` đều chạy trong container.
- Windows: nếu lệnh `docker` báo không tìm thấy hoặc lỗi `docker-credential-desktop`, thêm `C:\Program Files\Docker\Docker\resources\bin` vào PATH của terminal.

## Chạy lần đầu

1. Chép file env mẫu rồi sửa giá trị giả (file thật đã nằm trong `.gitignore`, không commit). `cp -n` không ghi đè file đã có:

   ```bash
   cp -n .envs/.local/.django.example .envs/.local/.django
   cp -n .envs/.local/.postgres.example .envs/.local/.postgres
   ```

   - `DJANGO_SECRET_KEY`: một chuỗi ngẫu nhiên dài.
   - `POSTGRES_USER`, `POSTGRES_PASSWORD`: tên đăng nhập và mật khẩu tùy chọn cho CSDL local.
   - `MIS_ROOT_USERNAME`, `MIS_ROOT_PASSWORD`: tên đăng nhập và mật khẩu của tài khoản Điều độ/Quản trị gốc (xem mục "Tài khoản gốc" bên dưới). Giá trị trong file mẫu chỉ dùng local.
   - `MIS_E2E_PASSWORD`: mật khẩu của các tài khoản test e2e (xem mục "Lệnh thường dùng"). Chỉ dùng local.
   - `MIS_DEMO_PASSWORD`: mật khẩu chung của 5 tài khoản demo (xem mục "Dữ liệu demo"), ít nhất `PASSWORD_MIN_LENGTH` = 10 ký tự. Chỉ cần khi chạy `seed_demo`. Thêm biến này khi stack đang chạy thì chạy `dc up -d django` để container nhận biến mới.

   Thiếu một trong hai file thì `docker compose` dừng ngay và báo thiếu file.

   `POSTGRES_*` chỉ có hiệu lực khi volume postgres được tạo lần đầu. Muốn đổi sau đó thì chạy `docker compose -f docker-compose.local.yml down -v` (xóa luôn dữ liệu CSDL local) rồi `up` lại; chỉ sửa file thì django sẽ báo `password authentication failed`.

2. Chạy cả hệ thống bằng một lệnh:

   ```bash
   docker compose -f docker-compose.local.yml up --build
   ```

   Lệnh này dựng năm dịch vụ:

   | Dịch vụ | Địa chỉ | Ghi chú |
   |---|---|---|
   | `frontend` | <http://localhost:5173> | Vite dev server; proxy `/api` tới `django` |
   | `django` | <http://localhost:8000> | API nội bộ tại `/api/`, admin tại `/admin/` |
   | `worker-tasks` | (không mở cổng) | Việc nền (import, xuất file), heartbeat cho `GET /api/health`, dọn dữ liệu hết hạn |
   | `worker-realtime` | (không mở cổng) | Mỗi giây: đánh dấu job tối ưu quá hạn, tính sẵn gợi ý dự phòng, áp dụng job đã xong; heartbeat cho `GET /api/health` |
   | `postgres` | (chỉ trong mạng compose) | PostgreSQL 18 |

   `frontend` chỉ chạy `npm ci` khi `package-lock.json` khác lần cài thành công trước (lần đầu mất khoảng một phút); các lần sau khởi động Vite ngay. `django` tự chạy `migrate`, `createcachetable` và `ensure_root_admin` mỗi lần khởi động.

   `worker-tasks` (`python manage.py worker_tasks`, cùng image với `django`) chờ `django` migrate xong rồi mới chạy, không tự migrate. Nó nạp code một lần lúc khởi động: sửa handler việc nền thì chạy `docker compose -f docker-compose.local.yml restart worker-tasks`. `GET /api/health` (công khai) báo tuổi heartbeat của từng worker: 200 khi mọi worker còn ghi heartbeat trong 60 giây gần nhất, 503 (`stale: true`) khi chưa. `django`, `worker-tasks` và `worker-realtime` tự bật lại khi tiến trình chết (`restart: unless-stopped`); `docker compose stop worker-tasks` thì worker chờ việc đang chạy tối đa 1 phút rồi mới dừng; việc dài hơn bị buộc dừng và được xếp lại khi lease hết hạn; `docker compose stop worker-realtime` thì worker chạy xong vòng đang chạy (tối đa 1 phút) rồi mới dừng, job đang áp dụng dở bị buộc dừng thì rollback và được áp dụng lại khi quyền áp dụng hết hạn. `worker-realtime` (`python manage.py worker_realtime`, story 5.2 phần B) chờ migrate như vậy, chạy script qua đường dẫn mount (không cần dựng lại image), cũng nạp code một lần: sửa code áp dụng job thì `dc restart worker-realtime`.

3. Mở <http://localhost:5173>: trang gốc chuyển tới màn đăng nhập (`/dang-nhap`). Đăng nhập lần đầu bằng tài khoản gốc thì sang bước "Đặt mật khẩu mới" (`/dang-nhap/mat-khau-moi`); lưu xong thì vào màn đầu của vai trò (tài khoản gốc là Điều độ/Quản trị: `/bai`, top bar có nút Sáng/Tối và menu tài khoản có "Đăng xuất").

Viết tắt dùng bên dưới: `dc` = `docker compose -f docker-compose.local.yml`.

## Tài khoản gốc

Hệ thống không cho tự đăng ký. Tài khoản đầu tiên là tài khoản Điều độ/Quản trị gốc, tạo từ hai biến trong `.envs/.local/.django`:

```bash
MIS_ROOT_USERNAME=quantri
MIS_ROOT_PASSWORD=<mật khẩu tạm, chỉ dùng local>
```

- Mỗi lần container `django` khởi động, `python manage.py ensure_root_admin` tạo tài khoản này nếu CSDL chưa có Điều độ/Quản trị nào. Log ghi `Đã tạo tài khoản gốc '…'`; các lần sau ghi `Đã có tài khoản Điều độ/Quản trị, không tạo tài khoản gốc.`
- Đã có tài khoản thì đổi biến cũng không tạo thêm và không đổi mật khẩu. Muốn tạo lại từ đầu: `dc down -v` (xóa cả dữ liệu CSDL local) rồi `dc up -d`.
- Thiếu một trong hai biến thì lệnh báo `Thiếu biến môi trường <tên biến>`, container `django` dừng lại (xem `dc logs django`).
- Tài khoản gốc mang cờ phải đổi mật khẩu: đăng nhập lần đầu thì sang bước "Đặt mật khẩu mới" (ít nhất `PASSWORD_MIN_LENGTH` = 10 ký tự, khác mật khẩu tạm). Khi cờ còn bật, máy chủ chỉ cho gọi: `POST /api/password/initial` (bước này), `GET /api/me`, `GET /api/meta`, `GET /api/health`, `GET /api/session`, `POST /api/session/extend`, và của allauth `GET`/`DELETE …/auth/session` (xem phiên, đăng xuất), `POST …/auth/login`. Mọi API khác dưới `/api/` trả 403 `PASSWORD_CHANGE_REQUIRED`. Lưu xong thì `MIS_ROOT_PASSWORD` không đăng nhập được nữa; muốn trả lại mật khẩu trong env thì `dc down -v` rồi `dc up -d` (xóa cả dữ liệu CSDL local).
- Đăng nhập sai 5 lần trong 5 phút thì tên đăng nhập đó bị khóa tạm (cả khi nhập đúng mật khẩu), hết khóa sau tối đa 5 phút; 10 lần sai mỗi phút từ cùng một IP cũng bị chặn 1 phút. Sau proxy, đặt `ALLAUTH_TRUSTED_PROXY_COUNT` bằng số proxy tin cậy để đếm theo IP thật; stack production trên laptop lấy IP thật từ header `CF-Connecting-IP` (`ALLAUTH_TRUSTED_CLIENT_IP_HEADER`, mục "Production trên laptop").
- Sửa `compose/local/django/start` hoặc `start-worker-tasks` thì phải dựng lại image: `dc up -d --build django worker-tasks`.
- Quên mật khẩu và không còn Điều độ/Quản trị nào đăng nhập được: xem mục "Đặt lại mật khẩu khẩn cấp".

## Dữ liệu demo

`python manage.py seed_demo` sinh dữ liệu mẫu để demo. Lệnh chỉ chạy tay, không chạy khi container khởi động. Bản hiện tại tạo 5 tài khoản demo, mỗi vai trò một, cùng mật khẩu `MIS_DEMO_PASSWORD` và không phải đổi mật khẩu ở lần đăng nhập đầu:

| Tên đăng nhập | Tên hiển thị | Vai trò | Màn đầu |
|---|---|---|---|
| `milu` | Milu | Khách hàng | Giao dịch (`/giao-dich`) |
| `miko` | Miko | Cổng | G1 · Chờ duyệt (`/cho-duyet`) |
| `milo` | Milo | Lái RTG | Cabin RTG (`/cabin`) |
| `misu` | Misu | Điều độ/Quản trị | Tổng quan bãi (`/bai`) |
| `mina` | Mina | Quản lý | Tổng quan bãi (`/bai`; Báo cáo `/bao-cao` là mục menu thứ hai, tới khi có S1) |

- `milu` thuộc doanh nghiệp "Milu" (mã số thuế `0000000001`, người liên hệ "Nguyễn Thị Mai", số điện thoại `0900000001`). Tài khoản Khách hàng lấy tên doanh nghiệp làm tên hiển thị (luật của màn Tài khoản).
- Tên doanh nghiệp, người liên hệ, tài xế và hãng tàu của dữ liệu mẫu không mang chữ "(giả lập)" (quyết định của tác giả, 14/12/2026). Dữ liệu mẫu nhận ra qua lý do "Dữ liệu mẫu" của bản ghi nhật ký `USER_CREATE` mỗi tài khoản (tác nhân "Hệ thống"), mã số thuế `0000000001`, và với lịch sử giả lập thì qua cờ `simulated` (báo cáo đánh dấu khoảng giả lập). Bảng không có cột riêng cho việc này.
- Chỉ chạy khi CSDL rỗng: chưa có tài khoản nào ngoài tài khoản gốc (Điều độ/Quản trị tạo đầu tiên) và chưa có doanh nghiệp nào; nhật ký kiểm toán không được xét. Có dữ liệu khác (kể cả tài khoản e2e, hoặc chạy lần hai) thì lệnh in đã có gì, trả mã khác 0 và không ghi gì. Vì vậy CSDL local đang dùng hằng ngày sẽ bị từ chối; demo chạy trên CSDL mới (cách dựng ở dưới).
- CSDL chưa có Điều độ/Quản trị nào (chưa chạy `ensure_root_admin`) thì lệnh tạo tài khoản gốc trước, từ `MIS_ROOT_USERNAME`, `MIS_ROOT_PASSWORD`, trong cùng transaction; thiếu biến thì báo lỗi nêu tên biến và không ghi gì. Nhờ vậy `misu` không thành Điều độ/Quản trị duy nhất (khi đó `ensure_root_admin` sẽ không bao giờ tạo tài khoản gốc).
- Chỉ chạy khi `DEBUG=True` (local), vì tài khoản demo dùng chung một mật khẩu và không phải đổi mật khẩu. Ở môi trường khác (vd. một máy demo chạy settings production) phải thêm cờ `--allow-non-local`; chỉ dùng cờ này cho CSDL demo.
- Thiếu `MIS_DEMO_PASSWORD` hoặc ngắn hơn `PASSWORD_MIN_LENGTH` thì báo lỗi nêu tên biến và không ghi gì. Mọi thứ ghi trong một transaction: lỗi giữa chừng thì không còn tài khoản demo nào. `MIS_ROOT_USERNAME` trùng một tên demo (vd. `misu`) thì lệnh nêu tên đó và bảo đổi `MIS_ROOT_USERNAME`, vì tên tài khoản demo cố định.
- Chạy e2e (`bash scripts/check.sh e2e` hay `reset_e2e_accounts`) trên CSDL demo sẽ thêm 6 tài khoản e2e vào đó; muốn CSDL demo sạch thì dựng lại.
- Epic 2 trở đi thêm dữ liệu mẫu của module mình (bãi, container…): đặt một `SeedPart` trong module đó (xem `mis/identity/seed.py`) rồi thêm đường dẫn vào cuối `MIS_SEED_PARTS` trong `config/settings/base.py`.

Từ story 2.6 lệnh tạo thêm **bãi mẫu** (`mis/operations/seed.py`, kế hoạch thuần ở `mis/operations/rules/seed_plan.py`, seed cố định 42), ghi qua đúng các hàm lõi của bãi, thiết bị, chuyến, container (`place`/`move`/`remove` với `cause = SEED`, đủ 8 HC):

- 24 block mặc định; 7 STS QC15–QC21; 20 RTG RTG-01–RTG-20 (RTG-01–RTG-12 mỗi chiếc phụ trách 2 block, RTG-20 đang bảo trì); 6 chuyến giả lập "MIS …" (một chuyến đã đi, một chuyến còn 4 giờ tới cut-off, một chuyến đã qua cut-off chưa tới ETB, ba chuyến sau).
- 1.000 container trong bãi, dồn vào F1, F2, F5 (xuất), F7 (nhập), F11 (rỗng, có reefer rỗng), F10 (DG xuất), H11, H12 (reefer), vài container lẻ ở block khác cùng khu; mỗi block dồn có một dải bay lấp 80–95%. Khoảng 12% chưa thông quan. Số container mã chủ sở hữu TCX, MIN, VNL, hãng "TCX"….
- Lịch sử 2.700 lượt đã rời cảng (đặt, dời, nhấc; hàng xuất lên tàu, hàng nhập và rỗng ra cổng), một phần số container có nhiều lượt: 9.100 sự kiện vị trí + 2.700 lượt DEPARTED. Mọi bản ghi mang thời điểm lúc chạy lệnh.
- Bãi đã có block, thiết bị, chuyến hay container thì lệnh từ chối như phần tài khoản. Quy mô đặt ở `MIS_SEED_YARD_SCALE` (1.0; settings test đặt 0.01). Với bố cục mặc định 6 × 38 × 4 (từ 19/12/2026), quy mô tối đa khoảng 1.25: từ 1.3 block dồn hết bay và lệnh báo lỗi, ví dụ "Block F2 không đủ bay cho 169 container mẫu.", không ghi gì.

Từ story 5.1 lệnh tạo thêm **8 làn cổng** `IN-1`…`IN-4` (làn vào) và `OUT-1`…`OUT-4` (làn ra) `[GIẢ ĐỊNH]` (`mis/catalog/seed.py`), mỗi làn một nhật ký `LANE_CREATE` (tác nhân "Hệ thống"), sau bãi mẫu và trước giao dịch cổng mẫu. v1 không có API sửa làn. Làn là dữ liệu nền, không phải dữ liệu mẫu: CSDL đã có làn (do `seed_lanes` hay e2e tạo) không làm `seed_demo` từ chối, lệnh chỉ tạo làn còn thiếu và in `Đã tạo Làn cổng: 8 làn (IN-1, …, OUT-4).` (đã đủ thì `0 làn (đã có đủ 8 làn)`). CSDL không chạy `seed_demo` (CSDL dev, e2e) thì tạo làn bằng `dc exec django python manage.py seed_lanes`.

Bãi mẫu chưa có: claim `RESERVED`, lệnh, Alert; giai đoạn container chỉ có `IN_YARD` và `DEPARTED`. Bản ghi lịch sử mang thời điểm lúc chạy lệnh, nên thời gian lưu bãi của lượt lịch sử là 0 và hàng xuất lịch sử trỏ tới chuyến đã đi. Ở quy mô 1.0 lệnh chạy khoảng 75 giây và không in gì cho tới khi xong.

Dựng một CSDL demo mới. Các bước này xóa CSDL local đang dùng, nên sao lưu trước; muốn quay lại dữ liệu cũ thì `bash scripts/restore.sh <tên file vừa sao lưu>`:

```bash
bash scripts/backup.sh          # giữ lại dữ liệu đang có, ghi lại tên file in ra
dc stop django worker-tasks
# Xóa rồi tạo lại CSDL đang dùng (rỗng); kết nối như các script sao lưu
dc exec postgres sh -c 'export PGPASSWORD="$POSTGRES_PASSWORD"; dropdb --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" --username="$POSTGRES_USER" "$POSTGRES_DB" && createdb --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" --username="$POSTGRES_USER" --owner="$POSTGRES_USER" "$POSTGRES_DB"'
# /start chạy migrate, createcachetable, ensure_root_admin (tạo tài khoản gốc);
# worker-tasks chờ migrate xong rồi mới chạy
dc up -d django worker-tasks
# Đợi dc logs django có dòng "Đã tạo tài khoản gốc" và dòng của runserver_plus, rồi:
dc exec django python manage.py seed_demo
```

Lệnh `seed_demo` in `Đã tạo Tài khoản demo: milu (Khách hàng), miko (Cổng), milo (Lái RTG), misu (Điều độ/Quản trị), mina (Quản lý).` rồi `Đã tạo Bãi mẫu: 24 block, 7 STS (QC15 đến QC21), 20 RTG (12 chiếc phụ trách block, RTG-20 đang bảo trì), 6 chuyến tàu giả lập, 1.000 container trong bãi, 2.700 lượt đã rời cảng, 9.100 sự kiện vị trí, 637 số container có từ hai lượt trở lên.` Đăng nhập `misu` bằng `MIS_DEMO_PASSWORD` thì vào thẳng Tổng quan bãi; màn Quản trị → Tài khoản có 5 tài khoản demo và tài khoản gốc (còn "Chờ đổi mật khẩu"). Đã chạy thử ngày 23/11/2026 trên một CSDL tạm (migrate, `ensure_root_admin`, `seed_demo`): cả 5 tài khoản demo đăng nhập được qua API, `GET /api/me` trả đúng vai trò, `must_change_password` là `false`.

### Lịch sử giả lập (`seed_demo --history`)

`seed_demo --history [N]` (story 8.7b) chạy `seed_demo` rồi cho cảng vận hành giả lập N ngày (mặc định 28, từ 1 đến 90) để báo cáo có số liệu. Lệnh dời đồng hồ về 00:00 giờ Việt Nam của (hôm nay − N) (`clock.simulation`, story 8.7a), chạy `seed_demo` ở mốc đó rồi tiến từng giờ, và dừng trước giờ thật − 1 giờ. Mỗi bước giờ lệnh làm như sau:

- phân công ca cho mọi RTG nhận lệnh được, bằng các tài khoản Lái RTG giả lập `gialap-rtg-NN`. Các tài khoản này không có mật khẩu dùng được (không đăng nhập), và tên được in ra cuối lệnh;
- xe giao hàng xuất (EXPORT_DROP) đi đủ luồng: đăng ký, duyệt, vào cổng có ảnh, RTG hạ, ra cổng, thông quan;
- xe lấy hàng nhập: thông quan qua `update_container_facts`, có lệnh đảo chuyển khi container bị đè;
- tàu dỡ, xếp: 2 ngày một chuyến tàu mới, tàu cập cảng thì nạp kế hoạch, duyệt, làm hết lệnh. Lệnh xếp chỉ lấy container đã thông quan và có VGM.

Job tối ưu được một vòng `worker-realtime` chạy ngay trong tiến trình áp dụng (`history:1`). Máy tối ưu không chạy thì job hết hạn và dùng gợi ý dự phòng. Bước nào lỗi là lệnh dừng. Mọi bản ghi tạo trong lúc chạy mang cờ `simulated`. Lần chạy được ghi một `SimulationRun`, và báo cáo dùng nó để đánh dấu khoảng có dữ liệu giả lập (`reporting.services.simulated_overlap`, `kpi_report().simulated`). Thứ tự luồng cấu hình ở `MIS_HISTORY_FLOWS` (`config/settings/base.py`).

```bash
dc stop worker-realtime worker-tasks     # bắt buộc: hai worker này không được chạy song song
dc exec django python manage.py seed_demo --history            # 28 ngày, quy mô 1
dc exec django python manage.py seed_demo --history 7 --history-scale 0.5
dc up -d worker-realtime worker-tasks
```

Cần lưu ý mấy điều sau:

- **Chỉ chạy trên CSDL mới**, giống `seed_demo`, và CSDL chưa từng nạp lịch sử (bảng `SimulationRun` rỗng). N hoặc `--history-scale` sai (N ngoài 1..90, quy mô ≤ 0) thì lệnh từ chối và không ghi gì.
- **Dừng `worker-realtime` và `worker-tasks` trước khi chạy.** Worker thật chạy theo giờ thật và sẽ đụng vào job, việc nền mang giờ giả lập.
- Lỗi giữa chừng (cả khi bấm Ctrl+C) thì lệnh báo luồng và giờ mô phỏng lúc dừng, in `CSDL đã có một phần lịch sử giả lập; tạo lại CSDL rồi chạy lại` và thoát mã khác 0. Không có cách chạy tiếp: tạo lại CSDL theo các bước ở trên rồi chạy lại. Xóa cả kho file riêng, vì ảnh cổng của xe giả lập nằm ở đó và CSDL mới không còn trỏ tới chúng: `dc run --rm --no-deps django sh -c 'rm -rf /private_files/*'` (volume `mis_local_private_files`).
- Lịch sử giả lập mang thời điểm trong quá khứ. Việc dọn dữ liệu theo hạn lưu giữ coi nó là dữ liệu cũ, và như vậy là hợp lý.
- `--history-scale` (số thực > 0, tối đa 5, mặc định 1) nhân số xe mỗi ngày và số container dỡ mỗi chuyến. Ở quy mô 1, 28 ngày cho ít nhất 10.000 sự kiện vị trí, 1.000 sự kiện do lệnh và 500 lượt xe đã ra cổng, và số container trong bãi lúc kết thúc lệch không quá ±15% so với lúc bắt đầu. Chạy thử ngày 07/12/2026 (trong pytest, CSDL test) mất khoảng 9 phút, cho ra 11.784 sự kiện vị trí, 2.684 sự kiện do lệnh, 679 lượt xe ra cổng, 14 chuyến tàu cập cảng, 336 lần đảo chuyển, bãi 1.000 → 1.021 container.
- Ảnh cổng của xe giả lập là file JPEG thật trong kho file riêng.
- Hết mỗi ngày mô phỏng lệnh in một dòng tiến độ `Xong ngày mô phỏng dd/mm/yyyy: …` kèm số việc của ngày đó. Bước giờ cuối dừng sớm hơn giờ thật − 1 giờ một khoảng dự trữ (1 giờ mô phỏng) để việc đang dở và bước kết thúc không chạm mốc đó.

## Xuất báo cáo Excel/PDF

Nút "Xuất Excel" và "Xuất PDF" của màn Báo cáo KPI (S2, story 8.3 phần B) xếp một việc nền `REPORT_EXPORT`. `worker-tasks` chạy việc này: gọi đúng các hàm của màn S2 (`reporting.services.kpi_report_page`, `report_events`), ghi file vào kho file riêng dưới `task-files/reports/<id việc>.xlsx|pdf`, và màn tự tải file qua `GET /api/reports/exports/{id}/file` khi xong.

- **Sửa code việc nền (handler, `mis/reporting/export.py`, `rules/export.py`) thì phải `dc restart worker-tasks`**: worker nạp code một lần lúc khởi động, nên chưa restart thì vẫn chạy code cũ.
- Thêm hay đổi thư viện Python (vd. `fpdf2` của story này) thì phải dựng lại image: `dc build django`, rồi `dc up -d django worker-tasks` (image dùng chung). Chưa dựng lại thì việc xuất PDF thất bại vì thiếu thư viện.
- File xuất bị `worker-tasks` xóa sau `MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS` ngày (mặc định 7); khi đó màn báo file đã hết hạn và cần xuất lại.
- Nhật ký tác nghiệp trong file tối đa `MIS_REPORT_EXPORT_MAX_EVENTS` dòng (mặc định 20.000; quá thì file ghi "đã cắt ở N dòng"); PDF chỉ in `MIS_REPORT_PDF_MAX_EVENTS` dòng đầu (mặc định 500), đủ dòng thì xem file Excel.
- PDF dùng font DejaVu Sans đóng gói trong `mis/reporting/fonts/` (nguồn và giấy phép ở README của thư mục đó).

### Xuất CSV cho AI

Nút "Xuất CSV cho AI" trên S2 (story 8.5 phần B, FR-21) xuất dữ liệu lịch sử container theo bộ lọc đang chọn cho thành viên làm AI.

- **Quyền:** chỉ Điều độ/Quản trị (`start_ai_history_export`, `POST /api/reports/ai-exports`, bắt buộc `Idempotency-Key`). Quản lý không thấy nút; gọi thẳng thì nhận 403, gửi `format=AI_CSV` vào `POST /api/reports/exports` thì nhận 422.
- **Cùng nguồn với API ngoài:** cùng việc nền `REPORT_EXPORT` (định dạng `AI_CSV`), handler lặp đúng hàm `reporting.services.ai_container_visits` và tuần tự hóa bằng đúng schema `AiContainerVisitOut` của `GET /api/ext/v1/ai/container-visits`, nên CSV và JSON là cùng dữ liệu, cùng thứ tự (có test). Trạng thái, tải file (`du-lieu-ai_<từ>_<đến>.csv`), audit `REPORT_EXPORT_DOWNLOAD` và dọn file như Excel/PDF.
- **Định dạng:** UTF-8 có BOM, phân cách `,`, xuống dòng CRLF, dòng đầu là tên cột. Mỗi dòng là một đoạn vị trí; các cột của lượt lặp lại trên mọi dòng của lượt đó, lượt không có đoạn nào vẫn có một dòng với cột vị trí để trống. Ô trống là null; bool là `true`/`false`; giờ ISO-8601 UTC như JSON. Chống chèn công thức, không mất thông tin: ô chữ bắt đầu bằng một trong các ký tự `=`, `+`, `-`, `@`, tab (`\t`), CR (`\r`) hoặc `'` được thêm đúng một dấu `'` ở đầu. Bên đọc (vd. pandas) bỏ đúng một dấu `'` đầu ở mọi ô bắt đầu bằng `'` là ra giá trị gốc, khớp JSON của API ngoài.
- **Cột:** `visit_id, container_number, category, direction, vgm_kg, vessel_visit, vessel_visit_id, pod, yard_in_at, yard_out_at, exit, dwell_hours, simulated`, rồi `position_index` (từ 0), `slot, position_from, position_to, cause, suggestion_source, fallback_version`.
- **Trần:** tối đa `MIS_AI_EXPORT_MAX_VISITS` lượt (mặc định 20.000, giá trị < 1 coi là 1). Quá trần thì file dừng ở số lượt đó, trạng thái việc có `truncated` và màn báo "đã cắt"; thu hẹp khoảng lọc để lấy đủ. Không có lượt nào thì việc báo "Không có dữ liệu".

## AI đọc biển số ở cổng

Khi xác nhận xe vào cổng hay ra cổng, MIS tự tìm và đọc biển số trên ảnh của lượt rồi so với biển số GATE đã nhập (`mis/gate/plate_reader.py`, `mis/gate/rules/plates.py`). Mô hình nằm trong repo và chạy ngay trên máy chủ, ảnh không gửi đi đâu; nguồn và giấy phép ở `mis/gate/plate_models/README.md`.

- Không ảnh nào có biển số, hoặc đọc ra biển khác: 409 `PLATE_NOT_VERIFIED`. GATE chụp lại, hoặc bấm "Vẫn cho qua" và chọn lý do; lý do vào nhật ký của lần xác nhận.
- Bộ đọc hỏng hoặc đọc quá lâu: không chặn cổng, nhật ký ghi "Biển số trong ảnh: Không kiểm được".
- Tắt hẳn: đặt `MIS_GATE_PLATE_CHECK_ENABLED=False` trong file env của django rồi tạo lại container (`dc up -d django`). Mặc định là bật.

## Cửa sổ ổn định và giới hạn transaction

Story 8.6 phần A (AD-10, AD-11; `mis/common/settle.py`, luật thuần ở `mis/common/rules/settle.py`). Replay cho Unity chỉ trả khoảng `[từ, đến)` đã ổn định, tức mọi transaction có thể ghi sự kiện mang `occurred_at < đến` đều đã kết thúc, nên gọi lại luôn ra cùng kết quả.

**Cần PostgreSQL ≥ 17** (repo dùng 18): mọi kết nối đặt `transaction_timeout`, bản cũ hơn từ chối kết nối vì không biết tham số này.

Sáu setting (đọc từ biến môi trường cùng tên, trong `config/settings/base.py`):

- `MIS_UNDO_WINDOW_SECONDS` (mặc định 300): cửa sổ hoàn tác của server (AD-11): `POST /api/work-orders/{id}/undo` (story 4.11) từ chối 409 `UNDO_NOT_ALLOWED` khi lần Hoàn thành cũ hơn số này; `POST /api/truck-visits/{code}/undo` (story 5.11) cũng vậy khi lần vào cổng cũ hơn số này. Mọi cửa sổ hoàn tác trên giao diện phải nhỏ hơn số này.
- `MIS_CABIN_UNDO_SECONDS` (mặc định 5): nút "Hoàn tác" ở cabin hiện chừng này giây sau khi "Hoàn thành" thành công (UX-DR36); `GET /api/meta` trả là `cabin_undo_seconds`.
- `MIS_GATE_UNDO_SECONDS` (mặc định 5): nút "Hoàn tác" ở G3 hiện chừng này giây sau khi gate-in thành công (story 5.11, UX-DR36); `GET /api/meta` trả là `gate_undo_seconds`.
- `MIS_TRANSACTION_TIMEOUT_MS` (mặc định 60000): `transaction_timeout` của PostgreSQL, đặt cho mọi kết nối qua `DATABASES["default"]["OPTIONS"]["options"]` (`merge_pg_options`, gộp với `options` có sẵn trong `DATABASE_URL`). Transaction (kể cả một câu lệnh lẻ) chạy quá giới hạn thì PostgreSQL ngắt cả phiên; request web nhận lỗi 500, lần sau Django mở kết nối mới. `worker-tasks` bỏ kết nối hỏng trước và sau mỗi task, và lỗi CSDL ở các bước của vòng thì bỏ kết nối rồi thử lại thay vì dừng.
- `MIS_LONG_TRANSACTION_TIMEOUT_MS` (mặc định 3.600.000 = 1 giờ): giới hạn của các đường chạy dài trong bảng dưới. Vẫn hữu hạn, để một lần xuất kẹt không chặn mãi hàng đợi tuần tự của `worker-tasks` (thread nhịp vẫn gia hạn lease) và `migrate` chờ khóa không chờ mãi. Giới hạn tính theo từng transaction, không theo cả lệnh.
- `MIS_SETTLE_WINDOW_SECONDS` (mặc định 600): `đến` muộn hơn `settled_until()` = giờ hiện tại − số này thì bị từ chối.

**Ràng buộc** (kiểm trong `ReportingConfig.ready()`, không truy vấn CSDL):

- `MIS_SETTLE_WINDOW_SECONDS ≥ MIS_UNDO_WINDOW_SECONDS + MIS_TRANSACTION_TIMEOUT_MS / 1000` (làm tròn lên giây) `+ 60` giây dự trữ cho lệch giờ giữa máy ứng dụng và CSDL và độ trễ commit (`SETTLE_MARGIN_SECONDS`). Mặc định: 600 ≥ 300 + 60 + 60.
- Cả sáu là số nguyên dương. Bốn cửa sổ (hoàn tác server, hoàn tác cabin, hoàn tác G3, settle) tối đa 366 ngày; hai timeout tối đa 2.147.483.647 mili giây (số nguyên của PostgreSQL).
- `MIS_LONG_TRANSACTION_TIMEOUT_MS ≥ MIS_TRANSACTION_TIMEOUT_MS`.
- `MIS_CABIN_UNDO_SECONDS < MIS_UNDO_WINDOW_SECONDS` và `MIS_GATE_UNDO_SECONDS < MIS_UNDO_WINDOW_SECONDS`.

Vi phạm thì django và hai worker dừng lúc khởi động bằng `ImproperlyConfigured`, câu báo nêu đủ sáu giá trị. Biến môi trường không phải số nguyên (vd. `MIS_TRANSACTION_TIMEOUT_MS=abc`) thì dừng sớm hơn, lúc nạp settings, bằng `ValueError` của `env.int`. Đổi `MIS_TRANSACTION_TIMEOUT_MS` thì phải tạo lại django và hai worker (`dc up -d --force-recreate django worker-tasks worker-realtime`), vì giá trị nằm trong cấu hình kết nối.

**Chỗ dùng giới hạn dài** (`settle.long_transaction_timeout()`: đặt `transaction_timeout = MIS_LONG_TRANSACTION_TIMEOUT_MS` ở mức phiên trên kết nối của đường đó, trả lại giá trị cũ khi xong; gọi trong một transaction đang mở thì `RuntimeError`, vì đổi giới hạn giữa transaction làm PostgreSQL bật lại bộ đếm). Không đường request web nào dùng.

| Đường | Lý do |
|---|---|
| `seed_demo` (dữ liệu mẫu), `mis/common/management/commands/seed_demo.py` | Cả bãi mẫu là một transaction, có thể vượt giới hạn thường ở quy mô 1; chỉ chạy trên CSDL mới. |
| `seed_demo --history`, `mis/common/history.py` `run_history` | Dữ liệu mẫu và các bước lớn của luồng có thể vượt giới hạn thường; transaction bị ngắt làm hỏng cả lần nạp. Sự kiện mang giờ mô phỏng (quá khứ), nên replay một khoảng quá khứ trong lúc đang nạp **không** được cửa sổ ổn định bảo vệ; phần B từ chối replay khi đang có lần nạp. |
| `migrate`, `mis/common/management/commands/migrate.py` (ghi đè lệnh của Django) | Chưa có migration dữ liệu dài (chỉ `identity/0004`), nhưng thao tác lược đồ trên bảng lớn và việc chờ khóa lớn dần theo dữ liệu; `/start` của django chạy `migrate`, bị ngắt thì django không lên. Migration không ghi OperationEvent. |
| Việc nền `REPORT_EXPORT` (Excel/PDF/CSV cho AI), `mis/reporting/export.py` `run_report_export` | Chỉ đọc, khoảng tới 366 ngày, tồn bãi quá khứ replay sổ từ đầu nên dài dần theo lịch sử. Không ghi OperationEvent. |

**Giới hạn đã biết:** kết nối bị đóng rồi mở lại *bên trong* một khối giới hạn dài (vd. sau một lỗi CSDL) mang giới hạn thường cho phần còn lại của khối, vì giá trị dài đặt ở mức phiên.

**Giữ giới hạn thường:** request web (cả `GET /api/reports/kpi`), `worker-realtime`, việc dọn dẹp, và import. Pha kiểm của import là một transaction chỉ đọc, tối đa `MIS_IMPORT_MAX_ROWS` dòng. Pha ghi có thể tạo OperationEvent, nên vẫn giữ giới hạn để cửa sổ ổn định còn đúng: loại chạm bãi ghi theo lô `MIS_IMPORT_COMMIT_BATCH` dòng; loại không chia lô (container, chuyến tàu) ghi cả file trong một transaction, file rất lớn mà vượt giới hạn thì việc ghi thất bại, không dòng nào được ghi, và cần chia nhỏ file.

## Đặt lại mật khẩu khẩn cấp

Lối cứu khi không còn Điều độ/Quản trị nào đăng nhập được. Chỉ chạy bằng lệnh trên máy chủ, không có API:

```bash
dc exec django python manage.py emergency_reset_password <tên đăng nhập>
# django không chạy thì: dc run --rm django python manage.py emergency_reset_password <tên đăng nhập>
```

- Chỉ nhận tài khoản Điều độ/Quản trị đang mở khóa. Tên đăng nhập không phân biệt hoa thường, như lúc đăng nhập. Tài khoản không có, không phải Điều độ/Quản trị, hoặc đang bị khóa thì báo lỗi, mã thoát khác 0 và không đổi gì; thiếu tên đăng nhập thì báo cách dùng. Lệnh không mở khóa tài khoản; đặt lại được cả Điều độ/Quản trị cuối cùng.
- Làm như nút "Đặt lại mật khẩu" trên màn Tài khoản, với tác nhân "Hệ thống": sinh mật khẩu tạm mới, bật cờ phải đổi mật khẩu, hủy mọi phiên của tài khoản, xóa bộ đếm khóa tạm do nhập sai, ghi nhật ký `USER_PASSWORD_RESET` (không chứa mật khẩu) với lý do "Đặt lại khẩn cấp bằng lệnh emergency_reset_password" để phân biệt với đặt lại trên màn Tài khoản.
- Mật khẩu tạm in đúng một lần trên màn hình (`Mật khẩu tạm (chỉ hiện một lần): …`), không ghi vào log hay nhật ký. Đăng nhập bằng mật khẩu này thì sang bước "Đặt mật khẩu mới".

## Lệnh thường dùng

```bash
dc up -d --build                                  # chạy nền
dc logs -f django                                 # xem log một dịch vụ
dc restart worker-tasks                           # nạp lại code việc nền sau khi sửa handler
curl -i localhost:8000/api/health                 # tuổi heartbeat của worker: 200 hoặc 503
dc down                                           # dừng
dc run --rm django pytest                         # test backend
dc run --rm django lint-imports                   # luật import AD-2, AD-4
dc run --rm django python manage.py check
dc run --rm django python manage.py makemigrations
dc run --rm django python manage.py createsuperuser  # hỏi cả vai trò: chỉ nhân viên (GATE, RTG_OPERATOR, DISPATCHER_ADMIN, MANAGER); Khách hàng cần doanh nghiệp nên tạo qua API tài khoản (POST /api/accounts) hoặc trang admin kèm doanh nghiệp
dc run --rm frontend npm run build                # tsc + vite build
dc run --rm frontend npm run lint
dc run --rm frontend npm install --save-exact <gói>@<phiên bản>
dc exec django python manage.py reset_e2e_accounts  # tạo lại tài khoản e2e, chạy trước mỗi lần e2e
dc exec django python manage.py reset_e2e_equipment # xóa thiết bị E2E-… do e2e để lại (API không xóa được thiết bị), chạy trước và sau mỗi lần e2e, chỉ khi DEBUG=True
dc exec django python manage.py reset_e2e_vessel_visits # xóa chuyến có tên tàu "E2E …" do e2e để lại (API không xóa được chuyến), chạy trước và sau mỗi lần e2e, chỉ khi DEBUG=True
dc exec django python manage.py reset_e2e_created_accounts # xóa tài khoản (nhân viên, Khách hàng kèm doanh nghiệp) do tài khoản e2e cố định tạo, theo nhật ký USER_CREATE; chạy trước và sau mỗi lần e2e, chỉ khi DEBUG=True
dc exec django python manage.py seed_e2e_containers # đặt container e2e EZEU 000001 6 (hai lượt) và EZEU 000002 1 (bị giữ) nếu chưa có, cho test API thật của D2 và D7; không xóa gì, chỉ khi DEBUG=True
dc exec django python manage.py seed_lanes        # tạo làn cổng còn thiếu trong 8 làn IN-1…IN-4, OUT-1…OUT-4 (v1 không có API sửa làn); làn đã có thì bỏ qua, chạy lại được
dc run --rm e2e                                   # test e2e Playwright (cần stack đang chạy: dc up -d)
dc exec django python manage.py seed_demo         # 5 tài khoản demo, chỉ trên CSDL mới, chỉ khi DEBUG=True (mục "Dữ liệu demo")
dc exec django python manage.py emergency_reset_password <tên>  # mục "Đặt lại mật khẩu khẩn cấp"
bash scripts/backup.sh                            # sao lưu CSDL local (mục "Sao lưu và khôi phục")
bash scripts/restore.sh <file> --db mis_restore_check  # khôi phục thử vào CSDL tạm
bash scripts/loadtest.sh                          # kiểm thử tải tra cứu container (mục "Kiểm thử tải")
bash scripts/optimizer_trial.sh                   # chạy thử với bộ tối ưu thật (mục "Bộ tối ưu")
```

Không chạy `npm` trên máy host: `node_modules` nằm trong named volume của container `frontend` (bản Linux), không trộn với máy host.

Test e2e chạy trong image `mcr.microsoft.com/playwright:v1.65.1-noble`, dùng chung mạng với `frontend` và gọi Vite tại `http://localhost:5173`. Test chờ tối đa 120 giây cho Vite và `/api/meta` sẵn sàng. `bash scripts/check.sh e2e` chạy được ngay sau `dc up -d`: nó chờ container `django` migrate xong (tối đa 120 giây) rồi mới tạo lại tài khoản e2e. Chạy tay thì đợi `django` lên hẳn (`dc logs django` có dòng của `runserver_plus`), chạy lệnh tạo lại tài khoản bên dưới, rồi mới `dc run --rm e2e`; chỉ chạy một file: `dc run --rm e2e npx playwright test e2e/home.spec.ts`.

Test e2e không dùng tài khoản gốc (bước đặt mật khẩu mới sẽ đổi mật khẩu của nó trong CSDL local). Thay vào đó có sáu tài khoản cố định, cùng mật khẩu `MIS_E2E_PASSWORD`: năm tài khoản không có cờ, mỗi vai trò một, đăng nhập là vào màn đầu của vai trò (`e2e-khach-hang`, `e2e-vao-thang` vai trò Cổng, `e2e-rtg`, `e2e-dieu-do`, `e2e-quan-ly`), và `e2e-doi-mat-khau` (vai trò Quản lý, mang cờ phải đổi mật khẩu). Test lưu mật khẩu mới cho `e2e-doi-mat-khau`, nên trước mỗi lần chạy phải tạo lại các tài khoản bằng `dc exec django python manage.py reset_e2e_accounts` (xóa rồi tạo, chỉ chạy khi `DEBUG=True`; thiếu biến hoặc mật khẩu ngắn hơn `PASSWORD_MIN_LENGTH` thì báo lỗi). Vừa thêm biến vào `.envs/.local/.django` thì chạy `dc up -d django` trước để container nhận biến mới. `bash scripts/check.sh e2e` tự chạy lệnh này; chạy `dc run --rm e2e` bằng tay thì chạy lệnh này trước. Test của D10 (`e2e/thiet-bi.spec.ts`) thêm thiết bị mã `E2E-…` vào CSDL thật mà API không xóa được: `bash scripts/check.sh e2e` chạy `dc exec django python manage.py reset_e2e_equipment` trước và sau Playwright (kể cả khi test fail); chạy tay thì chạy lệnh đó cả trước `dc run --rm e2e` (lần chạy trước bị ngắt giữa chừng để lại RTG `E2E-…` còn giữ block, test gán block sẽ thiếu block trống) và sau cùng (bỏ gán block rồi xóa các thiết bị `E2E-…`, chỉ khi `DEBUG=True`). Test của D4 (`e2e/tau-chuyen.spec.ts`) cũng thêm chuyến có tên tàu bắt đầu `E2E ` (kèm dấu cách) mà API không xóa được: `bash scripts/check.sh e2e` chạy `dc exec django python manage.py reset_e2e_vessel_visits` trước và sau Playwright (kể cả khi test fail); chạy tay thì chạy lệnh đó trước và sau `dc run --rm e2e` (chỉ khi `DEBUG=True`; chuyến khác giữ nguyên). Test của màn Tài khoản (`e2e/tai-khoan.spec.ts`, `e2e/khoa-tai-khoan.spec.ts`) tạo tài khoản nhân viên và Khách hàng (tên đăng nhập ngẫu nhiên) mà API không xóa được: `bash scripts/check.sh e2e` chạy `dc exec django python manage.py reset_e2e_created_accounts` trước và sau Playwright (kể cả khi test fail). Lệnh xóa đúng các tài khoản mà nhật ký ghi là do một tài khoản e2e cố định tạo (kèm doanh nghiệp của Khách hàng); tài khoản do người thật tạo giữ nguyên. Chạy tay thì chạy lệnh đó trước và sau `dc run --rm e2e`. Dịch vụ `e2e` đọc `.envs/.local/.django` để lấy `MIS_E2E_PASSWORD`; test khóa tạm dùng tên đăng nhập ngẫu nhiên nên không khóa tài khoản nào. Mỗi lần chạy có vài lần đăng nhập sai từ cùng một IP (container `frontend`), nên chạy lại `e2e/login.spec.ts` ngay sau lần trước thì file test đó tự chờ cho đủ một phút (in `Chờ n giây…`) để không chạm ngưỡng 10 lần sai mỗi phút theo IP. allauth còn giới hạn tổng số lần đăng nhập (đúng hay sai) theo IP: mặc định 30 lần mỗi phút, mà mỗi lượt e2e đã có khoảng 32 lần, nên `config/settings/local.py` nới lên 300 lần mỗi phút (chỉ ở local; production giữ mặc định 30). `e2e/shell.spec.ts` vẫn chỉ đăng nhập mỗi vai trò một lần rồi dùng lại phiên; test mới nên làm tương tự thay vì đăng nhập lại ở từng test.

## Bộ tối ưu

MIS không gọi bộ tối ưu. Bộ tối ưu tự gọi `/api/ext/v1/optimizer` để nhận job và nộp kết quả; không có ai nhận job thì MIS chờ hết hạn rồi xếp bằng luật dự phòng. Có hai dịch vụ tùy chọn, **chỉ bật một** (chung phạm vi key `optimizer`, bật cả hai thì chúng tranh job của nhau):

| Dịch vụ | Là gì | Bật |
|---|---|---|
| `optimizer-mip` | Bộ tối ưu MIP thật của nhóm | `MIS_OPTIMIZER_KEY=<key> dc --profile optimizer-mip up --build optimizer-mip` |
| `optimizer-stub` | Bộ tối ưu giả, để thử các nhánh đúng, sai, muộn, lỗi (`OPTIMIZER_STUB_MODE`) | `MIS_OPTIMIZER_KEY=<key> dc --profile optimizer-stub up optimizer-stub` |

- Lấy key: đăng nhập vai trò Điều độ, vào màn API key, bấm "Cấp key" ở dòng "Bộ tối ưu MIP". Key chỉ hiện một lần. Mỗi hệ thống có tối đa một key đang hoạt động, muốn đổi thì thu hồi key cũ trước. Không ghi key vào file trong repo.
- Code của `optimizer-mip` nằm ngoài repo này: mặc định `../MIS_optimizer_v2/MIS_optimizer_v2/mis_optimizer`, đổi bằng `MIS_OPTIMIZER_DIR`. Đây là code của bạn làm MIP, xin trực tiếp bạn đó. Code được chép vào image lúc build, nên sửa code bộ tối ưu thì phải có `--build`. Test của nó: `docker run --rm mis_local_optimizer_mip python -m unittest discover -s tests -t .`.
- Dừng: Ctrl+C, hoặc `dc --profile optimizer-mip stop optimizer-mip`. Các dịch vụ khác không phụ thuộc bộ tối ưu.

**Chạy thử (SM-4):** `bash scripts/optimizer_trial.sh` chạy MIS với bộ tối ưu thật qua đủ ba loại job rồi ghi số liệu (`ket-qua.json`, `optimizer.log`) và kết luận đạt hay không (mã thoát 0 là đạt). Script dùng CSDL riêng `mis_sm4` (xóa và tạo lại mỗi lần), kho ảnh tạm và máy chủ riêng, nên không đụng dữ liệu đang dùng. Stack phải đang chạy (`dc up -d`). Kết quả lần gần nhất: `docs/optimizer/7-5-chay-thu-sm4.md`.

## Kiểm thử tải

`bash scripts/loadtest.sh` đo NFR-01 (tra cứu và lọc container p95 ≤ 2 giây với 10 người dùng đồng thời) bằng k6, script `loadtest/tra-cuu-container.js`. Chạy từ gốc repo (Windows: Git Bash) khi stack đang chạy (`dc up -d`); không nằm trong `check.sh all` hay CI.

- k6 chạy bằng image `grafana/k6:1.8.2` (`docker run`, cùng mạng compose), không cài gì lên máy.
- Không đụng CSDL đang dùng: script dựng CSDL riêng `mis_loadtest` (đổi bằng `MIS_LOADTEST_DB`), migrate, chạy `seed_demo` quy mô 1.0 khi CSDL chưa có container (khoảng 75 giây, lần sau dùng lại), bật một máy chủ gunicorn riêng nối CSDL đó (`MIS_LOADTEST_WORKERS`, mặc định 4), chạy k6, in tóm tắt (p95, p99, số request, đạt hay không) rồi dừng máy chủ. Mã thoát là mã của k6: 0 khi mọi threshold đạt, 99 khi có threshold trượt, 108 khi k6 dừng sớm (thiếu biến, đăng nhập lỗi); lỗi ở các bước trước k6 thoát 1.
- Đổi tải: `VUS=20 DURATION=2m bash scripts/loadtest.sh`. Seed lại từ đầu: xóa CSDL `mis_loadtest` rồi chạy lại script:

  ```bash
  docker compose -f docker-compose.local.yml exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" dropdb --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" --username="$POSTGRES_USER" mis_loadtest'
  ```
- Kết quả lần đo gần nhất: `docs/loadtest/2-9-tra-cuu-container.md`.

## Sao lưu và khôi phục

Hai script dựa trên lệnh bảo trì PostgreSQL của starter (`compose/production/postgres/maintenance/`: `backup`, `backups`, `restore`, `rmbackup`), chạy trong container `postgres`. Bản sao lưu nằm trong volume `mis_local_postgres_data_backups`, gắn ở `/backups` trong container. Chạy từ gốc repo (Windows: Git Bash) khi stack đang chạy (`dc up -d`). Từ story 5.3, mỗi lần sao lưu gồm cả kho file riêng (volume `mis_local_private_files`, gắn ở `/private_files` trong `django`, `worker-tasks`, `worker-realtime`; ảnh gate): file `backup_<mốc>.private_files.tar.gz` nằm cạnh file CSDL `backup_<mốc>.sql.gz` trong `/backups`, cùng mốc thời gian, và khôi phục cùng lần. Script đọc, ghi volume bằng một container tạm của dịch vụ `django` (`dc run --rm --no-deps`). Hai script này chạy được cả với stack production trên laptop khi đặt `MIS_STACK=prod` (story 10.3); ở đó dùng qua `bash scripts/prod_tunnel.sh backup|backups|restore`, xem mục "Production trên laptop", phần "Sao lưu, thời gian sống, log, quét bảo mật".

1. Sao lưu: `bash scripts/backup.sh`. Script chạy `backup` của starter (`pg_dump` nén gzip), lấy tên file từ dòng starter in ra (dạng `backup_<năm>_<tháng>_<ngày>T<giờ>_<phút>_<giây>.sql.gz`, giờ UTC), kiểm file bằng `gzip -t`. Ngay sau đó script nén `/private_files` thành `<cùng tên, bỏ .sql.gz>.private_files.tar.gz` trong `/backups`, kiểm bằng `gzip -t` và `tar -t`. CSDL sao lưu trước, kho file sau, nên hai bản lệch nhau đúng khoảng thời gian giữa `pg_dump` và bước nén: ảnh tải lên trong khoảng đó để lại file thừa (không có dòng nào trỏ tới), còn ảnh bị xóa trong khoảng đó (GATE xóa ảnh nháp, `worker-tasks` dọn ảnh nháp quá hạn) có thể để lại dòng trong bản CSDL mà thiếu file trong bản kho. Vì vậy nên sao lưu lúc vắng (không có xe qua cổng). Xong thì in hai tên file, số file của kho, số tài khoản và số bản ghi nhật ký của CSDL:

   ```text
   Bản sao lưu: backup_2026_12_05T09_22_16.sql.gz
   Bản sao lưu kho file: backup_2026_12_05T09_22_16.private_files.tar.gz (3 file)
   CSDL 'mis': 179 tài khoản, 323 bản ghi nhật ký kiểm toán.
   ```

2. Xem các bản sao lưu: `dc exec postgres backups`. Xóa một bản: `dc exec postgres rmbackup <tên file>` (xóa cả file `.private_files.tar.gz` cùng mốc: `dc exec postgres rm /backups/<tên file kho>`). Chép một bản ra máy: `docker cp mis_local_postgres:/backups/<tên file> .`. `dc down -v` xóa cả volume sao lưu, nên chép ra ngoài những bản cần giữ trước khi chạy lệnh đó.

3. Khôi phục thử vào một CSDL tạm, không đụng CSDL đang dùng: `bash scripts/restore.sh <tên file> --db mis_restore_check`. Script tạo CSDL tạm nếu chưa có, chạy `restore` của starter vào đó (xóa, tạo lại, nạp bản sao lưu), rồi in số tài khoản và số bản ghi nhật ký của CSDL tạm và của CSDL đang dùng. Kho file chỉ có một volume dùng chung, nên chế độ này chỉ kiểm bản kho file cùng mốc (`gzip -t`, `tar -t`, in số file), không ghi đè `/private_files`. Xong thì xóa CSDL tạm (kết nối như các script):

   ```bash
   dc exec postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" dropdb --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" --username="$POSTGRES_USER" mis_restore_check'
   ```

4. Khôi phục CSDL đang dùng: `bash scripts/restore.sh <tên file>`. Toàn bộ dữ liệu hiện tại (CSDL và kho file) bị thay bằng bản sao lưu cùng mốc. Trước đó script tự sao lưu an toàn cả hai và in `Bản sao an toàn: <tên file> và <tên file kho> (hoàn tác: bash scripts/restore.sh <tên file>)`. Rồi script tạm dừng `django`, `worker-tasks`, `worker-realtime` nếu đang chạy (`dropdb` lỗi khi còn kết nối), chạy `restore` của starter, thay nội dung `/private_files` bằng bản kho file (giải nén vào thư mục tạm trong volume trước; lỗi giải nén thì nội dung cũ còn nguyên), và bật lại đúng các dịch vụ đó (`/start` của `django` chạy `migrate`, `ensure_root_admin`). Cuối cùng script in số file của bản kho file và của `/private_files`.

Trước khi đổi gì, script kiểm: tên file chỉ là tên trong `/backups` và file có thật; file nén đọc được (`gzip -t`, vì `restore` của starter xóa CSDL rồi mới giải nén); bản kho file cùng mốc có thật và đọc được (`gzip -t`, `tar -t`). Bản sao lưu tạo trước story 5.3 không có bản kho file: khôi phục CSDL đang dùng từ bản đó bị từ chối, còn chế độ `--db` (không đụng `/private_files`) chỉ cảnh báo rồi vẫn khôi phục CSDL tạm, nên các bản 23/11 ở dưới vẫn khôi phục thử được; tên CSDL đúng dạng, không rỗng (`--db=` hay `--db ""` là lỗi cách dùng, không rơi về CSDL đang dùng), không phải CSDL hệ thống (`postgres`, `template0`, `template1`). Sai thì báo lỗi và không đổi gì.

Bước nạp dừng ở lỗi SQL đầu tiên và trả mã khác 0 (script đưa cho `psql` của starter một file `PSQLRC` có `\set ON_ERROR_STOP on`). Khi đó script in CSDL đích đang ở đâu: chưa bị đổi (lỗi trước bước xóa), đã xóa mà chưa tạo lại, hoặc đã tạo lại nhưng nạp dở (dữ liệu không đầy đủ). Với CSDL đang dùng, script còn in lệnh lấy lại dữ liệu từ bản sao an toàn và lệnh bật lại các dịch vụ đã dừng. Lỗi của lệnh starter hiện nguyên.

**Kết quả khôi phục thử có ảnh, 15/12/2026** (story 5.3; CSDL local đang dùng, 1.350 dòng ảnh gate, 2.694 file trong kho):

| Bước | Kết quả |
|---|---|
| `bash scripts/backup.sh` | `backup_2026_12_15T04_25_20.sql.gz` và `backup_2026_12_15T04_25_20.private_files.tar.gz` (2.694 file); CSDL `mis`: 30 tài khoản, 14.614 bản ghi nhật ký |
| `bash scripts/restore.sh backup_2026_12_15T04_25_20.sql.gz --db mis_restore_check` | Thành công, không lỗi SQL. CSDL tạm và CSDL `mis` cùng số dòng và cùng mã băm md5 ở tài khoản, nhật ký, ảnh gate, lượt xe, lệnh tác nghiệp, container, migration và trigger; đã xóa CSDL tạm |
| Khôi phục vào CSDL đang dùng: `bash scripts/restore.sh backup_2026_12_15T04_25_20.sql.gz` | Trước khi chạy, đặt thêm một file đánh dấu vào `/private_files`. Script tự tạo bản sao an toàn, dừng `django`, `worker-tasks`, `worker-realtime`, khôi phục CSDL và kho file, bật lại; mã thoát 0. Sau đó các mã băm md5 của CSDL như trên, SHA-256 của 2.694 file (tên và nội dung) trùng lúc sao lưu; file đánh dấu không còn, tức kho file được thay thật |
| Ảnh sau khi khôi phục | 1.350 dòng ảnh đều có file và đọc được; `GET /api/gate/photos/{id}/file` trả 200 `image/jpeg` cho tài khoản GATE, 401 khi chưa đăng nhập; `/api/health` trả 200 |

**Kết quả khôi phục thử, 23/11/2026** (CSDL local đang dùng sau các lần chạy e2e):

| Bước | Kết quả |
|---|---|
| `bash scripts/backup.sh` | `backup_2026_11_23T08_50_04.sql.gz` (291 KB); CSDL `mis`: 155 tài khoản, 273 bản ghi nhật ký |
| `bash scripts/restore.sh backup_2026_11_23T08_50_04.sql.gz --db mis_restore_check` | Thành công, không lỗi SQL; CSDL `mis_restore_check`: 155 tài khoản, 273 bản ghi nhật ký; CSDL `mis` vẫn 155 và 273 |
| So thêm hai CSDL | Cùng mã băm md5 của danh sách tài khoản (tên, vai trò, `is_active`) và của nhật ký (id, `action`, `object_code`); id nhật ký lớn nhất đều là 273; trigger chặn sửa/xóa nhật ký `audit_auditentry_append_only` có ở cả hai |
| `dropdb mis_restore_check` | Đã xóa CSDL tạm |
| Lần hai, sau khi thêm `gzip -t` và `ON_ERROR_STOP`: `bash scripts/backup.sh` | `backup_2026_11_23T09_22_16.sql.gz`; CSDL `mis`: 179 tài khoản, 323 bản ghi nhật ký |
| `bash scripts/restore.sh backup_2026_11_23T09_22_16.sql.gz --db mis_restore_check` | Thành công, không lỗi SQL; CSDL tạm và CSDL `mis` đều 179 tài khoản, 323 bản ghi nhật ký, cùng mã băm md5 như trên, trigger có ở cả hai; đã xóa CSDL tạm |
| Thử lỗi | File không phải gzip: báo hỏng, không đổi gì. File có câu SQL lỗi ở giữa: dừng ở lỗi đó (bảng sau lỗi không được tạo), mã thoát 1, báo CSDL tạm "đã bị xóa, tạo lại, rồi nạp … dừng ở lỗi đầu tiên" |
| Khôi phục vào CSDL đang dùng: `bash scripts/restore.sh backup_2026_11_23T09_22_16.sql.gz` | Trước khi chạy, CSDL `mis` có 191 tài khoản và 348 bản ghi nhật ký (nhiều hơn bản sao lưu vì các lượt e2e sau 09:22). Script tự tạo bản sao an toàn `backup_2026_11_23T09_33_23.sql.gz`, dừng django, khôi phục, bật lại django; mã thoát 0. Sau đó CSDL `mis` có 179 tài khoản và 323 bản ghi nhật ký, đúng bằng bản sao lưu. `/api/meta` trả 200; `e2e-dieu-do` đăng nhập được, `/api/me` trả `DISPATCHER_ADMIN`. Hoàn tác (lấy lại 191/348): `bash scripts/restore.sh backup_2026_11_23T09_33_23.sql.gz` |

## Production trên laptop (Cloudflare Tunnel)

Không có máy ảo cloud, nên bản production (story 10.1) chạy ngay trên laptop bằng `docker-compose.production.yml`, ra Internet qua Cloudflare quick tunnel: không cần tài khoản Cloudflare hay tên miền, URL có dạng `https://<ngẫu nhiên>.trycloudflare.com`. Stack này tên `mis_prod`, tách hẳn stack dev: image `mis_prod_*`, volume `mis_prod_postgres_data`, `mis_prod_private_files` (bản sao lưu ở thư mục `.prod-backups/`, story 10.3; volume `mis_prod_postgres_data_backups` của bản 10.1 không còn dùng, xóa được bằng `docker volume rm`), không đụng CSDL dev. Hai stack chạy song song được.

| Dịch vụ | Vai trò |
|---|---|
| `postgres` | CSDL production (volume riêng); role chủ `mis_owner` sở hữu bảng, role app `mis_app` không |
| `django` | gunicorn, `DEBUG` tắt (`config.settings.production`). `/start`: collectstatic, migrate, createcachetable, ensure_root_admin, cấp quyền role app (bằng role chủ), rồi gunicorn bằng role app |
| `worker-tasks`, `worker-realtime` | Như bản local, chạy bằng role app, mount chung kho file riêng |
| `spa` | Bản build của `frontend/` trên nginx, deep link (`/bai`…) trả `index.html` |
| `traefik` | Cửa vào duy nhất: `/api/`, `/static/` tới `django`, còn lại tới `spa`; đặt header bảo mật (CSP, HSTS, X-Frame-Options…) cho mọi route |
| `cloudflared` | Quick tunnel tới `traefik:80` (chạy bằng image Docker, không cài exe lên Windows) |
| `backup` | Sao lưu theo lịch CSDL + kho file riêng ra `.prod-backups/` trên ổ laptop, giữ 7 bản (story 10.3) |
| `uptime` | Mỗi 60 giây kiểm `/api/health` nội bộ và qua URL công khai, ghi `.prod-status/uptime.jsonl` (story 10.3) |

Mọi lệnh chạy từ gốc repo bằng Git Bash, qua `scripts/prod_tunnel.sh` (bên trong là `docker compose -p mis_prod -f docker-compose.production.yml …`):

```bash
bash scripts/prod_tunnel.sh up        # lần đầu: tạo env, build, bật, chờ /api/health 200, in URL
bash scripts/prod_tunnel.sh url       # in URL công khai hiện tại
bash scripts/prod_tunnel.sh status    # trạng thái container, /api/health, URL
bash scripts/prod_tunnel.sh seed      # nạp dữ liệu demo + 28 ngày lịch sử giả lập (seed 14 để nhanh hơn)
bash scripts/prod_tunnel.sh logs django       # 200 dòng log cuối của một dịch vụ (thêm -f để theo dõi)
bash scripts/prod_tunnel.sh down      # dừng mọi container mis_prod, giữ dữ liệu
bash scripts/prod_tunnel.sh backup    # sao lưu ngay CSDL + kho file vào .prod-backups/
bash scripts/prod_tunnel.sh backups   # liệt kê bản sao lưu
bash scripts/prod_tunnel.sh restore <file> [--db mis_restore_check]   # khôi phục (CSDL tạm hoặc CSDL đang dùng)
bash scripts/prod_tunnel.sh uptime 24 # tỷ lệ % /api/health trả 200 trong 24 giờ gần nhất
bash scripts/security_scan.sh         # pip-audit, npm audit, trivy + kiểm lại cơ chế bảo vệ
```

- **Bật lần đầu:** `up` tạo `.envs/.production/.django` và `.envs/.production/.postgres` từ hai file `.example` với bí mật ngẫu nhiên mới (SECRET_KEY, đường admin, mật khẩu role chủ và role app, mật khẩu tài khoản gốc, `MIS_DEMO_PASSWORD`), khác bản dev. Hai file này bị gitignore; **đó là nơi duy nhất lưu các mật khẩu**, mất file thì phải tạo lại CSDL production. File đã có thì `up` giữ nguyên. Sau khi volume CSDL đã tạo, `POSTGRES_PASSWORD` (role chủ) phải giữ như cũ, đổi trong file thì django không nối được; `POSTGRES_APP_PASSWORD` (role app) thì đổi được, django đặt lại mật khẩu role app mỗi lần khởi động. Nên chép hai file này ra chỗ an toàn (USB, trình quản lý mật khẩu), vì đây là bản duy nhất của các mật khẩu.
- **Sau khi khởi động lại máy:** Docker bật lại các container (`restart: unless-stopped`), nhưng tunnel mới có **URL mới**. Chạy `bash scripts/prod_tunnel.sh url` (hay `up`) để lấy URL rồi gửi lại cho người xem. MIS chỉ truy cập được khi laptop, Docker và tunnel cùng bật. URL mới có thể mất vài phút mới phân giải được (thử 18/12/2026: khoảng 6 phút, trong lúc đó trình duyệt báo không tìm thấy tên miền); đừng mở URL ngay khi vừa in, vì máy và DNS của nhà mạng có thể nhớ kết quả "không tồn tại" thêm một lúc.
- **Nạp demo:** `seed [N]` dừng `worker-tasks`, `worker-realtime`, chạy `seed_demo --allow-non-local --history N` (mặc định 28 ngày) bằng role chủ, rồi bật lại hai worker (kể cả khi lỗi). Lệnh nạp chạy trong container một lần tên `mis_prod-seed`; bấm Ctrl+C thì script dừng container đó trước rồi mới bật lại worker, và CSDL có một phần lịch sử phải tạo lại. N phải từ 1 tới 90. Chỉ chạy được trên CSDL production mới; có dữ liệu rồi thì lệnh từ chối, không ghi gì. Đăng nhập bằng 5 tài khoản demo (`milu`, `miko`, `milo`, `misu`, `mina`, mục "Dữ liệu demo") với `MIS_DEMO_PASSWORD` trong `.envs/.production/.django`. Ca RTG cho `milo` không gán sẵn (ca hết hạn sau 12 giờ): trước buổi demo, Điều độ gán ca ở màn D11.
- **Tài khoản gốc:** `MIS_ROOT_USERNAME`/`MIS_ROOT_PASSWORD` trong `.envs/.production/.django`, phải đổi mật khẩu ở lần đăng nhập đầu.
- **Tạo lại CSDL production từ đầu** (mất hết dữ liệu production, không đụng bản dev): `docker compose -p mis_prod -f docker-compose.production.yml down -v`, rồi `up`, rồi `seed`.
- **Bản sao lưu trước 19/12/2026 là bãi 75 bay.** Production đã dựng lại với bố cục 38 bay vào 19/12/2026. Khôi phục CSDL đang dùng từ một bản tạo trước lúc dựng lại (tới hết `backup_2026_12_19T07_55_47`) sẽ đưa lại 24 block 75 bay và container ở bay 39–75, mà Unity không hiện được; chỉ dùng các bản đó với `--db mis_restore_check`.
- **Kiểm trên máy:** `http://127.0.0.1:8090` (đổi cổng bằng biến `MIS_PROD_LOCAL_PORT`) đi qua cùng Traefik, có cùng header. Đây là cổng duy nhất compose publish, và chỉ ở `127.0.0.1`.
- **Bảo vệ:** Django admin không ra Internet (Traefik chỉ đưa `/api/`, `/static/` tới django; `/admin/` trả trang SPA). App và hai worker nối CSDL bằng role `mis_app`: không sở hữu bảng, bị REVOKE `UPDATE`, `DELETE`, `TRUNCATE` trên `audit_auditentry`, `audit_operationevent` (mỗi lần django khởi động), nên không sửa hay tắt trigger của hai sổ nhật ký được. IP thật cho khóa đăng nhập lấy từ header `CF-Connecting-IP` của Cloudflare. Log của django, gunicorn và Traefik ra stdout dạng JSON một dòng (có `correlation_id` khi có), không có access log.
- **Giới hạn (lệch PRD có chủ đích, ghi ở ARCHITECTURE-SPINE):** không tên miền `mina.nentang.com`, URL đổi mỗi lần bật; không chạy 24/7, nên không đạt NFR-14 (uptime ≥ 99%) và NFR-13 theo nghĩa "luôn truy cập được"; quick tunnel của Cloudflare không có SLA và giới hạn khoảng 200 request đồng thời; sao lưu ngoài máy chủ (NFR-10) không đạt vì chỉ có một máy (sao lưu cục bộ ở story 10.3).

### Sao lưu, thời gian sống, log, quét bảo mật (story 10.3)

- **Sao lưu theo lịch:** dịch vụ `backup` (image `mis_prod_postgres`, script `compose/production/postgres/backup-loop`) kiểm mỗi 10 phút; bản mới nhất cũ hơn 24 giờ (`MIS_BACKUP_INTERVAL_HOURS`) hoặc chưa có thì sao lưu. Laptop tắt qua đêm thì bản bù được tạo trong khoảng 10 phút sau khi stack bật lại. Mỗi lần tạo một cặp `backup_<mốc UTC>.sql.gz` (`pg_dump`) và `backup_<cùng mốc>.private_files.tar.gz` (kho file riêng), cùng định dạng tên với `scripts/backup.sh`; ghi ra file tạm, kiểm `gzip -t`/`tar -t` rồi mới đổi tên, lỗi thì không xóa bản cũ nào. Giữ 7 cặp mới nhất (`MIS_BACKUP_KEEP`), xóa cả hai file của cặp cũ hơn. Bản sao lưu tay và bản sao an toàn do `restore` tạo cũng tính vào 7 cặp này: nhiều lần sao lưu tay hay khôi phục trong một ngày đẩy các bản hằng ngày cũ hơn ra khỏi danh sách, nên chép ra ngoài những bản cần giữ trước khi thử nhiều lần. Chỉ file có tên đúng dạng `backup_<YYYY_MM_DDTHH_MM_SS>.sql.gz` được tính. Mỗi lần in một dòng vào log (`bash scripts/prod_tunnel.sh logs backup`). Với lịch hằng ngày và laptop bật, mất tối đa khoảng 24 giờ 10 phút dữ liệu (lịch 24 giờ cộng một chu kỳ kiểm 10 phút; `MIS_BACKUP_CHECK_SECONDS`). `status` in CẢNH BÁO khi chưa có bản nào hoặc bản mới nhất cũ hơn 25 giờ.
- **Nơi lưu:** thư mục `.prod-backups/` ở gốc repo (đổi bằng `MIS_PROD_BACKUP_DIR`; gitignore, dockerignore), gắn ở `/backups` của `postgres` và `backup`. Không phải volume, nên `down -v` không xóa. **Bản sao lưu nằm cùng ổ với CSDL:** chỉ chống lỗi phần mềm và thao tác nhầm, không chống hỏng ổ hay mất máy. Nên chép thư mục này ra USB hoặc ổ khác bằng tay, nhất là trước buổi demo (không có bước tự động nào gửi bản sao lưu ra ngoài).
- **Sao lưu tay, khôi phục:** `backup` chạy cùng script trong container `backup` ngay lập tức. `restore <file> --db mis_restore_check` khôi phục vào CSDL tạm, `restore <file>` khôi phục CSDL đang dùng; cả hai chạy `MIS_STACK=prod bash scripts/restore.sh` (như mục "Sao lưu và khôi phục", thêm dừng dịch vụ `backup` trong lúc khôi phục) và in thời gian chạy. `status` in thêm tên và tuổi bản sao lưu mới nhất.
- **Thời gian sống:** dịch vụ `uptime` mỗi 60 giây gọi `/api/health` qua `traefik` (nội bộ) và qua URL công khai (đọc từ trang `/quicktunnel` của `cloudflared`, cổng metrics 2000 chỉ trong mạng compose), ghi một dòng JSON (`time`, `internal_status`, `public_url`, `public_status`) vào `.prod-status/uptime.jsonl` và ra log. `uptime [giờ]` in số lần kiểm và tỷ lệ % trả 200. Chỉ đo khi laptop bật: đây là tỷ lệ "trong lúc máy bật", không phải uptime theo tháng. Không gửi cảnh báo (không có kênh email/chat): xem bằng `status`, `uptime`, `logs`.
- **Log:** mọi dịch vụ dùng log Docker `json-file`, tối đa 5 file × 10 MB mỗi container (anchor `x-logging` trong compose). Xem bằng `logs <dịch vụ>`; tra theo `correlation_id` bằng `logs django | grep <id>`. Log mất khi container bị tạo lại (`up` sau khi đổi cấu hình, `down`).
- **Quét bảo mật:** `bash scripts/security_scan.sh` chạy `pip-audit`, `npm audit`, `trivy` trong container (không cài gì lên máy), ghi báo cáo JSON vào `docs/security/raw/` (gitignore), rồi kiểm lại trên production qua `127.0.0.1:8090`: header bảo mật, `/admin/` không tới django, khóa tạm sau 5 lần đăng nhập sai, API ngoài với key sai trả 401. Kết quả và quyết định cho từng phát hiện: `docs/security/10-3-quet-bao-mat.md`.

**Kết quả khôi phục thử trên production, 18/12/2026** (stack `mis_prod` đã seed 28 ngày lịch sử; CSDL 8,7 MB nén):

| Bước | Kết quả |
|---|---|
| Dịch vụ `backup` khi bật lần đầu (chưa có bản nào) | Tự tạo `backup_2026_12_18T16_58_01.sql.gz` (8.884 KB) + kho file (1.386 file) trong 2 giây |
| `bash scripts/prod_tunnel.sh backup` | `backup_2026_12_18T17_07_15.sql.gz` + `.private_files.tar.gz` (1.386 file); CSDL `mis` lúc đó: 30 tài khoản, 14.540 bản ghi nhật ký kiểm toán, 11.824 sự kiện tác nghiệp, 1.386 dòng ảnh gate |
| Thử giữ bản, thử lỗi | `MIS_BACKUP_KEEP=2`: cặp cũ nhất bị xóa cả hai file. `POSTGRES_DB` sai: `pg_dump` lỗi, mã thoát 1, không còn file tạm, không bản cũ nào bị xóa |
| `restore backup_2026_12_18T17_07_15.sql.gz --db mis_restore_check` | 7 giây, mã thoát 0. CSDL tạm và CSDL `mis` cùng số tài khoản, nhật ký kiểm toán, sự kiện tác nghiệp, ảnh gate và cùng mã băm md5 của nhật ký (id, action); đã xóa CSDL tạm |
| `restore backup_2026_12_18T17_07_15.sql.gz` (CSDL đang dùng) | Trước khi chạy: thêm bảng đánh dấu vào CSDL và file đánh dấu vào `/private_files`. Script tạo bản sao an toàn `backup_2026_12_18T17_08_28`, dừng `django`, hai worker, `backup`, khôi phục CSDL và kho file, bật lại: **15 giây**, mã thoát 0 (mục tiêu RTO ≤ 1 giờ). Sau đó: bảng và file đánh dấu không còn; 30 tài khoản, 14.540 nhật ký, 1.386 ảnh gate, 1.386 file, md5 nhật ký trùng lúc sao lưu; role `mis_app` vẫn không `UPDATE` được `audit_auditentry`; `/api/health` 200 ở cửa local và qua URL công khai |

**Giới hạn của lần khôi phục thử và kiểm lại:** khôi phục thử chạy trên chính laptop và chính stack `mis_prod` (CSDL tạm và CSDL đang dùng), không phải trên một máy mới hay stack dựng lại từ đầu. Giới hạn tần suất theo API key và "sửa mã trên URL không lộ dữ liệu doanh nghiệp khác" không được thử lại trên production, chỉ có test tự động sẵn có (kiểm lại ở production chỉ là key sai trả 401). Không có kiểm tự động rằng log không chứa dữ liệu cá nhân; dựa vào thiết kế (không access log, log JSON chỉ ghi id). Các giới hạn của lần quét ghi ở `docs/security/10-3-quet-bao-mat.md`.

**Không đạt (lệch PRD có chủ đích, ghi ở ARCHITECTURE-SPINE):** sao lưu ngoài máy chủ (NFR-10; chỉ có một máy, chép USB bằng tay); uptime ≥ 99% và cảnh báo tự động (NFR-14, NFR-16; laptop không chạy 24/7, không có kênh cảnh báo); log tập trung giữ ≥ 30 ngày (NFR-16; chỉ có log Docker giới hạn dung lượng trên máy); quét OWASP ZAP (NFR-15; ngoài phạm vi đã chốt, thay bằng kiểm lại có chủ đích ở trên).

## Sinh lại client API cho frontend

SPA chỉ gọi API qua client sinh từ OpenAPI (`frontend/src/client/`, không sửa tay). Sau khi đổi endpoint hay schema ở backend:

```bash
dc run --rm django python manage.py export_openapi_schema --api config.api.api --indent 2 --sorted --output frontend/openapi/internal.json
dc run --rm frontend npm run gen:client
```

Commit cả `frontend/openapi/internal.json` lẫn `frontend/src/client/`. Chạy lại hai lệnh trên khi không đổi gì thì `git diff` phải rỗng.

## Kiểm tra trước khi commit

Luật kiến trúc được kiểm tự động bằng một script. Máy local và GitHub Actions (`.github/workflows/ci.yml`) chạy cùng các lệnh này. Chạy từ gốc repo (Windows: dùng Git Bash), khi stack đang chạy (`dc up -d`):

```bash
bash scripts/check.sh all
```

Script dừng ở lỗi đầu tiên; mọi bước qua thì in `XONG` và trả exit 0. Chạy riêng một phần: `bash scripts/check.sh backend` (hoặc `frontend`, `client`, `e2e`).

| Lệnh con | Bước | Luật được kiểm |
|---|---|---|
| `backend` | `makemigrations --check` | Model đổi thì phải có migration |
| | `lint-imports` | AD-2: trong mỗi app chỉ gọi xuống `api`/`schemas` → `services` → `rules` → `models`; `rules` không import django hay gói xây trên django (ninja, allauth…), kể cả gián tiếp; `api`, `schemas` không import `models`. `mis` không import `config`. AD-4, chỉ phần chiều mũi tên: module nào được import module nào (khai trong `[tool.importlinter]` của `pyproject.toml`) |
| | `pytest` | Toàn bộ test, gồm AD-29 (`mis/common/tests/test_architecture.py`: khóa ngoại giữa hai app chỉ trỏ xuôi mũi tên, kể cả khi trỏ tới `identity`), `mis/common/tests/test_import_contracts.py` (các hợp đồng import-linter vẫn bắt được vi phạm và cấu hình nhất quán), AD-18 (`mis/common/tests/test_permissions.py`: mỗi operation của API nội bộ có đúng một dòng ma trận quyền, gọi bằng phiên của cả 5 vai trò khớp ma trận) và schema `internal.json` khớp backend |
| `frontend` | `tsc -v` | TypeScript phải là 6.0.x |
| | `npm run lint` | ESLint, gồm AD-27: chỉ `src/features/landing/` được import `three`, `three/*`, `three-*`, `@react-three/*` (cả `import()` động và file `.js`/`.jsx`) |
| | `npm test` | Test đơn vị hàm thuần của `src/lib` bằng `node --test` (`tests/unit/`), vd. số container ISO 6346 cùng số mẫu với test máy chủ |
| | `npm run build` | `tsc -b` và `vite build` qua |
| | `git diff` route tree | `frontend/src/routeTree.gen.ts` đúng như bản plugin TanStack Router vừa sinh khi build |
| | tự kiểm ESLint | ESLint phải chặn `three` ở vài file giả ngoài landing (import tĩnh, đường dẫn con, `import()`, file `.jsx`) và cho phép trong `src/features/landing/`, để luật không bị tắt hay thu hẹp mà không ai biết |
| `client` | export schema, `gen:client`, `git diff` | `frontend/openapi/` và `frontend/src/client/` đúng như bản sinh lại từ backend |
| `e2e` | chờ migrate, `reset_e2e_accounts`, `reset_e2e_equipment`, `reset_e2e_vessel_visits`, `reset_e2e_containers`, `reset_e2e_created_accounts`, `seed_e2e_containers`, `seed_lanes`, `dc run --rm e2e`, `reset_e2e_equipment`, `reset_e2e_containers`, `reset_e2e_vessel_visits`, `reset_e2e_created_accounts` | Tạo lại tài khoản e2e, xóa thiết bị `E2E-…` và chuyến `E2E …` còn sót, đặt container e2e `EZEU 000001 6` và `EZEU 000002 1` nếu chưa có, tạo 8 làn cổng còn thiếu, rồi chạy luồng chính qua Playwright; trên CI (biến `CI` được chuyển vào container) `test.only` bị cấm. Sau Playwright (kể cả khi test fail) xóa lại thiết bị `E2E-…` mà test của D10, chuyến `E2E …` mà test của D4 và tài khoản mà test của màn Tài khoản vừa thêm, để CSDL dev không giữ dữ liệu rác |

import-linter chỉ thấy chiều import. Phần còn lại của AD-4 ("chỉ gọi hàm `services` hoặc hàm truy vấn công khai của module kia, không đọc ORM của module khác") không kiểm tự động, để code review.

Luật chỉ áp cho code chạy thật: import-linter bỏ qua import trong `tests/`, `conftest.py`, `migrations/`. `frontend`, `client` và `e2e` tự chạy `npm ci` khi `package-lock.json` đổi, rồi khởi động lại dịch vụ `frontend` nếu nó đang chạy (để Vite nạp thư viện mới).

Lỗi thường gặp:

- **Hợp đồng import-linter `BROKEN`**: tên hợp đồng nêu luật bị phá (vd. `AD-4: mũi tên module, bảo vệ yard`), bên dưới là dòng import vi phạm và cách sửa. Sửa code cho đúng chiều: chuyển lời gọi về module được phép gọi, hoặc để module phía trên điều phối. Chỉ sửa `allowed_importers` khi kiến trúc AD-4 đã đổi, vì test AD-29 cũng đọc bảng này.
- **`test_cross_app_relations_follow_arrows` fail**: thông báo nêu model và field có khóa ngoại ngược mũi tên. Thay khóa ngoại bằng `<tên>_id` bigint trơn (không FK) kèm mã nghiệp vụ (AD-29).
- **`test_permissions.py` báo "Operation chưa có dòng trong ma trận quyền", thiếu cách gọi trong `REAL_CALLS`, hoặc `test_current_rows` fail**: mỗi API nội bộ mới phải sửa đủ ba chỗ: (1) một dòng trong `PERMISSIONS` (`mis/common/permissions.py`, theo cột vai trò ở PRD §6); (2) một mục trong `REAL_CALLS` (`mis/common/tests/test_permissions.py`) để test gọi nó bằng phiên của cả 5 vai trò; (3) dòng đó trong `test_current_rows` (cùng file). Endpoint phải khai `operation_id` và không đặt `auth=`: mọi API nội bộ đi qua `PermissionAuth` mặc định của API (đặt `auth=`, kể cả `auth=None` hay `PermissionAuth(csrf=False)`, là lỗi cấu hình). API công khai khai `PUBLIC` trong ma trận và chỉ nhận GET/HEAD/OPTIONS.
- **`makemigrations --check` fail**: chạy `dc run --rm django python manage.py makemigrations` rồi commit file migration.
- **ESLint báo `no-restricted-imports` hoặc `no-restricted-syntax` về `three`**: chuyển phần 3D vào `src/features/landing/`.
- **`TypeScript phải là 6.0.x`**: chạy `dc run --rm frontend npm install --save-exact typescript@6.0.3` (lệnh này cập nhật cả `package.json` lẫn `package-lock.json`; không lên 7), rồi chạy lại script. Chỉ sửa `package.json` thì không đủ, vì `npm ci` cài theo lockfile.
- **Bước route tree báo `frontend/src/routeTree.gen.ts` lệch**: đã thêm, đổi hoặc xóa route trong `src/routes/` mà chưa commit route tree mới. Build vừa sinh lại file; xem `git diff` rồi `git add frontend/src/routeTree.gen.ts`.
- **Bước `client` báo file lệch**: script đã sinh lại các file được liệt kê. Xem bằng `git diff`; nếu đúng là thay đổi API bạn vừa làm thì `git add frontend/openapi frontend/src/client` rồi chạy lại. Bước này so với index của git (không phải commit cuối), nên cần `git add` file sinh ra trước khi chạy.
- **E2E chờ quá 120 giây**: stack chưa lên hẳn hoặc đang `npm ci`; xem `dc logs frontend django`.
- **Windows báo `$'\r': command not found`**: `scripts/check.sh` bị đổi sang CRLF. `.gitattributes` ép `*.sh` dùng LF; checkout lại file (`git checkout -- scripts/check.sh`).

## Cấu trúc

```text
config/            settings (base/local/production/test), urls, NinjaAPI nội bộ (config/api.py)
mis/               các Django app: common, audit, identity, catalog, containers,
                   yard, gate, operations, optimization, reporting
                   mỗi app: api.py, schemas.py, services.py, rules/, models.py, tests/
compose/           Dockerfile và script khởi động của từng dịch vụ
scripts/check.sh   kiểm tra trước khi commit, CI gọi cùng script
scripts/backup.sh, scripts/restore.sh  sao lưu và khôi phục CSDL local (_postgres.sh: hàm dùng chung)
scripts/loadtest.sh, loadtest/  kiểm thử tải k6 (mục "Kiểm thử tải"); kết quả đo ở docs/loadtest/
scripts/optimizer_trial.sh, tools/optimizer_trial/  chạy thử với bộ tối ưu thật (mục "Bộ tối ưu"); kết quả ở docs/optimizer/
tools/optimizer_stub/  bộ tối ưu giả
frontend/          SPA React + TypeScript (Vite, TanStack Router/Query, Tailwind, shadcn/ui)
  openapi/         schema OpenAPI xuất từ Django
  src/client/      client sinh tự động
  src/lib/         lớp vỏ dùng chung (i18n, định dạng giờ, gọi allauth, chuyển lỗi…)
  src/components/ui/  nút, ô nhập dùng chung (token màu, chữ, bo góc ở src/index.css)
  src/routes/      route theo file của TanStack Router
  src/features/    màn hình theo bề mặt
  src/i18n/vi/     chữ giao diện tiếng Việt
```

Ràng buộc chính (chi tiết ở tài liệu kiến trúc): `rules/` không import django; chỉ PostgreSQL, không Redis hay broker; cache dùng `DatabaseCache` (bảng `django_cache`); bí mật chỉ lấy từ biến môi trường; chữ giao diện đi qua react-i18next.

## Tham số cookiecutter-django đã dùng

Sinh bằng cookiecutter-django 2026.11.6:

| Tham số | Giá trị |
|---|---|
| `project_name` / `project_slug` | MIS / `mis` |
| `description` | MIS Quan ly va Dieu phoi Bai Container - TCTT |
| `author_name` | MIS TCTT |
| `email` | admin@mina.nentang.com |
| `domain_name` | mina.nentang.com |
| `open_source_license` | Not open source |
| `username_type` | username |
| `timezone` | UTC |
| `editor` | None |
| `use_docker` | y |
| `postgresql_version` | 18 |
| `cloud_provider` | None |
| `mail_service` | Other SMTP |
| `use_async` | n |
| `rest_api` | Django Ninja |
| `frontend_pipeline` | None |
| `use_celery` | n |
| `mail_catcher` | None |
| `use_sentry` | n |
| `use_whitenoise` | y |
| `ci_tool` | Github |
| `keep_local_envs_in_vcs` | n |

Commit đầu tiên của repo là bản starter nguyên bản. Các bước sau sinh: gỡ Redis, `CACHES = DatabaseCache`, `ATOMIC_REQUESTS = False`, `django-allauth[headless]` (bỏ `mfa`, `socialaccount`), Django Ninja 1.8.0, `LANGUAGE_CODE = "vi"`, chuyển `users` thành `identity`, bỏ trang HTML, tài liệu Sphinx và `locale/` của starter.
