"""Tests for ward officer workflow, ward isolation, proof uploads, and citizen/admin guards."""

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4
import sys

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from postgrest.exceptions import APIError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import admin_dashboard as dashboard
import main as main_module
import officer_workflow as officer_mod
from main import app

client = TestClient(app)


def make_image_bytes(fmt="PNG", size=(120, 90), color=(37, 99, 235)):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


def stub_staff_auth(monkeypatch, uid, role="official", display_name="Thapar Ward Officer"):
    fake = MagicMock()
    fake.auth.get_user.return_value.user.id = uid
    officials = MagicMock()
    q = officials.select.return_value
    q.eq.return_value = q
    q.execute.return_value.data = (
        [{"id": uid, "display_name": display_name, "role": role}] if role else []
    )
    return fake, officials


def test_officer_endpoints_require_authentication():
    tid = uuid4()
    assert client.post(f"/api/admin/officer/tickets/{tid}/action", json={"action": "start", "worker": "A"}).status_code == 401
    assert client.post(f"/api/complaints/{tid}/resolve").status_code == 401
    assert client.post("/api/sla/check").status_code == 401
    assert client.post("/api/sla/auto-close").status_code == 401


def test_admin_and_citizen_cannot_invoke_officer_actions(monkeypatch):
    tid = uuid4()
    for role in ("admin", None):
        uid = str(uuid4())
        fake, officials = stub_staff_auth(monkeypatch, uid, role=role)
        fake.table.side_effect = {"officials": officials}.__getitem__
        monkeypatch.setattr(dashboard, "supabase_admin", fake)
        monkeypatch.setattr(officer_mod, "supabase_admin", fake)

        resp = client.post(
            f"/api/admin/officer/tickets/{tid}/action",
            json={"action": "start", "worker": "Crew 1"},
            headers={"Authorization": "Bearer sess"},
        )
        assert resp.status_code == 403

        resp2 = client.post(
            f"/api/complaints/{tid}/resolve",
            data={"resolution_notes": "Done"},
            files={"resolution_photo": ("proof.png", make_image_bytes(), "image/png")},
            headers={"Authorization": "Bearer sess"},
        )
        assert resp2.status_code == 403


def test_official_receives_ward_scoped_workspace_and_cannot_edit_admin_config(monkeypatch):
    uid = str(uuid4())
    ward_id = str(uuid4())
    fake, officials = stub_staff_auth(monkeypatch, uid, role="official")
    wards = MagicMock()
    wards.select.return_value.eq.return_value.order.return_value.execute.return_value.data = [
        {"id": ward_id, "code": "W-01", "name": "Thapar / Bhadson Road"}
    ]
    complaints = MagicMock()
    cq = complaints.select.return_value
    cq.eq.return_value = cq
    cq.in_.return_value = cq
    cq.order.return_value = cq
    cq.range.return_value = cq
    cq.execute.return_value.data = [
        {"id": str(uuid4()), "status": "Assigned", "ward_id": ward_id, "category": "pothole"}
    ]

    fake.table.side_effect = {"officials": officials, "wards": wards, "complaints": complaints}.__getitem__
    monkeypatch.setattr(dashboard, "supabase_admin", fake)
    monkeypatch.setattr(officer_mod, "supabase_admin", fake)

    ws = client.get("/api/admin/workspace", headers={"Authorization": "Bearer sess"})
    assert ws.status_code == 200
    body = ws.json()
    assert body["role"] == "official"
    assert body["officer"] == "Thapar Ward Officer"
    assert len(body["wards"]) == 1
    assert body["wards"][0]["code"] == "W-01"
    assert len(body["reports"]) == 1

    # Official is blocked from admin-only endpoints (active_admin queries role='admin' -> empty)
    admin_check = MagicMock()
    acq = admin_check.select.return_value
    acq.eq.return_value = acq
    acq.execute.return_value.data = []
    departments = MagicMock()
    fake.table.side_effect = {"officials": admin_check, "departments": departments}.__getitem__

    assert (
        client.post(
            "/api/admin/departments",
            json={"name": "Parks"},
            headers={"Authorization": "Bearer sess"},
        ).status_code
        == 403
    )
    assert ("role", "admin") in [call.args for call in acq.eq.call_args_list]
    departments.insert.assert_not_called()


