from mis.common.actors import SYSTEM
from mis.common.actors import ActorKind
from mis.common.roles import Role


def test_roles_are_the_five_of_the_prd_with_vietnamese_labels():
    assert {role.value: role.label for role in Role} == {
        "CUSTOMER": "Khách hàng",
        "GATE": "GATE",
        "RTG_OPERATOR": "Lái RTG",
        "DISPATCHER_ADMIN": "Điều độ/Quản trị",
        "MANAGER": "Quản lý",
    }


def test_choices_follow_declaration_order():
    assert [value for value, _ in Role.choices()] == [
        "CUSTOMER",
        "GATE",
        "RTG_OPERATOR",
        "DISPATCHER_ADMIN",
        "MANAGER",
    ]


def test_system_actor_has_no_id():
    assert SYSTEM.kind == ActorKind.SYSTEM
    assert SYSTEM.id is None
