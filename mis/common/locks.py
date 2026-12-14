"""Khóa advisory của PostgreSQL theo transaction (AD-17).

`advisory_xact_lock(namespace, key)` gọi `pg_advisory_xact_lock(int, int)`: chờ tới khi
lấy được khóa, tự nhả khi transaction kết thúc (commit hay rollback), không có hàm nhả
tay. Chỉ gọi trong transaction do `@entrypoint` mở (hàm lõi của service).

Thứ tự khóa toàn cục, giữ đúng để hai thao tác không chờ nhau thành vòng (deadlock):
1. khóa `(RTG_ASSIGNMENT, 0)` (gán RTG phụ trách block, story 2.2): đứng trước mọi
   khóa dòng;
1b. khóa dòng BackgroundTask của task kiểm (`IMPORT_VALIDATE`) của lần import đang ghi
   theo lô (`common.imports.pipeline._commit_batch`, story 2.11 phần B): lệnh đầu tiên
   của transaction mỗi lô, trước khóa block. Chỉ `_commit_batch`, `_finish_batches` và
   `commit_import` khóa dòng này, và cả ba không giữ khóa nào khác khi khóa nó. Lô ghi
   danh sách dỡ/xếp (story 6.1 phần A) khóa tiếp dòng VesselPlan của lần import
   (`batches.begin`), rồi block và dòng Container (`batches.lock`); hook kết thúc khóa
   VesselPlan rồi các WorkOrder của nó (id tăng). Áp dụng job `VESSEL_BATCH` (story
   6.2 phần A, `operations.services.apply_vessel_plan_outcome`) khóa VesselPlan, rồi
   mọi WorkOrder của kế hoạch (id tăng), rồi dòng OptimizationJob, rồi block và dòng
   Container theo từng dòng của kế hoạch. Sửa dòng, tính lại, hủy kế hoạch (story 6.3
   phần A) khóa VesselPlan, rồi WorkOrder (id tăng), rồi block và dòng Container
   (`yard.lock_containers_blocks` cho cả lô dòng tính lại / lệnh bị hủy). Duyệt kế
   hoạch (story 6.4 phần A) khóa cùng thứ tự cho cả lô dòng chưa phát hành, rồi phát
   hành từng dòng qua `release_core` (khóa lại các block và dòng Container đã giữ thì
   không chờ; chọn RTG khóa Equipment `FOR SHARE`, bước 4);
1b'. khóa dòng TruckVisit của `gate` (`select_for_update`; story 5.4 phần A): trước
   khóa dòng WorkOrder. Xác nhận gate-in (`gate.services.confirm_gate_in_core`) khóa
   lượt rồi khóa các ảnh GatePhoto của lượt, rồi mới tạo lệnh cổng; áp dụng job
   GATE_ORDER (`gate.services.complete_gate_in_core`) khóa lượt theo `gate_order_id`
   rồi mới gọi `operations.services.apply_job_outcome` (khóa WorkOrder, rồi job, rồi
   block của ô thử) và sau cùng khóa dòng Container để ghi sự kiện GATE_IN. Chuỗi đầy
   đủ: TruckVisit → GatePhoto → WorkOrder → OptimizationJob → block → Container →
   `catalog`. Story 5.5 phần A: "Cho xe chờ" (`gate.services.hold_at_lane_core`) khóa
   lượt, thêm dòng LaneAttempt mới, rồi mở Alert qua `update_container_facts_core`
   (block rồi Container); gỡ sai seal lúc xác nhận gate-in mở/gỡ Alert theo cùng cách
   sau khi đã tạo lệnh cổng (TruckVisit → GatePhoto → WorkOrder → OptimizationJob →
   block → Container; khóa lại block và dòng Container đã giữ thì không chờ).
   "Bỏ khỏi danh sách" (`dismiss_lane_attempt_core`) khóa lượt rồi dòng LaneAttempt;
   "Bỏ" của Điều độ/Quản trị trên thẻ "Ở làn cổng" của D1 gọi cùng hàm lõi, cùng thứ
   tự khóa. Xác nhận gate-in xe lấy hàng mà container chưa đủ điều kiện
   (`gate.services._open_held`) đóng dòng `HELD` của ca trước trong lúc đang giữ khóa
   lượt (không khóa thêm gì).
   Story 5.7 phần A, xe lấy hàng: xác nhận gate-in khóa lượt, ảnh, rồi block và dòng
   Container (đọc điều kiện giao), rồi `operations.ensure_pickup_order` tạo lệnh mới
   (lệnh mới chưa ai thấy) hoặc khóa lệnh `YARD_OUT` sẵn có bằng `NOWAIT`. Ngược thứ tự
   có chủ ý: `gate.services.complete_pickup` (bước 4 của đổi dữ kiện container, đang
   giữ block và Container) khóa các lượt `HELD` của container bằng `FOR UPDATE SKIP
   LOCKED`. Lượt bận thì bị bỏ qua, không chờ, nên không có vòng chờ. Lượt bị một
   thao tác khác khóa (xác nhận lại, tải ảnh, bỏ khỏi danh sách...) thì vẫn `HELD` tới
   khi GATE xác nhận gate-in lại (lần đó đọc lại điều kiện giao sau khi lấy khóa
   Container; READ COMMITTED thấy bản đã commit).
   Story 5.8 phần A, gate-out (`gate.services.confirm_gate_out_core`): khóa lượt, rồi
   các ảnh GatePhoto mới của lượt, rồi (xe lấy hàng, chỉ khi lệnh lấy ra đã `DONE`;
   trạng thái lệnh đọc không khóa vì `DONE` là trạng thái cuối) khóa block của
   container qua `operations.lock_container_facts`, rồi dòng Container (đọc điều kiện
   giao, đổi `stage`): TruckVisit → GatePhoto → block → Container. "Cho xe chờ" ở làn
   OUT (`hold_at_gate_out_core`) khóa lượt rồi block và Container theo cùng cách, rồi
   thêm hoặc sửa dòng LaneAttempt của lượt đã khóa.
   Retro Epic 5 A5, đóng lượt xe (`gate.services.close_truck_visit_core`): khóa lượt,
   rồi dòng GateTransaction của lượt, rồi dòng WorkOrder của lệnh cổng qua
   `operations.cancel_gate_order_on_close_core` (khóa WorkOrder; khóa thêm của chuỗi
   đảo: xem dưới), rồi block qua `operations.lock_container_facts` và dòng Container
   (`containers.lock_container`) ngay trong service của gate, rồi sửa các dòng
   LaneAttempt của lượt đã khóa: TruckVisit → GateTransaction → WorkOrder → block →
   Container. Hủy lệnh cổng (như mọi lần hủy lệnh không phải `RESHUFFLE` qua
   `operations.services._apply_transition`) còn hủy các lệnh `RESHUFFLE` chưa bắt đầu
   phục vụ nó (`_cancel_serving_chain`, retro Epic 5 A5 mục hoãn): sau khi đã khóa
   WorkOrder, block và Container của lệnh được hủy (với đóng lượt: còn trước khi gate
   khóa block và Container, lúc đó đã giữ nên không chờ), khóa dòng WorkOrder của các
   bước chuỗi bằng `FOR UPDATE NOWAIT` (id tăng, như lệnh có id chỉ biết sau, bước
   1c), rồi block và dòng Container của chúng
   (`yard.lock_containers_blocks`), có thể sau khóa block/Container của lệnh được
   phục vụ, ngược thứ tự id. Vòng chờ (nếu có) PostgreSQL phát hiện là deadlock;
   `@entrypoint` chạy lại cả lời gọi một lần, rồi 409 `CONFLICT_RETRY`.
   Duyệt, từ chối giao dịch khóa GateTransaction rồi Container, cùng chiều;
1c. khóa dòng WorkOrder (`select_for_update`), nhiều dòng thì theo id tăng dần
   (`operations.services`, story 4.2 phần A; AD-28): trước khóa block. Lệnh mới tạo
   (chưa transaction nào khác thấy) không cần khóa. Lệnh có id chỉ biết sau khi kiểm
   (`orphaned`, lệnh nhận CASCADE, lệnh `revalidate` báo; story 4.2 phần B; các bước
   chuỗi đảo bị hủy theo lệnh được phục vụ, `_cancel_serving_chain`) khóa sau các khóa
   khác bằng `FOR UPDATE NOWAIT`: bận thì `@entrypoint` chạy lại cả lời gọi;
1d. khóa dòng OptimizationJob (`select_for_update`; `optimization.services`, story 5.2
   phần A): sau khóa dòng WorkOrder, trước khóa block. Đánh dấu job quá hạn hàng loạt
   dùng `SKIP LOCKED` (không chờ);
2. khóa block `(BLOCK, block_id)`, nhiều block thì theo id tăng dần
   (`yard.services.lock_blocks`);
3. khóa dòng Container (`select_for_update`), nhiều dòng thì theo id tăng dần
   (`containers.services.lock_containers`; mỗi lô import cờ hải quan, story 3.5, khóa
   block rồi dòng Container của mọi container trong file qua
   `yard.services.lock_containers_blocks`);
4. khóa dòng của `catalog`: dòng Equipment, rồi dòng Block, rồi dòng VesselVisit, mỗi
   loại theo id tăng dần (`catalog.services.lock_equipment_rows`,
   `lock_block_rtg_rows`, `lock_vessel_visit_row`; AD-28). Khóa Equipment `FOR SHARE`:
   chọn RTG lúc phát hành lệnh (`catalog.services.share_block_rtgs`, story 4.2 phần
   B), "Chuyển RTG" (`share_equipment_rows`, story 4.8), và chọn RTG khi tính lại RTG
   trong hook của story 4.10 (xem dưới: lúc đó đã giữ `FOR UPDATE` dòng Equipment
   khác);
5. khóa `ADMIN_SET` sau cùng.
Khóa dòng khác (vd. dòng User) đứng trước `ADMIN_SET`. Khóa dòng WorkOrder (Epic 4,
bước 1c) và VesselPlan (Epic 6, ngay trước WorkOrder) đứng trước khóa block (AD-28),
nên cũng trước bước 4.

Hook phản ứng chạy khi đang giữ khóa dòng `catalog` (bước 4), nên không được lấy khóa
nào đứng trước nó: `(RTG_ASSIGNMENT, 0)`, `(BLOCK, id)`, khóa dòng lệnh / Container,
VesselPlan, WorkOrder. Cần các khóa đó thì lấy trong hàm lõi, trước khóa dòng
`catalog`:
- `operations.services.after_rtg_status_change`, `after_rtg_blocks_change` (story
  4.10, tính lại RTG của lệnh chưa bắt đầu): `set_equipment_status_core` và
  `assign_rtg_blocks_core` lấy `(RTG_ASSIGNMENT, 0)`, rồi khóa dòng các lệnh đọc được
  của tập cần tính lại (`FOR UPDATE`, id tăng), trước
  `catalog.services.lock_equipment_rows`. Sau khi ghi `catalog`, hàm lõi đọc lại tập
  lệnh và khóa phần mới xuất hiện bằng `FOR UPDATE NOWAIT` (như lệnh có id chỉ biết sau
  khi kiểm, bước 1c), rồi gọi hook với các lệnh đã khóa. Hook chỉ khóa thêm Equipment
  `FOR SHARE` khi chọn RTG; không cần khóa block hay Container vì đổi RTG không chạm
  claim của `yard`. Hai chỗ lệch thứ tự có chủ ý, kèm lý do không deadlock hiện nay:
  - khóa WorkOrder NOWAIT sau khóa Equipment (lượt hai): NOWAIT không chờ, dòng bận
    thì báo lỗi ngay và `@entrypoint` chạy lại cả lời gọi, nên không có vòng chờ;
  - hook đang giữ `FOR UPDATE` một (hoặc vài) dòng Equipment lại khóa `FOR SHARE` dòng
    Equipment của RTG khác (có thể id nhỏ hơn), trái thứ tự id tăng. Không tạo vòng chờ
    vì: đổi trạng thái và gán block (hai đường duy nhất khóa `FOR UPDATE` nhiều dòng
    Equipment hoặc khóa thêm sau Equipment) chạy lần lượt nhờ `(RTG_ASSIGNMENT, 0)`;
    đường ghi Equipment còn lại (`update_equipment_core`, sửa mã) khóa đúng một dòng và
    không khóa gì sau đó; phát hành và "Chuyển RTG" chỉ khóa `FOR SHARE` một RTG, và
    `FOR SHARE` không chặn `FOR SHARE`. Đường mới nào khóa `FOR UPDATE` Equipment rồi
    chờ khóa khác mà không lấy `(RTG_ASSIGNMENT, 0)` thì phải xét lại điều này;
- `operations.services.after_vessel_schedule_change` (story 6.6 phần A, kế hoạch thay
  thế): hook chạy dưới khóa dòng VesselVisit nhưng cần VesselPlan, WorkOrder, block và
  Container. Vì vậy `update_vessel_visit_core` (D4) và `commit_row` của import tàu/
  chuyến, khi lần sửa đổi ETA hay cut-off (so với dòng chuyến đọc không khóa), khóa
  trước theo đúng thứ tự trên qua `operations.prelock_visit_plans`: các kế hoạch còn
  sống của chuyến (id tăng), mọi WorkOrder của chúng (id tăng), rồi block và dòng
  Container của các lệnh chưa bắt đầu (`yard.lock_containers_blocks`), rồi mới tới
  `catalog.services.lock_vessel_visit_row`. Sửa trường khác không khóa thêm gì. Dòng
  chuyến đã khóa cho thấy ETA/cut-off đổi mà chưa khóa trước, hay hook thấy một kế
  hoạch còn sống ngoài tập đã khóa: 409 `CONFLICT_RETRY`. Duyệt kế hoạch thay thế
  (`operations.approve_replacement_core`) khóa kế hoạch cũ và kế hoạch thay thế (id
  tăng), rồi mọi WorkOrder của cả hai (id tăng), rồi block (kể cả block của ô đề xuất)
  và dòng Container. Import tàu/chuyến ghi mọi dòng trong một transaction nên dòng sau
  có thể khóa block sau Container của dòng trước; vòng chờ (nếu có) thì PostgreSQL báo
  deadlock và `@entrypoint` chạy lại cả lần ghi.
- Hủy chuyến (`operations.cancel_vessel_visit_core`, story 6.6 phần B) không qua hook
  nhưng cũng ghi `catalog` sau cùng: đọc không khóa các lượt `EXPECTED` của chuyến, rồi
  khóa các kế hoạch còn sống của chuyến (id tăng), mọi WorkOrder của chúng (id tăng),
  rồi block và dòng Container của các lệnh sẽ hủy cùng các lượt `EXPECTED` đó trong một
  lần `yard.lock_containers_blocks` (`lock_vessel_visit_plans(extra_container_ids=…)`),
  rồi `catalog.services.lock_vessel_visit_row`. Hủy từng lệnh (`cancel_order_core`) và
  `VOID` từng lượt khóa lại các dòng đã giữ thì không chờ. Dưới khóa dòng chuyến, tập kế
  hoạch còn sống khác tập đã khóa hay có lượt `EXPECTED` mới: 409 `CONFLICT_RETRY`.

Hai ngoại lệ có chủ ý:
- bản ghi `IdempotencyRecord` (AD-26) được giành bằng câu lệnh đầu tiên của
  transaction, trước mọi khóa trên: nó chỉ chặn yêu cầu cùng người gửi, cùng thao
  tác, cùng key, mà yêu cầu đó cũng giành bản ghi này trước khi lấy khóa nào khác,
  nên không tạo vòng chờ;
- lần nạp cấu hình mặc định (`yard.services.load_default_blocks_core`) tạo dòng Block
  mới rồi mới lấy khóa `(BLOCK, id)`: id chỉ có sau khi tạo, và dòng mới chưa
  transaction nào khác thấy trước khi commit, nên không ai chờ được trên nó.
"""

