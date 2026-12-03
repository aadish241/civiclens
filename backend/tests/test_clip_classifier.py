import asyncio
import base64
import json
from pathlib import Path
import sys
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import UnidentifiedImageError
from pydantic import SecretStr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ai_service
import main
import routing_service

DEMO = Path(__file__).resolve().parents[2] / "demo" / "thapar"


@pytest.fixture(autouse=True)
def offline_default(monkeypatch):
    monkeypatch.setattr(ai_service.get_settings(), "groq_api_key", None)


@pytest.mark.parametrize("outcome", ["pothole", "unrelated", "private_wall", "unclear_wall", "malformed", "rate_limited", "short_limit"])
def test_hosted_assessment_uses_photo_and_note(monkeypatch, outcome):
    monkeypatch.setattr(ai_service.get_settings(), "groq_api_key", SecretStr("offline-test"))
    url = f"{ai_service.get_settings().supabase_url}/storage/v1/object/public/complaint-photos/test.jpg"
    calls = []
    def handle(request):
        calls.append(request.method)
        if request.method == "GET":
            assert str(request.url) == url and "authorization" not in request.headers
            return httpx.Response(200, content=(DEMO / "pothole.jpg").read_bytes())
        assert str(request.url) == "https://api.groq.com/openai/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer offline-test"
        body = json.loads(request.content)
        assert body["model"] == ai_service.VISION_MODEL and body["response_format"]["type"] == "json_object"
        parts = body["messages"][-1]["content"]
        assert "near crossing" in parts[0]["text"]
        assert base64.b64decode(parts[1]["image_url"]["url"].split(",")[1]).startswith(b"\xff\xd8")
        if outcome == "rate_limited":
            return httpx.Response(429, headers={"retry-after": "300"})
        if outcome == "short_limit" and calls.count("POST") == 1:
            return httpx.Response(429, headers={"retry-after": "0"})
        answer = {"category": "pothole", "severity": "medium", "confidence_score": 0.81,
                  "is_civic_issue": outcome != "unrelated", "ai_description": "Asphalt has broken away around a shallow depression.",
                  "hazard_assessment": "The uneven edge could trip pedestrians.", "civic_setting": "public_asset"}
        if outcome in {"private_wall", "unclear_wall"}:
            answer.update(category="other", ai_description="Wall covered with posters.",
                          civic_setting="private_setting" if outcome == "private_wall" else "unclear")
        if outcome == "malformed":
            answer["confidence_score"] = 7
        return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(answer)}}]})
    client = httpx.AsyncClient
    monkeypatch.setattr(ai_service.httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handle), **kw))
    assess = ai_service.analyze_complaint_image(url, "near crossing")
    if outcome in {"malformed", "rate_limited"}:
        with pytest.raises(ai_service.ClassifierUnavailable):
            asyncio.run(assess)
    else:
        result = asyncio.run(assess)
        assert result["model"] == ai_service.VISION_MODEL
        if outcome in {"pothole", "short_limit"}:
            assert result["category"] == "pothole" and result["severity"] == "medium"
            assert result["ai_description"] == "AI Classifier: Asphalt has broken away around a shallow depression."
            assert "trip pedestrians" in result["hazard_assessment"]
        else:
            assert result["category"] == "other" and result["severity"] is None and not result["is_civic_issue"]
            assert result["ai_description"] == "AI Classifier: No municipal issue is visible in this photo."
    assert calls == (["GET", "POST", "POST"] if outcome == "short_limit" else ["GET", "POST"])


