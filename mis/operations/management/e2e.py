"""Tiền tố số container của dữ liệu e2e, dùng chung cho các lệnh dev đặt và dọn e2e.

Số lưu liền, chữ hoa; mã chủ sở hữu giả (`EZ?`, loại `U`) không trùng seed demo
(TCX/MIN/VNL) hay dữ liệu thật. Một nơi duy nhất để các lệnh không lệch nhau.
"""

# `seed_e2e_containers`: container cố định cho test API thật của D2, D7.
SEED_PREFIX = "EZEU"
# Giao dịch cổng do test K1/K2/G1 đăng ký (`frontend/e2e/giao-dich.spec.ts`,
# `cho-duyet.spec.ts`); `reset_e2e_gate_transactions` dọn theo doanh nghiệp e2e.
GATE_PREFIX = "EZGU"
# Import container của D8 (`reset_e2e_containers`, phần 1).
IMPORT_PREFIX = "EZIU"
# Import tồn bãi của D8 (`reset_e2e_containers`, phần 2).
INVENTORY_PREFIX = "EZYU"

CONTAINER_PREFIXES = (SEED_PREFIX, GATE_PREFIX, IMPORT_PREFIX, INVENTORY_PREFIX)
