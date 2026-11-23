from __future__ import annotations

from factory import Faker
from factory import LazyAttribute
from factory import Maybe
from factory import Sequence
from factory import SubFactory
from factory import post_generation
from factory.django import DjangoModelFactory

from mis.common.roles import Role
from mis.identity.models import Company
from mis.identity.models import User


class CompanyFactory(DjangoModelFactory[Company]):
    name = Faker("company")
    tax_code = Sequence(lambda n: f"{n:010d}")
    contact_person = Faker("name")
    contact_phone = Sequence(lambda n: f"09{n:08d}")

    class Meta:
        model = Company


class UserFactory(DjangoModelFactory[User]):
    username = Faker("user_name")
    email = Faker("email")
    name = Faker("name")
    # Model không có vai trò mặc định; factory chọn sẵn để test ngắn gọn.
    role = Role.DISPATCHER_ADMIN
    # Khách hàng khi và chỉ khi có doanh nghiệp (CheckConstraint): tự tạo một doanh
    # nghiệp riêng cho tài khoản Khách hàng.
    company = Maybe(
        LazyAttribute(lambda user: user.role == Role.CUSTOMER),
        yes_declaration=SubFactory(CompanyFactory),
        no_declaration=None,
    )

    @post_generation
    def password(self: User, create: bool, extracted: str | None, **kwargs):  # noqa: FBT001
        password = (
            extracted
            if extracted
            else Faker(
                "password",
                length=42,
                special_chars=True,
                digits=True,
                upper_case=True,
                lower_case=True,
            ).evaluate(None, None, extra={"locale": None})
        )
        self.set_password(password)
        if create:
            self.save()

    class Meta:
        model = User
        django_get_or_create = ["username"]
        skip_postgeneration_save = True