def test_assign_area_officer_validates_active_official(monkeypatch):
    admin_uid = str(uuid4())
    ward_id = str(uuid4())
    officer_id = str(uuid4())
    fake, officials = stub_staff_auth(monkeypatch, admin_uid, role="admin", display_name="City Admin")

    # Non-official / missing target -> 422
    official_check = MagicMock()
    ocq = official_check.select.return_value
    ocq.eq.return_value = ocq
    ocq.execute.side_effect = [
        SimpleNamespace(data=[{"id": admin_uid, "display_name": "City Admin"}]),  # active_admin
        SimpleNamespace(data=[]),  # target check
    ]
    wards = MagicMock()
    fake.table.side_effect = {"officials": official_check, "wards": wards}.__getitem__
    monkeypatch.setattr(dashboard, "supabase_admin", fake)

    bad = client.put(
        f"/api/admin/wards/{ward_id}/officer",
        json={"officer_id": officer_id},
        headers={"Authorization": "Bearer sess"},
    )
    assert bad.status_code == 422
    wards.update.assert_not_called()

    # Valid active official -> 200
    ocq.execute.side_effect = [
        SimpleNamespace(data=[{"id": admin_uid, "display_name": "City Admin"}]),
        SimpleNamespace(data=[{"id": officer_id}]),
    ]
    wards.update.return_value.eq.return_value.execute.return_value.data = [{"id": ward_id}]
    ok = client.put(
        f"/api/admin/wards/{ward_id}/officer",
        json={"officer_id": officer_id},
        headers={"Authorization": "Bearer sess"},
    )
    assert ok.status_code == 200
    assert ok.json() == {"id": ward_id}


def test_officer_action_forwards_rpc_and_maps_ward_isolation_error(monkeypatch):
    uid = str(uuid4())
    tid = uuid4()
    fake, officials = stub_staff_auth(monkeypatch, uid, role="official")
    fake.table.side_effect = {"officials": officials}.__getitem__

    fake.rpc.return_value.execute.return_value.data = "In Progress"
    monkeypatch.setattr(dashboard, "supabase_admin", fake)
    monkeypatch.setattr(officer_mod, "supabase_admin", fake)

    resp = client.post(
        f"/api/admin/officer/tickets/{tid}/action",
        json={"action": "start", "worker": "Team Alpha"},
        headers={"Authorization": "Bearer sess"},
    )
    assert resp.status_code == 200
    assert resp.json() == {"id": str(tid), "status": "In Progress"}
    fake.rpc.assert_called_once_with(
        "officer_ticket_action",
        {
            "p_actor": uid,
            "p_ticket": str(tid),
            "p_action": "start",
            "p_worker": "Team Alpha",
            "p_category": None,
            "p_severity": None,
            "p_notes": None,
            "p_proof": None,
        },
    )

    # DB raises 42501 when ticket belongs to another ward
    fake.rpc.return_value.execute.side_effect = APIError(
        {"message": "Ticket outside assigned ward", "code": "42501"}
    )
    denied = client.post(
        f"/api/admin/officer/tickets/{tid}/action",
        json={"action": "start", "worker": "Team Alpha"},
        headers={"Authorization": "Bearer sess"},
    )
    assert denied.status_code == 403


