import json
from http import HTTPStatus
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse
from ninja.responses import NinjaJSONEncoder

from config.api import api

INTERNAL_SCHEMA = Path(settings.BASE_DIR) / "frontend" / "openapi" / "internal.json"


def test_api_docs_accessible_by_admin(admin_client):
    url = reverse("api:openapi-view")
    response = admin_client.get(url)
    assert response.status_code == HTTPStatus.OK


@pytest.mark.django_db
def test_api_docs_not_accessible_by_anonymous_users(client):
    url = reverse("api:openapi-view")
    response = client.get(url)
    assert response.status_code == HTTPStatus.FOUND
    assert response.url == "/admin/login/?next=/api/docs"


def test_api_schema_generated_successfully(admin_client):
    url = reverse("api:openapi-json")
    response = admin_client.get(url)
    assert response.status_code == HTTPStatus.OK


def test_committed_internal_schema_matches_backend():
    """Schema đã commit phải khớp backend (cùng cách tuần tự hóa với lệnh export)."""
    committed = json.loads(INTERNAL_SCHEMA.read_text(encoding="utf-8"))
    current = json.loads(json.dumps(api.get_openapi_schema(), cls=NinjaJSONEncoder))

    assert committed == current, (
        "frontend/openapi/internal.json đã cũ: chạy lại export_openapi_schema "
        "và npm run gen:client (xem README)."
    )
