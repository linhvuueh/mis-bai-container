from http import HTTPStatus

from django.urls import reverse

from mis.common.roles import Role
from mis.identity.models import User
from mis.identity.tests.factories import CompanyFactory


class TestUserAdmin:
    def test_changelist(self, admin_client):
        url = reverse("admin:identity_user_changelist")
        response = admin_client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_search(self, admin_client):
        url = reverse("admin:identity_user_changelist")
        response = admin_client.get(url, data={"q": "test"})
        assert response.status_code == HTTPStatus.OK

    def test_add(self, admin_client):
        url = reverse("admin:identity_user_add")
        response = admin_client.get(url)
        assert response.status_code == HTTPStatus.OK

        response = admin_client.post(
            url,
            data={
                "username": "test",
                "role": Role.GATE,
                "password1": "My_R@ndom-P@ssw0rd",
                "password2": "My_R@ndom-P@ssw0rd",
            },
        )
        assert response.status_code == HTTPStatus.FOUND
        assert User.objects.get(username="test").role == Role.GATE

    def test_add_requires_role(self, admin_client):
        url = reverse("admin:identity_user_add")
        response = admin_client.post(
            url,
            data={
                "username": "test",
                "password1": "My_R@ndom-P@ssw0rd",
                "password2": "My_R@ndom-P@ssw0rd",
            },
        )
        assert response.status_code == HTTPStatus.OK
        assert "role" in response.context["adminform"].form.errors
        assert not User.objects.filter(username="test").exists()

    def test_add_customer_with_a_company(self, admin_client):
        company = CompanyFactory.create()
        url = reverse("admin:identity_user_add")

        response = admin_client.post(
            url,
            data={
                "username": "khach",
                "role": Role.CUSTOMER,
                "company": company.pk,
                "password1": "My_R@ndom-P@ssw0rd",
                "password2": "My_R@ndom-P@ssw0rd",
            },
        )

        assert response.status_code == HTTPStatus.FOUND
        assert User.objects.get(username="khach").company_id == company.pk

    def test_add_customer_without_a_company_is_a_form_error(self, admin_client):
        """Ràng buộc "Khách hàng khi và chỉ khi có doanh nghiệp" báo lỗi trên form, không
        ra 500."""
        url = reverse("admin:identity_user_add")

        response = admin_client.post(
            url,
            data={
                "username": "khach",
                "role": Role.CUSTOMER,
                "password1": "My_R@ndom-P@ssw0rd",
                "password2": "My_R@ndom-P@ssw0rd",
            },
        )

        assert response.status_code == HTTPStatus.OK
        assert response.context["adminform"].form.errors
        assert not User.objects.filter(username="khach").exists()

    def test_view_user(self, admin_client):
        user = User.objects.get(username="admin")
        url = reverse("admin:identity_user_change", kwargs={"object_id": user.pk})
        response = admin_client.get(url)
        assert response.status_code == HTTPStatus.OK
