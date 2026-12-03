import asyncio
import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ai_service
import main


def mock_google(monkeypatch, statuses):
    """Use the actual demo JPEG but never send a test photo or key over the network."""
    photo = (Path(__file__).resolve().parents[2] / "demo/thapar/pothole.jpg").read_bytes()
    calls = []
    responses = iter(statuses)

    def handle(request):
        if request.method == "GET":
            assert "x-goog-api-key" not in request.headers
            return httpx.Response(200, content=photo, headers={"Content-Type": "image/jpeg"})
        assert "key=" not in str(request.url)
        assert request.headers["x-goog-api-key"] == "testing-only"
        image = json.loads(request.content)["contents"][0]["parts"][1]["inline_data"]
        assert base64.b64decode(image["data"]) == photo
        calls.append(request.url.path)
        status, body = next(responses)
        return httpx.Response(status, json=body)

    client = httpx.AsyncClient
    monkeypatch.setattr(ai_service.httpx, "AsyncClient",
                        lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs))
    monkeypatch.setattr(ai_service, "get_settings", lambda: SimpleNamespace(gemini_api_key="testing-only"))
    return calls


def test_location_is_a_service_failure_and_not_retried_across_models(monkeypatch):
    calls = mock_google(monkeypatch, [(400, {"error": {"message": "User location is not supported for the API use."}})])
    with pytest.raises(ai_service.GeminiUnavailable, match="deployment location"):
        asyncio.run(ai_service.analyze_complaint_image("https://photos.test/demo.jpg"))
    assert len(calls) == 1


def test_model_fallback_still_returns_genuine_model_response(monkeypatch):
    assessment = {"category": "pothole", "severity": "medium", "confidence_score": 0.91,
                  "ai_description": "Damaged road surface.", "is_civic_issue": True}
    candidate = {"content": {"parts": [{"text": json.dumps(assessment)}]}}
    calls = mock_google(monkeypatch, [(404, {"error": {}}), (200, {"candidates": [candidate]})])
    result = asyncio.run(ai_service.analyze_complaint_image("https://photos.test/demo.jpg"))
    assert result["raw_response"] == assessment
    assert len(calls) == 2


def test_legacy_gemini_failure_is_requeued_with_concurrency_guards(monkeypatch):
    db = MagicMock()
    table = db.table.return_value
    query = table.select.return_value
    query.in_.return_value.lt.return_value.or_.return_value.order.return_value.limit.return_value.execute.return_value.data = [{
        "id": "ticket", "status": "Low-Confidence", "updated_at": "original",
        "ai_description": ai_service.LEGACY_GEMINI_FAILURE + " Last error: 400."
    }]
    monkeypatch.setattr(main, "supabase_admin", db)
    main.requeue_provider_failure()
    assert ai_service.LEGACY_GEMINI_FAILURE in query.in_.return_value.lt.return_value.or_.call_args.args[0]
    table.update.assert_called_once_with({"category": "pending", "status": "Submitted"})
    update = table.update.return_value
    update.eq.assert_called_once_with("id", "ticket")
    update.eq.return_value.eq.assert_called_once_with("status", "Low-Confidence")
    update.eq.return_value.eq.return_value.eq.assert_called_once_with("updated_at", "original")


def test_render_probe_requires_admin_and_reports_the_provider_denial(monkeypatch):
    client = TestClient(main.app)
    assert client.post("/api/admin/diagnostics/gemini").status_code == 401
    async def denied(photo, mime):
        assert mime == "image/jpeg" and photo.startswith(b"\xff\xd8")
        raise ai_service.GeminiUnavailable("Google rejected the deployment location for Gemini.")
    monkeypatch.setattr(main, "analyze_image_bytes", denied)
    main.app.dependency_overrides[main.active_admin] = lambda: {"id": "diagnostic-test"}
    try:
        response = client.post("/api/admin/diagnostics/gemini")
        assert response.status_code == 503
        assert "deployment location" in response.json()["detail"]
    finally:
        del main.app.dependency_overrides[main.active_admin]


def test_provider_outage_saves_no_invented_assessment(monkeypatch):
    async def denied(*args):
        raise ai_service.GeminiUnavailable("Google rejected the deployment location for Gemini.")
    db = MagicMock()
    monkeypatch.setattr(main, "analyze_complaint_image", denied)
    monkeypatch.setattr(main, "supabase_admin", db)
    result = asyncio.run(main.run_complaint_pipeline("ticket", "photo"))
    assert result["provider_unavailable"]
    saved = db.table.return_value.update.call_args.args[0]
    assert saved["ai_description"] == ai_service.GEMINI_OUTAGE_NOTE
    assert saved["severity"] is None and saved["confidence_score"] is None