def test_officer_resolve_validation_and_proof_upload_cleanup(monkeypatch):
    uid = str(uuid4())
    tid = uuid4()
    fake, officials = stub_staff_auth(monkeypatch, uid, role="official")

    complaints = MagicMock()
    cq = complaints.select.return_value
    cq.eq.return_value = cq

    bucket = MagicMock()
    fake.storage.from_.return_value = bucket
    bucket.get_public_url.side_effect = lambda p: f"https://example.supabase.co/storage/v1/object/public/complaint-photos/{p}"
    fake.table.side_effect = {"officials": officials, "complaints": complaints}.__getitem__
    monkeypatch.setattr(dashboard, "supabase_admin", fake)
    monkeypatch.setattr(officer_mod, "supabase_admin", fake)

    # 1. Ticket outside ward -> 403
    cq.execute.return_value.data = []
    r1 = client.post(
        f"/api/admin/officer/tickets/{tid}/resolve",
        data={"resolution_notes": "Patched asphalt"},
        files={"resolution_photo": ("p.png", make_image_bytes(), "image/png")},
        headers={"Authorization": "Bearer sess"},
    )
    assert r1.status_code == 403

    # 2. Ticket still in Assigned (not In Progress / Escalated) -> 409
    cq.execute.return_value.data = [{"status": "Assigned"}]
    r2 = client.post(
        f"/api/admin/officer/tickets/{tid}/resolve",
        data={"resolution_notes": "Patched asphalt"},
        files={"resolution_photo": ("p.png", make_image_bytes(), "image/png")},
        headers={"Authorization": "Bearer sess"},
    )
    assert r2.status_code == 409

    # 3. Invalid image payload -> 422
    cq.execute.return_value.data = [{"status": "In Progress"}]
    r3 = client.post(
        f"/api/admin/officer/tickets/{tid}/resolve",
        data={"resolution_notes": "Patched asphalt"},
        files={"resolution_photo": ("bad.jpg", b"not-an-image", "image/jpeg")},
        headers={"Authorization": "Bearer sess"},
    )
    assert r3.status_code == 422
    bucket.upload.assert_not_called()

    # 4. If DB transition rejects after storage upload, uploaded photo is cleaned up
    fake.rpc.return_value.execute.side_effect = APIError({"message": "Conflict", "code": "P0001"})
    r4 = client.post(
        f"/api/admin/officer/tickets/{tid}/resolve",
        data={"resolution_notes": "Patched asphalt"},
        files={"resolution_photo": ("proof.png", make_image_bytes("PNG"), "image/png")},
        headers={"Authorization": "Bearer sess"},
    )
    assert r4.status_code == 409
    bucket.upload.assert_called_once()
    uploaded_path = bucket.upload.call_args.args[0]
    assert uploaded_path.startswith(f"resolution/{tid}/")
    assert uploaded_path.endswith(".jpg")
    bucket.remove.assert_called_once_with([uploaded_path])

    # 5. Successful resolve via /api/complaints/{id}/resolve
    bucket.reset_mock()
    fake.rpc.return_value.execute.side_effect = None
    fake.rpc.return_value.execute.return_value.data = "Resolved"
    r5 = client.post(
        f"/api/complaints/{tid}/resolve",
        data={"resolution_notes": "Repaired drain cover"},
        files={"resolution_photo": ("proof.png", make_image_bytes("PNG"), "image/png")},
        headers={"Authorization": "Bearer sess"},
    )
    assert r5.status_code == 200
    assert r5.json()["status"] == "Resolved"
    bucket.remove.assert_not_called()


def test_citizen_ownership_and_suspended_account_guards(monkeypatch):
    uid = str(uuid4())
    tid = str(uuid4())
    fake = MagicMock()
    fake.auth.get_user.return_value.user.id = uid

    users = MagicMock()
    users.select.return_value.eq.return_value.execute.return_value.data = [{"is_suspended": True}]
    complaints = MagicMock()
    cq = complaints.select.return_value
    cq.eq.return_value = cq
    cq.execute.return_value.data = []  # Not owned by uid

    fake.table.side_effect = {"users": users, "complaints": complaints}.__getitem__
    monkeypatch.setattr(dashboard, "supabase_admin", fake)
    monkeypatch.setattr(main_module, "supabase_admin", fake)

    # Unauthenticated citizen actions fail
    assert client.post(f"/api/complaints/{tid}/confirm").status_code == 401
    assert client.post(f"/api/complaints/{tid}/dispute", data={"reason": "Broken"}).status_code == 401

    # Suspended user cannot submit via POST /api/complaints
    sub = client.post(
        "/api/complaints",
        data={"latitude": "30.356", "longitude": "76.357"},
        files={"photo": ("p.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        headers={"Authorization": "Bearer sess"},
    )
    assert sub.status_code == 403

    # Citizen cannot confirm someone else's ticket -> 404
    conf = client.post(
        f"/api/complaints/{tid}/confirm",
        headers={"Authorization": "Bearer sess"},
    )
    assert conf.status_code == 404