@pytest.mark.parametrize(("filename", "category"), [
    ("pothole", "pothole"), ("garbage", "garbage"), ("water-leak", "water_leak"),
    ("streetlight", "streetlight"), ("drain-cover", "other"),
])
def test_classifies_stored_photos_with_local_clip(monkeypatch, filename, category):
    url = f"{ai_service.get_settings().supabase_url}/storage/v1/object/public/complaint-photos/test.jpg"
    requests = []

    def serve_photo(request):
        requests.append((request.method, str(request.url)))
        return httpx.Response(200, content=(DEMO / f"{filename}.jpg").read_bytes())

    client = httpx.AsyncClient
    monkeypatch.setattr(ai_service.httpx, "AsyncClient",
                        lambda **kw: client(transport=httpx.MockTransport(serve_photo), **kw))
    result = asyncio.run(ai_service.analyze_complaint_image(url, "unrelated citizen note"))
    assert result["model"] == "CLIP ViT-B/32" and result["category"] == category
    assert result["ai_description"].startswith("AI Classifier: Possible ")
    assert result["is_civic_issue"] and 0 < result["confidence_score"] <= 1
    assert result["severity"] in {"low", "medium", "high"}
    assert requests == [("GET", url)]


def test_bad_image_goes_to_review_without_an_assessment():
    with pytest.raises(UnidentifiedImageError):
        asyncio.run(ai_service.analyze_image_bytes(b"broken", "image/jpeg"))


@pytest.mark.parametrize(("score", "civic", "status"), [
    (0.99, True, "Assigned"), (0.49, True, "Low-Confidence"), (0.99, False, "Low-Confidence"),
])
def test_routing_uses_score_and_civic_decision(monkeypatch, score, civic, status):
    db = MagicMock()
    db.table.return_value.select.return_value.eq.return_value.is_.return_value.execute.return_value.data = [
        {"department_id": "dept", "departments": {"name": "Maintenance"}}]
    monkeypatch.setattr(routing_service, "supabase_admin", db)
    result = routing_service.route_and_assign_complaint("ticket", {
        "model": ai_service.MODEL_NAME, "category": "other", "severity": "medium" if civic else None,
        "confidence_score": score, "is_civic_issue": civic, "ai_description": "test",
    })
    assert result["status"] == status
    assert ai_service.MODEL_NAME in db.table.return_value.insert.call_args.args[0]["notes"]


def test_saved_gemini_failures_and_interrupted_claims_are_requeued_with_guards(monkeypatch):
    db = MagicMock()
    table = db.table.return_value
    query = table.select.return_value
    filtered = query.in_.return_value.lt.return_value.or_
    filtered.return_value.order.return_value.limit.return_value.execute.return_value.data = [{
        "id": "ticket", "status": "Low-Confidence", "updated_at": "original",
    }]
    monkeypatch.setattr(main, "supabase_admin", db)
    main.requeue_provider_failure()
    conditions = filtered.call_args.args[0]
    assert ai_service.LEGACY_GEMINI_FAILURE in conditions and ai_service.GEMINI_OUTAGE_NOTE in conditions
    assert "and(status.eq.Processing,category.eq.pending)" in conditions
    table.update.assert_called_once_with({"category": "pending", "status": "Submitted"})
    update = table.update.return_value
    update.eq.assert_called_once_with("id", "ticket")
    update.eq.return_value.eq.assert_called_once_with("status", "Low-Confidence")
    update.eq.return_value.eq.return_value.eq.assert_called_once_with("updated_at", "original")


def test_admin_probe_runs_actual_classifier():
    client = TestClient(main.app)
    url = "/api/admin/diagnostics/classifier"
    assert client.post(url).status_code == 401
    main.app.dependency_overrides[main.active_admin] = lambda: {"id": "diagnostic-test"}
    try:
        response = client.post(url)
        assert response.status_code == 200
        assert response.json()["model"] == ai_service.MODEL_NAME
        assert response.json()["category"] == "pothole"
    finally:
        del main.app.dependency_overrides[main.active_admin]


def test_unavailable_encoder_saves_unassessed_report(monkeypatch):
    async def unavailable(*args):
        raise ai_service.ClassifierUnavailable("The CLIP image encoder could not be loaded.")
    db = MagicMock()
    monkeypatch.setattr(main, "analyze_complaint_image", unavailable)
    monkeypatch.setattr(main, "supabase_admin", db)
    result = asyncio.run(main.run_complaint_pipeline("ticket", "photo"))
    assert result["provider_unavailable"]
    saved = db.table.return_value.update.call_args.args[0]
    assert saved["ai_description"] == ai_service.OUTAGE_NOTE
    assert saved["severity"] is None and saved["confidence_score"] is None
