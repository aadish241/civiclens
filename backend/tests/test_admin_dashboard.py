"""Exercise the dashboard boundary without modifying a Supabase project."""

from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import admin_dashboard as dashboard
from main import app

client = TestClient(app)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "workspace"),
        ("POST", "departments"),
        ("PUT", f"sla/{uuid4()}"),
        ("DELETE", f"routing/{uuid4()}"),
        ("POST", f"clusters/{uuid4()}/review"),
    ],
)
def test_live_operations_require_a_session(method, path):
    assert client.request(method, "/api/admin/" + path).status_code == 401


def test_citizen_cannot_change_configuration(monkeypatch):
    fake = MagicMock()
    uid = str(uuid4())
    fake.auth.get_user.return_value.user.id = uid
    officials = fake.table.return_value.select.return_value
    officials.eq.return_value = officials
    officials.execute.return_value.data = []
    monkeypatch.setattr(dashboard, "supabase_admin", fake)
    response = client.post(
        "/api/admin/departments",
        json={"name": "Test"},
        headers={"Authorization": "Bearer test-session"},
    )
    assert response.status_code == 403
    assert [call.args for call in officials.eq.call_args_list] == [
        ("id", uid),
        ("role", "admin"),
        ("is_active", True),
    ]
    fake.table.return_value.insert.assert_not_called()


def test_active_admin_can_update_a_target(monkeypatch):
    fake = MagicMock()
    uid, target = str(uuid4()), str(uuid4())
    fake.auth.get_user.return_value.user.id = uid
    officials, rules = MagicMock(), MagicMock()
    fake.table.side_effect = {"officials": officials, "sla_rules": rules}.__getitem__
    query = officials.select.return_value
    query.eq.return_value = query
    query.execute.return_value.data = [{"id": uid, "display_name": "Test Admin"}]
    rules.update.return_value.eq.return_value.execute.return_value = SimpleNamespace(
        data=[{"id": target}]
    )
    monkeypatch.setattr(dashboard, "supabase_admin", fake)
    response = client.put(
        "/api/admin/sla/" + target,
        json={"resolution_hours": 24},
        headers={"Authorization": "Bearer test-session"},
    )
    assert response.status_code == 200
    assert response.json() == {"id": target}
    rules.update.assert_called_once_with({"resolution_hours": 24})
    rules.update.return_value.eq.assert_called_once_with("id", target)


def test_dashboard_assets_and_validation():
    root = client.get("/", follow_redirects=False)
    assert root.status_code in (302, 307)
    assert root.headers["location"] == "/admin/"
    assert client.get("/admin/").status_code == 200
    assert client.get("/admin/app.js").status_code == 200
    with pytest.raises(ValueError):
        dashboard.Polygon(type="Polygon", coordinates=[[(0, 0), (1, 1), (2, 0)]])
    with pytest.raises(ValueError):
        dashboard.SLA(resolution_hours=0)
