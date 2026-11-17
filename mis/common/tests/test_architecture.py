"""Luật kiến trúc AD-29: khóa ngoại chéo module chỉ trỏ xuôi mũi tên AD-4.

Mọi FK/O2O/M2M giữa hai app `mis` khác nhau phải trỏ xuôi mũi tên: app A được có khóa
ngoại tới app B khi và chỉ khi A được import B (`common` thì ai cũng được trỏ tới).
Khóa ngoại tới `identity` (User, Company) vì thế hợp lệ từ mọi module nghiệp vụ, nhưng
không từ `audit` hay `common` (sổ nhật ký không FK, AD-4/AD-10).

Bảng mũi tên không chép ở đây: đọc lại từ các hợp đồng `protected` của import-linter
trong pyproject.toml (`[tool.importlinter]`), nơi duy nhất khai mũi tên AD-4.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from django.apps import apps
from django.conf import settings
from django.db import models
from django.test.utils import isolate_apps

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Iterable
    from collections.abc import Mapping

PYPROJECT = Path(settings.BASE_DIR) / "pyproject.toml"
MIS_PREFIX = "mis."
# Module duy nhất không có hợp đồng `protected`: mọi module được import nó (AD-4).
UNPROTECTED_MODULE = "mis.common"


def load_allowed_importers() -> dict[str, frozenset[str]]:
    """Module được bảo vệ -> các module được import nó, lấy từ hợp đồng `protected`.

    Module có mặt trong nhiều hợp đồng thì lấy giao (phải qua mọi hợp đồng).
    """
    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    allowed: dict[str, frozenset[str]] = {}
    for contract in config["tool"]["importlinter"]["contracts"]:
        if contract["type"] != "protected":
            continue
        importers = frozenset(contract["allowed_importers"])
        for module in contract["protected_modules"]:
            allowed[module] = allowed.get(module, importers) & importers
    return allowed


def find_backward_relations(
    model_classes: Iterable[type[models.Model]],
    allowed_importers: Mapping[str, frozenset[str]],
) -> list[str]:
    """Liệt kê khóa ngoại ngược mũi tên, mỗi dòng nêu model, field và luật bị phá."""
    violations = []
    for model in model_classes:
        meta = model._meta  # noqa: SLF001
        source = meta.app_config.name
        if not source.startswith(MIS_PREFIX):
            continue
        # local_*: field khai trên chính model này (gồm field kế thừa từ lớp abstract).
        for field in [*meta.local_fields, *meta.local_many_to_many]:
            target_model = field.related_model
            if target_model is None:
                continue
            target_meta = target_model._meta  # noqa: SLF001
            target = target_meta.app_config.name
            unrestricted = {source, UNPROTECTED_MODULE}
            if not target.startswith(MIS_PREFIX) or target in unrestricted:
                continue
            if source in allowed_importers.get(target, frozenset()):
                continue
            violations.append(
                f"{meta.label}.{field.name} ({type(field).__name__}) -> "
                f"{target_meta.label}: {source} không được import {target} "
                "theo mũi tên AD-4, nên khóa ngoại này đi ngược (AD-29). "
                f"Lưu `{field.name}_id` bigint trơn (không khóa ngoại) "
                "cùng mã nghiệp vụ.",
            )
    return violations


def test_arrow_table_covers_every_mis_app_except_common():
    """Mỗi app `mis` trừ common có một hợp đồng `protected` trong pyproject.toml."""
    mis_apps = {
        config.name
        for config in apps.get_app_configs()
        if config.name.startswith(MIS_PREFIX)
    }

    assert set(load_allowed_importers()) == mis_apps - {UNPROTECTED_MODULE}


def test_cross_app_relations_follow_arrows():
    violations = find_backward_relations(apps.get_models(), load_allowed_importers())

    assert violations == [], "Khóa ngoại ngược mũi tên AD-4 (AD-29):\n" + "\n".join(
        violations,
    )


def _foreign_key(to: type[models.Model]) -> models.Field:
    return models.ForeignKey(to, on_delete=models.CASCADE)


def _one_to_one(to: type[models.Model]) -> models.Field:
    return models.OneToOneField(to, on_delete=models.CASCADE)


def _many_to_many(to: type[models.Model]) -> models.Field:
    return models.ManyToManyField(to)


@pytest.mark.parametrize(
    "make_field",
    [_foreign_key, _one_to_one, _many_to_many],
    ids=["ForeignKey", "OneToOneField", "ManyToManyField"],
)
def test_backward_relation_between_throwaway_models_is_caught(
    make_field: Callable[[type[models.Model]], models.Field],
):
    """Cặp model giả trong registry riêng, gắn nhãn `yard` và `containers`.

    yard -> containers là xuôi mũi tên; containers -> yard là ngược.
    """
    with isolate_apps("mis.containers", "mis.yard"):

        class Box(models.Model):  # noqa: DJ008
            class Meta:
                app_label = "containers"

        class Slot(models.Model):  # noqa: DJ008
            box = make_field(Box)

            class Meta:
                app_label = "yard"

        class Seal(models.Model):  # noqa: DJ008
            slot = make_field(Slot)

            class Meta:
                app_label = "containers"

        allowed = load_allowed_importers()
        violations = find_backward_relations([Box, Slot, Seal], allowed)

    assert len(violations) == 1, violations
    assert violations[0].startswith("containers.Seal.slot ")
    assert "-> yard.Slot:" in violations[0]


@pytest.mark.parametrize(
    ("source_label", "target_label", "is_flagged"),
    [
        ("audit", "identity", True),
        ("catalog", "identity", False),
        ("yard", "common", False),
    ],
    ids=["audit-identity-nguoc", "catalog-identity-xuoi", "yard-common-xuoi"],
)
def test_relation_to_shared_modules_follows_arrow_table(
    source_label: str,
    target_label: str,
    is_flagged: bool,  # noqa: FBT001
):
    """identity và common không có ngoại lệ riêng: theo đúng bảng mũi tên."""
    with isolate_apps(f"mis.{source_label}", f"mis.{target_label}"):

        class Target(models.Model):  # noqa: DJ008
            class Meta:
                app_label = target_label

        class Source(models.Model):  # noqa: DJ008
            target = models.ForeignKey(Target, on_delete=models.CASCADE)

            class Meta:
                app_label = source_label

        allowed = load_allowed_importers()
        violations = find_backward_relations([Target, Source], allowed)

    assert bool(violations) is is_flagged, violations
