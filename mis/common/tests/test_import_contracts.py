"""Hợp đồng import-linter trong pyproject.toml: nhất quán và còn bắt được vi phạm.

Không sửa file nào. Đồ thị import thật dựng bằng grimp như `lint-imports` (một lần cho
cả module); hợp đồng nạp qua chính import-linter (`importlinter.api.read_configuration`
và các lớp hợp đồng có sẵn), không viết lại logic kiểm. Import vi phạm được tiêm vào
bản sao của đồ thị.

Những gì được ghim (đúng như các bảng bên dưới, không hơn):
- Mọi hợp đồng KEPT trên code hiện tại.
- BROKEN_CASES: mỗi import tiêm phá đúng hợp đồng nêu tên.
  - ad2-rules-khong-django: rules -> django, rules -> ninja,
    rules -> mis.common.services (gián tiếp, vì mis.common.services import django).
  - ad2-lop: rules -> services của cùng app.
  - ad2-api-khong-orm: api -> models và schemas -> models.
  - mis-khong-import-config: rules -> config.
  - Mỗi hợp đồng `protected` (AD-4): ít nhất một module không được phép import nó (test
    riêng bắt buộc điều này). Các importer bị cấm khác không được ghim từng cái.
- KEPT_CASES: mỗi import tiêm hợp lệ theo lớp và mũi tên không phá hợp đồng nào.
- Cấu hình viết tay nhất quán: `containers` của ad2-lop đúng bằng các app `mis` trong
  registry; mọi hợp đồng cùng một danh sách `ignore_imports`; không module nào nằm trong
  `protected_modules` của hai hợp đồng.

Không ghim: luật AD-4 "chỉ gọi services hoặc hàm truy vấn công khai, không đọc ORM của
module khác" (import-linter chỉ thấy chiều import; phần này để code review).
"""

from __future__ import annotations

import copy
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING

import grimp
import pytest
from django.apps import apps
from django.conf import settings
from importlinter import api as importlinter_api
from importlinter.contracts.forbidden import ForbiddenContract
from importlinter.contracts.layers import LayersContract
from importlinter.contracts.protected import ProtectedContract

if TYPE_CHECKING:
    from importlinter import Contract

PYPROJECT = Path(settings.BASE_DIR) / "pyproject.toml"
MIS_PREFIX = "mis."

# Loại hợp đồng dùng trong pyproject.toml -> lớp có sẵn của import-linter 2.16.
CONTRACT_CLASSES: dict[str, type[Contract]] = {
    "forbidden": ForbiddenContract,
    "layers": LayersContract,
    "protected": ProtectedContract,
}

# (importer, imported, id hợp đồng phải bị phá)
BROKEN_CASES = [
    ("mis.yard.rules", "django", "ad2-rules-khong-django"),
    ("mis.yard.rules", "ninja", "ad2-rules-khong-django"),
    ("mis.yard.rules", "mis.common.services", "ad2-rules-khong-django"),
    ("mis.yard.rules", "mis.yard.services", "ad2-lop"),
    ("mis.yard.api", "mis.yard.models", "ad2-api-khong-orm"),
    ("mis.gate.schemas", "mis.gate.models", "ad2-api-khong-orm"),
    ("mis.yard.rules", "config", "mis-khong-import-config"),
    ("mis.common.services", "mis.audit", "ad4-audit"),
    ("mis.audit.services", "mis.identity", "ad4-identity"),
    ("mis.identity.services", "mis.catalog", "ad4-catalog"),
    ("mis.catalog.services", "mis.containers", "ad4-containers"),
    ("mis.catalog.services", "mis.yard", "ad4-yard"),
    ("mis.containers.services", "mis.yard", "ad4-yard"),
    ("mis.gate.services", "mis.yard", "ad4-yard"),
    ("mis.yard.services", "mis.optimization", "ad4-optimization"),
    ("mis.optimization.services", "mis.operations", "ad4-operations"),
    ("mis.operations.services", "mis.gate", "ad4-gate"),
    ("mis.gate.services", "mis.reporting", "ad4-reporting"),
]

# (importer, imported) hợp lệ: không hợp đồng nào được bị phá.
KEPT_CASES = [
    ("mis.yard.services", "mis.containers.services"),
    ("mis.reporting.services", "mis.yard.models"),
    ("mis.yard.api", "mis.yard.services"),
]


def _flag(session_options: dict, key: str) -> bool:
    # Như lint-imports: trình đọc TOML của import-linter đổi bool thành "True"/"False".
    return session_options.get(key) in {"True", "true"}


def _case_id(case: tuple[str, ...]) -> str:
    return " -> ".join(case[:2])


@pytest.fixture(scope="module")
def configuration() -> dict:
    return importlinter_api.read_configuration(str(PYPROJECT))


@pytest.fixture(scope="module")
def contract_options(configuration) -> dict[str, dict]:
    return {options["id"]: options for options in configuration["contracts_options"]}


@pytest.fixture(scope="module")
def import_graph(configuration) -> grimp.ImportGraph:
    """Đồ thị import thật, dựng một lần cho cả module, cùng tham số với lint-imports."""
    session_options = configuration["session_options"]
    return grimp.build_graph(
        *session_options["root_packages"],
        include_external_packages=_flag(session_options, "include_external_packages"),
        exclude_type_checking_imports=_flag(
            session_options,
            "exclude_type_checking_imports",
        ),
        cache_dir=None,
    )