from __future__ import annotations

from enum import IntEnum
from enum import unique

from django.db import connection

from mis.common.entrypoint import require_transaction

# Khóa của `pg_advisory_xact_lock(int, int)` là hai số nguyên 32 bit có dấu.
_INT4_MIN = -(2**31)
_INT4_MAX = 2**31 - 1


@unique
class LockNamespace(IntEnum):
    """Số đầu của khóa advisory: mỗi loại tài nguyên một số, không đổi số đã dùng.

    `@unique`: hai tên trùng số là lỗi ngay lúc import (không thành bí danh âm thầm).
    """

    # Tập Điều độ/Quản trị còn hoạt động; khóa `(ADMIN_SET, 0)` trước khi đổi vai trò
    # hoặc khóa một Điều độ/Quản trị rồi đếm lại (AD-17).
    ADMIN_SET = 1
    # Một block, key là id của Block (story 2.1): sửa bố cục, và từ story 2.5 mọi thao
    # tác gán ô trong block. Lấy trước khi đọc dữ liệu của block (AD-17).
    BLOCK = 2
    # Việc gán RTG phụ trách block, key luôn 0 (story 2.2): mọi lần gán chạy lần lượt.
    # Lấy trước khi đọc RTG phụ trách của các block (`operations.services`).
    RTG_ASSIGNMENT = 3
    # Việc cấp API key, key luôn 0 (story 7.1): mọi lần cấp chạy lần lượt, để kiểm "phạm
    # vi đã có key đang hoạt động" rồi mới tạo key. Không lấy cùng khóa nào khác.
    API_KEY_ISSUE = 4


def advisory_xact_lock(namespace: LockNamespace, key: int) -> None:
    """Lấy khóa advisory `(namespace, key)` tới hết transaction hiện tại (chờ nếu bận).

    Ngoài transaction là AssertionError (khóa sẽ nhả ngay sau câu lệnh, không giữ được
    gì). `key` ngoài khoảng int4 là ValueError.
    """
    require_transaction()
    if not _INT4_MIN <= key <= _INT4_MAX:
        msg = f"Khóa advisory phải nằm trong khoảng int4, nhận {key}."
        raise ValueError(msg)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s::int4, %s::int4)",
            [int(namespace), key],
        )
