"""
CivicLens Backend — AI Multimodal Service (Phase 3)
Uses Google Gemini (gemini-3.6-flash) for automated complaint categorization,
severity assessment, municipal description generation, and spam/authenticity filtering.
"""

import base64
import json
import logging
from typing import Any, Dict, Optional
import httpx

from config import get_settings

logger = logging.getLogger("civiclens.ai")

GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
GEMINI_MODELS = (
    "gemini-3.1-flash-lite", "gemini-flash-lite-latest", "gemini-3.5-flash-lite",
    "gemini-3-flash-preview", "gemini-3.6-flash", "gemini-3.5-flash",
)
# Also recognize the previous release's failure text when recovering existing reports.
GEMINI_OUTAGE_NOTE = "Gemini was unavailable. Your report is saved for review."
LEGACY_GEMINI_FAILURE = "Analysis encountered error: All Gemini models failed."


class GeminiUnavailable(RuntimeError):
    """Contains only operator-safe information, never response bodies or credentials."""

SYSTEM_PROMPT = """You are CivicLens AI, an expert municipal civil engineering and public works inspection system.
Analyze the provided photo of a citizen-reported issue along with any user notes.

You must categorize and assess the complaint accurately for municipal dispatch in Patiala, Punjab.

Allowed Categories (pick exactly one):
- "pothole" : Road damage, craters, broken asphalt, sunken utility cuts
- "garbage" : Overflowing dumpsters, roadside trash heaps, uncollected waste
- "streetlight" : Non-functioning street lamp, broken light fixture, dangling wires
- "water_leak" : Burst water pipe, pooling municipal water, overflowing sewage/drain
- "other" : Park maintenance, fallen branches, signage issues, non-civic objects

Allowed Severities (pick exactly one):
- "low" : Minor cosmetic or localized issue with minimal public disruption
- "medium" : Impairs normal usage or pedestrian/vehicular flow, moderate concern
- "high" : Serious hazard to public safety, major traffic impediment, or immediate damage risk

Output JSON format strictly with these exact keys:
{
  "category": "pothole | garbage | streetlight | water_leak | other",
  "severity": "low | medium | high",
  "confidence_score": <float between 0.0 and 1.0>,
  "ai_description": "<concise 1-2 sentence formal municipal assessment summarizing the visible issue, defect type, and physical state>",
  "hazard_assessment": "<brief note on public risk, e.g. accident risk, water contamination, or None>",
  "is_civic_issue": <boolean: true if this is a legitimate public infrastructure or sanitation defect; false if the photo is unrelated (e.g. selfie, keyboard, indoor item, animal, spam)>
}
"""


async def analyze_complaint_image(
    photo_url: str,
    user_description: Optional[str] = None
) -> Dict[str, Any]:
    """
    Downloads the complaint photo from Supabase and passes it to Gemini Flash
    along with the user's description. Returns structured classification dictionary.
    """
    # 1. Fetch the image bytes
    async with httpx.AsyncClient(timeout=20.0) as client:
        img_resp = await client.get(photo_url)
        if img_resp.status_code != 200:
            raise RuntimeError(f"Failed to fetch image from {photo_url}: HTTP {img_resp.status_code}")
        img_bytes = img_resp.content
        content_type = img_resp.headers.get("content-type", "image/jpeg").split(";")[0]

    return await analyze_image_bytes(img_bytes, content_type, user_description)


async def analyze_image_bytes(img_bytes: bytes, content_type: str, user_description: str | None = None) -> dict:
    gemini_key = (get_settings().gemini_api_key or "").strip().strip('"').strip("'")
    if not gemini_key:
        raise GeminiUnavailable("The Gemini API key is missing on the server.")
    img_b64 = base64.b64encode(img_bytes).decode("utf-8")

    # 2. Build Gemini prompt
    user_text = f"Citizen Description: {user_description}" if user_description else "No citizen description provided."
    full_prompt = f"{SYSTEM_PROMPT}\n\nCitizen Submission Context:\n{user_text}\n\nProvide the required JSON assessment:"

    payload = {
        "contents": [
            {
                "parts": [
                    {"text": full_prompt},
                    {
                        "inline_data": {
                            "mime_type": content_type,
                            "data": img_b64
                        }
                    }
                ]
            }
        ],
        "generationConfig": {
            "response_mime_type": "application/json",
            "temperature": 0.2
        }
    }

    async with httpx.AsyncClient(timeout=25.0) as client:
        for model in GEMINI_MODELS:
            url = f"{GEMINI_MODELS_URL}/{model}:generateContent"
            try:
                resp = await client.post(url, headers={"x-goog-api-key": gemini_key}, json=payload)
            except httpx.RequestError as exc:
                raise GeminiUnavailable("Could not reach the Gemini API.") from exc

            if resp.is_success:
                resp_json = resp.json()
                break

            reason = resp.text.casefold()
            logger.warning("Gemini model %s returned HTTP %s", model, resp.status_code)
            if "location is not supported" in reason or "not available in your country" in reason:
                raise GeminiUnavailable("Google rejected the deployment location for Gemini.")
            if resp.status_code in (401, 403) or "api_key_invalid" in reason:
                raise GeminiUnavailable("Google rejected the server's Gemini credentials or permissions.")

            if resp.status_code == 400 and "unable to process input image" in reason:
                return {
                    "category": "other",
                    "severity": "low",
                    "confidence_score": 0.1,
                    "ai_description": "The photo could not be decoded. Sent for manual review.",
                    "hazard_assessment": "None",
                    "is_civic_issue": False,
                    "raw_response": {"error": "Unable to process input image"}
                }
            if resp.status_code not in (404, 429) and resp.status_code < 500:
                raise RuntimeError(f"Gemini rejected the classification request (HTTP {resp.status_code}).")
        else:
            raise GeminiUnavailable(f"No configured Gemini model was available (last HTTP {resp.status_code}).")

    # 4. Extract generated content
    try:
        candidates = resp_json.get("candidates", [])
        if not candidates:
            raise ValueError("No candidates returned from Gemini.")
        text_content = candidates[0]["content"]["parts"][0]["text"]
        result = json.loads(text_content)
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("Gemini returned no usable assessment.") from exc

    # Validate & normalize fields
    valid_categories = {"pothole", "garbage", "streetlight", "water_leak", "other"}
    valid_severities = {"low", "medium", "high"}

    cat = str(result.get("category", "other")).lower()
    if cat not in valid_categories:
        cat = "other"

    sev = str(result.get("severity", "low")).lower()
    if sev not in valid_severities:
        sev = "low"

    conf = float(result.get("confidence_score", 0.7))
    conf = max(0.0, min(1.0, conf))

    is_civic = bool(result.get("is_civic_issue", True))

    return {
        "model": model,
        "category": cat,
        "severity": sev,
        "confidence_score": conf,
        "ai_description": result.get("ai_description", "").strip(),
        "hazard_assessment": result.get("hazard_assessment", "None"),
        "is_civic_issue": is_civic,
        "raw_response": result
    }