@pytest.fixture(scope="module")
def contracts(configuration) -> dict[str, Contract]:
    """Hợp đồng theo `id`, khởi tạo bằng lớp của import-linter từ pyproject.toml."""
    result = {}
    for options in configuration["contracts_options"]:
        contract_class = CONTRACT_CLASSES.get(options["type"])
        if contract_class is None:
            pytest.fail(
                f"Hợp đồng {options['id']} dùng loại '{options['type']}' chưa có trong "
                "CONTRACT_CLASSES của test này.",
            )
        result[options["id"]] = contract_class(
            name=options["name"],
            session_options=configuration["session_options"],
            contract_options=options,
        )
    return result


def _is_kept(contract: Contract, graph: grimp.ImportGraph) -> bool:
    # Như lint-imports: mỗi hợp đồng kiểm trên bản sao, vì nó gỡ import được bỏ qua
    # ra khỏi đồ thị.
    return contract.check(copy.deepcopy(graph), verbose=False).kept


def _broken_names(contracts: dict[str, Contract], graph: grimp.ImportGraph) -> list:
    return [c.name for c in contracts.values() if not _is_kept(c, graph)]


def _with_import(graph: grimp.ImportGraph, importer: str, imported: str):
    """Bản sao của đồ thị có thêm một import; module `mis` phải có sẵn (bắt đổi tên)."""
    internal = {m for m in (importer, imported) if m.startswith(MIS_PREFIX)}
    missing = internal - graph.modules
    assert not missing, f"Module không có trong đồ thị (đổi tên?): {sorted(missing)}"
    result = copy.deepcopy(graph)
    if imported not in result.modules:
        # Gói ngoài chưa ai import: thêm như lint-imports dựng gói ngoài (squashed).
        result.add_module(imported, is_squashed=True)
    result.add_import(
        importer=importer,
        imported=imported,
        line_number=1,
        line_contents=f"import {imported}  # import tiêm từ test",
    )
    return result


def test_every_contract_is_kept_on_current_code(contracts, import_graph):
    assert contracts, "Không đọc được hợp đồng nào từ pyproject.toml."
    broken = _broken_names(contracts, import_graph)
    assert broken == [], f"Hợp đồng bị phá trên code hiện tại: {broken}"


@pytest.mark.parametrize(
    ("importer", "imported", "contract_id"),
    BROKEN_CASES,
    ids=[_case_id(case) for case in BROKEN_CASES],
)
def test_injected_import_breaks_contract(
    contracts,
    import_graph,
    importer,
    imported,
    contract_id,
):
    assert contract_id in contracts, f"Mất hợp đồng {contract_id} trong pyproject.toml"
    contract = contracts[contract_id]
    assert _is_kept(contract, import_graph), f"{contract.name} đã bị phá trước khi tiêm"

    graph = _with_import(import_graph, importer, imported)

    assert not _is_kept(contract, graph), (
        f"{contract.name} không bắt được import {importer} -> {imported}: "
        "hợp đồng đã bị nới lỏng trong pyproject.toml."
    )


@pytest.mark.parametrize(
    ("importer", "imported"),
    KEPT_CASES,
    ids=[_case_id(case) for case in KEPT_CASES],
)
def test_allowed_import_keeps_every_contract(
    contracts,
    import_graph,
    importer,
    imported,
):
    graph = _with_import(import_graph, importer, imported)

    broken = _broken_names(contracts, graph)
    assert broken == [], f"Import hợp lệ {importer} -> {imported} bị chặn bởi: {broken}"


def test_indirect_case_still_goes_through_django(import_graph):
    """Ca rules -> mis.common.services chỉ có nghĩa khi module đó import django."""
    assert import_graph.find_shortest_chain("mis.common.services", "django"), (
        "mis.common.services không còn import django: chọn module khác cho ca "
        "gián tiếp trong BROKEN_CASES."
    )


def test_every_protected_contract_has_a_broken_case(contract_options):
    protected = {cid for cid, o in contract_options.items() if o["type"] == "protected"}
    covered = {contract_id for _, _, contract_id in BROKEN_CASES}

    assert protected - covered == set(), "Hợp đồng protected chưa có ca phá trong test"


def test_layers_contract_covers_every_mis_app(contract_options):
    mis_apps = {
        config.name
        for config in apps.get_app_configs()
        if config.name.startswith(MIS_PREFIX)
    }

    assert set(contract_options["ad2-lop"]["containers"]) == mis_apps


def test_every_contract_ignores_the_same_imports(contract_options):
    reference = contract_options["ad2-lop"].get("ignore_imports", [])
    different = sorted(
        cid
        for cid, options in contract_options.items()
        if options.get("ignore_imports", []) != reference
    )

    assert reference, "ad2-lop không có ignore_imports"
    assert different == [], f"ignore_imports khác ad2-lop ở: {different}"


def test_no_module_is_protected_twice(contract_options):
    counts = Counter(
        module
        for options in contract_options.values()
        if options["type"] == "protected"
        for module in options["protected_modules"]
    )

    assert [module for module, n in counts.items() if n > 1] == []
