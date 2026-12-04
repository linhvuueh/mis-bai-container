"""Sổ đăng ký việc dọn của `worker-tasks` (`mis/common/purges.py`, story 5.3 phần A).

Mỗi test chạy trên bản sao của sổ đăng ký thật (`_PURGES`) và trả lại nguyên sổ sau
test, để việc dọn ảnh gate do `GateConfig.ready()` đăng ký vẫn còn cho các test khác.
"""

from __future__ import annotations

import pytest
from django.db import transaction

from mis.common import purges

NAME = "test_purges_viec_don"


def count_one() -> int:
    return 1


@pytest.fixture(autouse=True)
def _registry(monkeypatch):
    monkeypatch.setattr(purges, "_PURGES", dict(purges._PURGES))  # noqa: SLF001
    purges.register(NAME)(count_one)


def test_registering_the_same_function_twice_is_harmless():
    assert purges.register(NAME)(count_one) is count_one


def test_registering_another_function_under_a_taken_name_is_an_error():
    def other() -> int:
        return 0

    with pytest.raises(ValueError, match=NAME):
        purges.register(NAME)(other)
    assert purges._PURGES[NAME] is count_one  # noqa: SLF001


@pytest.mark.parametrize("name", ["", " ", "gate photos", " gate_photos", "a\tb"])
def test_register_rejects_blank_or_padded_names(name: str):
    with pytest.raises(ValueError, match="Tên việc dọn"):
        purges.register(name)


def test_run_registered_outside_a_transaction_is_an_error():
    with pytest.raises(AssertionError, match="transaction"):
        purges.run_registered()


@pytest.mark.django_db
def test_run_registered_returns_each_count_by_name(monkeypatch):
    monkeypatch.setattr(purges, "_PURGES", {NAME: count_one})

    with transaction.atomic():
        assert purges.run_registered() == {NAME: 1}


def test_registry_is_restored_after_each_test():
    """Việc dọn ảnh gate (GateConfig.ready()) vẫn còn trong sổ thật."""
    assert "gate_photos" in purges._PURGES  # noqa: SLF001
