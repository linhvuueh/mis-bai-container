"""Luật thuần của sổ nhật ký (mis/audit/rules/), không cần CSDL."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from typing import Any

import pytest

from mis.audit.models import AuditEntry
from mis.audit.rules import entries
from mis.audit.rules import filters
from mis.common.actors import ActorKind


def check(**overrides: Any) -> list[str]:
    values: dict[str, Any] = {
        "actor_kind": ActorKind.USER,
        "actor_id": 7,
        "label": "milo",
        "action": "USER_CREATE",
        "object_type": "User",
        "object_code": "milo",
        "before": None,
        "after": {"role": "GATE", "must_change_password": True},
        "reason": "",
    }
    values.update(overrides)
    return entries.check_entry(**values)


def test_valid_entry_has_no_problem():
    assert check() == []
    assert check(before={"must_change_password": True}, reason="x" * 500) == []
    assert check(actor_kind=ActorKind.SYSTEM, actor_id=None, label=None) == []


@pytest.mark.parametrize(
    ("field", "constant"),
    [
        ("action", entries.ACTION_MAX_LENGTH),
        ("object_type", entries.OBJECT_TYPE_MAX_LENGTH),
        ("object_code", entries.OBJECT_CODE_MAX_LENGTH),
        ("actor_label", entries.ACTOR_LABEL_MAX_LENGTH),
        ("reason", entries.REASON_MAX_LENGTH),
    ],
)
def test_length_constants_match_the_model(field, constant):
    assert AuditEntry._meta.get_field(field).max_length == constant  # noqa: SLF001


@pytest.mark.parametrize(
    "action",
    ["USER_CREATE", "USER_INITIAL_PASSWORD_SET", "WORK_ORDER_APPROVE", "API_KEY_ISSUE"],
)
def test_entity_verb_actions_are_accepted(action):
    assert check(action=action) == []


@pytest.mark.parametrize(
    "action",
    ["", "USER", "user_create", "User_Create", "USER-CREATE", "USER_", "_CREATE"],
)
def test_action_must_be_upper_case_entity_verb(action):
    problems = check(action=action)

    assert len(problems) == 1
    assert "ENTITY_VERB" in problems[0]


@pytest.mark.parametrize(
    ("overrides", "name", "max_length"),
    [
        ({"action": "USER_" + "X" * 60}, "action", entries.ACTION_MAX_LENGTH),
        ({"object_type": "U" * 65}, "object_type", entries.OBJECT_TYPE_MAX_LENGTH),
        ({"object_code": "m" * 151}, "object_code", entries.OBJECT_CODE_MAX_LENGTH),
        ({"label": "m" * 151}, "label", entries.ACTOR_LABEL_MAX_LENGTH),
        ({"reason": "ấ" * 501}, "reason", entries.REASON_MAX_LENGTH),
    ],
    ids=["action", "object_type", "object_code", "actor_label", "reason"],
)
def test_text_longer_than_its_column_is_refused(overrides, name, max_length):
    problems = check(**overrides)

    assert len(problems) == 1
    assert name in problems[0]
    assert f"tối đa {max_length}" in problems[0]


def test_text_exactly_at_its_column_length_is_accepted():
    assert (
        check(
            action="USER_" + "X" * 59,
            object_type="U" * 64,
            object_code="m" * 150,
            label="m" * 150,
        )
        == []
    )


# ---------------------------------------------------------------------------
# Khóa cấm.
# ---------------------------------------------------------------------------

FORBIDDEN_VARIANTS = [
    # Mật khẩu, token, bí mật (mảnh cấm).
    "password",
    "new_password",
    "current_password",
    "password_confirm",
    "newPassword",
    "Password",
    "access_token",
    "refresh_token",
    "client_secret",
    # Đuôi cấm.
    "customer_name",
    "driverName",
    "display_name",
    "contact_email",
    "driver_phone",
    "truck_plate",
    # Khóa cấm.
    "name",
    "email",
    "mobile",
    "phone",
    "phone_number",
    "cccd",
    "cmnd",
    "ho_ten",
    "so_dien_thoai",
    "bien_so",
    "plate",
    "api_key",
    # Dạng viết khác của cùng một khóa.
    "Driver-Name",
    "driver name",
]


@pytest.mark.parametrize("key", FORBIDDEN_VARIANTS)
def test_forbidden_key_variants_are_refused(key):
    problems = check(after={key: "x"})

    assert len(problems) == 1
    assert "dữ liệu cá nhân" in problems[0]
    assert f"after.{key}" in problems[0]


@pytest.mark.parametrize(
    "key",
    [
        "must_change_password",  # ALLOWED_KEYS
        "vessel_name",  # ALLOWED_KEYS: tên tàu, không phải tên người
        "username",  # tên đăng nhập là định danh
        "role",
        "user_id",
        "object_code",
        "version",
    ],
)
def test_allowed_keys_pass(key):
    assert check(before={key: "x"}) == []


def test_allowlist_is_explicit():
    assert set(entries.ALLOWED_KEYS) == {"must_change_password", "vessel_name"}
    assert entries.is_forbidden_key("must_change_passwords")
    # Ngoại lệ đúng khóa, không mở cả đuôi `_name`.
    assert entries.is_forbidden_key("vessel_owner_name")


@pytest.mark.parametrize(
    "after",
    [
        {"driver": {"name": "Nguyễn Thanh Trúc"}},  # khóa lồng
        {"visits": [{"plate": "51C-123.45"}]},  # trong danh sách
    ],
    ids=["long-nhau", "trong-danh-sach"],
)
def test_nested_forbidden_keys_are_refused(after):
    problems = check(after=after)

    assert len(problems) == 1
    assert "dữ liệu cá nhân" in problems[0]


def test_forbidden_problem_names_every_path_in_before_and_after():
    problems = check(
        before={"email": "a@b.c", "role": "GATE"},
        after={"driver": {"name": "A", "phone": "090"}},
    )

    assert len(problems) == 2  # noqa: PLR2004
    assert "before.email" in problems[0]
    assert "after.driver.name" in problems[1]
    assert "after.driver.phone" in problems[1]


def test_normalize_key():
    assert entries.normalize_key("driverName") == "driver_name"
    assert entries.normalize_key("newPassword") == "new_password"
    assert entries.normalize_key("Driver-Name") == "driver_name"
    assert entries.normalize_key("so dien thoai") == "so_dien_thoai"


# ---------------------------------------------------------------------------
# before/after phải là dict mã hóa được bằng JSON.
# ---------------------------------------------------------------------------


def test_before_and_after_must_be_dicts():
    problems = check(before=["role"], after="GATE")

    assert problems == [
        "before phải là dict JSON hoặc None.",
        "after phải là dict JSON hoặc None.",
    ]


@pytest.mark.parametrize(
    "value",
    [datetime(2026, 11, 23, tzinfo=UTC), {"GATE", "MANAGER"}],
    ids=["datetime", "set"],
)
def test_values_json_cannot_encode_are_refused(value):
    problems = check(after={"changed_at": value})

    assert len(problems) == 1
    assert "JSON không mã hóa được" in problems[0]


# ---------------------------------------------------------------------------
# Tác nhân.
# ---------------------------------------------------------------------------


def test_object_type_must_not_be_blank():
    assert check(object_type=" ") == ["object_type không được rỗng."]


@pytest.mark.parametrize("label", [None, "", "  "])
@pytest.mark.parametrize("kind", [ActorKind.USER, ActorKind.API_KEY])
def test_user_and_api_key_actors_need_a_label(kind, label):
    problems = check(actor_kind=kind, label=label)

    assert len(problems) == 1
    assert "label" in problems[0]


@pytest.mark.parametrize("kind", [ActorKind.USER, ActorKind.API_KEY])
def test_user_and_api_key_actors_need_an_id(kind):
    assert check(actor_kind=kind, actor_id=None) == [f"Tác nhân {kind} phải có id."]


def test_system_actor_has_no_id():
    problems = check(actor_kind=ActorKind.SYSTEM, actor_id=7, label=None)

    assert problems == ["Tác nhân SYSTEM không có id."]


def test_actor_label():
    assert entries.actor_label(ActorKind.SYSTEM, None) == "Hệ thống"
    assert entries.actor_label(ActorKind.SYSTEM, "bo-qua") == "Hệ thống"
    assert entries.actor_label(ActorKind.USER, "milo") == "milo"
    assert entries.actor_label(ActorKind.API_KEY, "unity") == "unity"
    assert entries.actor_label(ActorKind.USER, None) is None


def test_all_problems_are_listed_together():
    problems = check(
        actor_id=None,
        label=None,
        action="sai",
        object_type="",
        after={"password": "x"},
        reason="x" * 501,
    )

    assert len(problems) == 6  # noqa: PLR2004


# ---------------------------------------------------------------------------
# Bộ lọc danh sách (rules/filters.py).
# ---------------------------------------------------------------------------

T0 = datetime(2026, 11, 23, 8, 0, tzinfo=UTC)


def check_filters(**overrides: Any) -> dict[str, list[str]]:
    values: dict[str, Any] = {
        "actor_kind": None,
        "actor_id": None,
        "object_type": None,
        "object_id": None,
        "from_": None,
        "to": None,
    }
    values.update(overrides)
    return filters.check_filters(**values)


def test_filters_without_ambiguity_pass():
    assert check_filters() == {}
    assert check_filters(actor_kind=ActorKind.USER, actor_id=5) == {}
    assert check_filters(object_type="User", object_id=5) == {}
    assert check_filters(actor_kind=ActorKind.SYSTEM, object_type="User") == {}
    assert check_filters(from_=T0, to=T0.replace(hour=9)) == {}


def test_ambiguous_filters_are_reported_by_field():
    assert check_filters(actor_id=5, object_id=5, from_=T0, to=T0) == {
        "actor_kind": [filters.ACTOR_KIND_REQUIRED],
        "object_type": [filters.OBJECT_TYPE_REQUIRED],
        "to": [filters.TO_NOT_AFTER_FROM],
    }
