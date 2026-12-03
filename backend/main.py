"""
CivicLens Backend — FastAPI Application
========================================
Phase 2: Core API endpoints for complaint management.

Endpoints:
  POST /api/complaints          → Submit a new complaint (photo + GPS + note)
  GET  /api/complaints          → List all complaints (paginated)
  GET  /api/complaints/{id}     → Get complaint detail with audit trail
  GET  /api/complaints/heatmap  → GeoJSON-like data for public heatmap
  GET  /health                  → Health check
"""

import uuid
import time
import logging
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, UploadFile, Form, HTTPException, Query, Depends, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from admin_dashboard import router as admin_router, active_admin, signed_in_user
from officer_workflow import router as officer_router, resolve as officer_resolve, ward_officer
from report_screening import poll_report_screening
from rate_limiter import (
    enforce_citizen_actor_limit,
    enforce_submit_actor_limit,
    get_device_fingerprint,
    limit_ai_trigger,
    limit_citizen_ip,
    limit_read,
    limit_staff_ip,
    limit_submit_ip,
)
from config import get_settings
from database import supabase_admin
from ai_service import (
    GEMINI_OUTAGE_NOTE, LEGACY_GEMINI_FAILURE, OUTAGE_NOTE,
    ClassifierUnavailable, analyze_complaint_image, analyze_image_bytes,
)
from routing_service import route_and_assign_complaint
from sla_scheduler import (
    check_and_escalate_sla_breaches,
    check_and_autoclose_resolved_complaints,
)
from schemas import (
    ComplaintSubmitResponse,
    ComplaintDetail,
    ComplaintDetailWithAudit,
    ComplaintListItem,
    AuditLogEntry,
    HeatmapPoint,
    HealthResponse,
    ConfirmResolutionRequest,
    ResolutionActionResponse,
)

# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("civiclens")

settings = get_settings()


async def run_complaint_pipeline(
    complaint_id: str,
    photo_url: str,
    user_description: Optional[str] = None,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
) -> dict:
    """
    Background worker task:
    1. Assesses the photo and citizen note with the configured vision model.
    2. Runs PostGIS boundary and SLA routing logic.
    3. Updates the complaint record and audit trail.
    """
    logger.info(f"Triggering AI classification pipeline for complaint {complaint_id}...")
    try:
        # 1. Multimodal AI Analysis
        ai_result = await analyze_complaint_image(photo_url, user_description)
        logger.info(
            f"AI classification complete for {complaint_id}: "
            f"category={ai_result['category']}, severity={ai_result['severity']}, "
            f"confidence={ai_result['confidence_score']:.2f}"
        )

        # 2. Geospatial Ward, Dept, Official & SLA routing
        routing_result = await asyncio.to_thread(
            route_and_assign_complaint,
            complaint_id=complaint_id,
            ai_result=ai_result,
            latitude=latitude,
            longitude=longitude,
        )
        return routing_result

    except Exception as e:
        outage = isinstance(e, ClassifierUnavailable)
        reason = str(e) if outage else "The complaint processing step failed."
        logger.warning("Complaint %s processing failed (%s): %s", complaint_id, type(e).__name__, reason)
        try:
            failure = {
                "status": "Low-Confidence", "category": "other",
                "severity": None, "confidence_score": None,
                "ai_description": OUTAGE_NOTE if outage else "Automatic assessment could not be completed. Your report is saved for review.",
            }
            if latitude is not None and longitude is not None:
                try:
                    failure["ward_id"] = supabase_admin.rpc("find_ward_for_point", {"lat": latitude, "lng": longitude}).execute().data
                except Exception:
                    logger.warning("Ward lookup unavailable for %s", complaint_id)
            changed = supabase_admin.table("complaints").update(failure).eq("id", complaint_id).eq("status", "Processing").execute()
            if changed.data:
                supabase_admin.table("audit_logs").insert({
                    "complaint_id": complaint_id, "actor_role": "system",
                    "action": "ai_pipeline_failed", "notes": reason,
                }).execute()
        except Exception:
            logger.warning("Could not record classification failure for %s", complaint_id)
        return {"error": reason, "complaint_id": complaint_id, "provider_unavailable": outage}


def requeue_provider_failure():
    """Recover stale claims and saved classifier outages without reopening reviewed tickets."""
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
    records = (supabase_admin.table("complaints").select("id,status,updated_at,ai_description")
               .in_("status", ["Low-Confidence", "Processing"]).lt("updated_at", cutoff)
               .or_(f'and(status.eq.Processing,category.eq.pending),ai_description.eq."{OUTAGE_NOTE}",'
                    f'ai_description.eq."{GEMINI_OUTAGE_NOTE}",ai_description.like."{LEGACY_GEMINI_FAILURE}%"')
               .order("updated_at").limit(5).execute()).data
    for item in records:
        (supabase_admin.table("complaints").update({"category": "pending", "status": "Submitted"})
         .eq("id", item["id"]).eq("status", item["status"]).eq("updated_at", item["updated_at"]).execute())


async def poll_unprocessed_complaints():
    """
    Autonomous background poller: watches Supabase for complaints in 'Submitted' status
    with 'pending' category. This immediately catches complaints submitted directly from
    mobile devices via Supabase cloud storage/database.
    """
    logger.info("Autonomous AI complaint worker started — watching Supabase for pending submissions...")
    next_recovery = 0
    while True:
        try:
            if time.monotonic() >= next_recovery:
                next_recovery = time.monotonic() + 60
                try:
                    await asyncio.to_thread(requeue_provider_failure)
                except Exception:
                    logger.warning("Could not check for interrupted classifications")
            res = (
                supabase_admin.table("complaints")
                .select("id, photo_url, description, latitude, longitude")
                .eq("status", "Submitted")
                .eq("category", "pending")
                .order("created_at", desc=False)
                .limit(5)
                .execute()
            )
            items = res.data or []
            for item in items:
                cid = item["id"]
                purl = item.get("photo_url")
                if not purl:
                    continue
                logger.info(f"[Auto-Worker] Picked up unclassified complaint {cid}. Marking Processing...")
                # Immediately mark as Processing so it is not re-queried on next tick
                claimed = (supabase_admin.table("complaints").update({"status": "Processing"})
                           .eq("id", cid).eq("status", "Submitted").eq("category", "pending").execute())
                if not claimed.data:
                    continue

                # Claim the next photo only once this one has finished on the free instance.
                await run_complaint_pipeline(
                    complaint_id=cid,
                    photo_url=purl,
                    user_description=item.get("description"),
                    latitude=item.get("latitude"),
                    longitude=item.get("longitude"),
                )
        except Exception as err:
            logger.error(f"[Auto-Worker] Polling error: {err}")

        await asyncio.sleep(3)


async def poll_sla_escalations():
    """
    Background worker that checks for SLA breaches every 60 seconds.
    Runs alongside the AI classification poller.
    """
    logger.info("SLA escalation scheduler started — checking every 60s for overdue complaints...")
    # Initial delay to let the server start up cleanly
    await asyncio.sleep(10)
    while True:
        try:
            count = await check_and_escalate_sla_breaches()
            if count > 0:
                logger.info(f"[SLA Scheduler] Escalated {count} complaint(s) this cycle.")

            closed = await check_and_autoclose_resolved_complaints(days_threshold=7)
            if closed > 0:
                logger.info(f"[Auto-Close] Auto-closed {closed} complaint(s) after 7 days in Resolved.")
        except Exception as err:
            logger.error(f"[SLA/Auto-Close Scheduler] Error: {err}")
        await asyncio.sleep(60)  # Check every 60 seconds


@asynccontextmanager
async def lifespan(app: FastAPI):
    workers = [asyncio.create_task(job()) for job in (
        poll_unprocessed_complaints, poll_sla_escalations, poll_report_screening
    )]
    try:
        yield
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)


app = FastAPI(
    title="CivicLens API",
    description="Civic Complaint Routing & Accountability Platform",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(admin_router)
app.include_router(officer_router)
app.mount("/admin", StaticFiles(directory=Path(__file__).resolve().parents[1] / "admin-dashboard", html=True), name="admin-dashboard")

# CORS — allow the mobile app and future web dashboard
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Tighten in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Retry-After", "X-RateLimit-Limit", "X-RateLimit-Remaining", "X-RateLimit-Reset"],
)


# ---------------------------------------------------------------------------
# Health Check & Root Dashboard Redirect
# ---------------------------------------------------------------------------

@app.get("/", include_in_schema=False)
async def root_redirect():
    """Redirect bare service root to the mounted Admin & Officer Dashboard."""
    return RedirectResponse(url="/admin/")


@app.get("/health", response_model=HealthResponse, tags=["System"])
async def health_check():
    """Basic health probe."""
    return HealthResponse()


@app.post("/api/admin/diagnostics/gemini", include_in_schema=False, dependencies=[Depends(limit_staff_ip)])
@app.post("/api/admin/diagnostics/classifier", dependencies=[Depends(limit_staff_ip)])
async def check_classifier(request: Request, response: Response, admin=Depends(active_admin)):
    """Classify a bundled photo on this server without creating a complaint."""
    limit_ai_trigger(request, response, admin["id"])
    photo = Path(__file__).resolve().parents[1] / "demo" / "thapar" / "pothole.jpg"
    try:
        result = await analyze_image_bytes(photo.read_bytes(), "image/jpeg")
    except ClassifierUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except (RuntimeError, OSError, ValueError) as exc:
        raise HTTPException(502, "The demo image did not receive a usable classification.") from exc
    return {key: result[key] for key in ("model", "category", "severity", "confidence_score", "ai_description")}


# ---------------------------------------------------------------------------
# POST /api/complaints — Submit a new complaint
# ---------------------------------------------------------------------------

@app.post(
    "/api/complaints",
    response_model=ComplaintSubmitResponse,
    status_code=201,
    tags=["Complaints"],
    summary="Submit a new civic complaint",
    dependencies=[Depends(limit_submit_ip)],
)
async def submit_complaint(
    request: Request,
    response: Response,
    user_id: str = Depends(signed_in_user),
    photo: UploadFile = File(..., description="Live-captured photo of the issue"),
    latitude: float = Form(..., description="GPS latitude"),
    longitude: float = Form(..., description="GPS longitude"),
    description: Optional[str] = Form(None, description="Optional citizen note"),
    device_fingerprint: Optional[str] = Form(None, description="Optional client device fingerprint"),
):
    """
    Accepts a photo + GPS coordinates + optional description.
    Uploads the photo to Supabase Storage, creates the complaint record,
    and returns the complaint ID immediately (NFR-1: < 500ms target).

    The AI classification worker (Phase 3) will pick this up asynchronously.
    """
    start = time.time()
    fp = (device_fingerprint or "").strip()[:128] or get_device_fingerprint(request)
    enforce_submit_actor_limit(request, response, user_id, fp)

    try:
        profile = supabase_admin.table("users").select("is_suspended").eq("id", user_id).execute()
        if not profile.data or profile.data[0]["is_suspended"]:
            raise HTTPException(403, "An active citizen account is required to report.")
        # 1. Read photo bytes
        photo_bytes = await photo.read()
        file_ext = photo.filename.split(".")[-1] if photo.filename else "jpg"
        file_name = f"complaint-{uuid.uuid4().hex}.{file_ext}"

        # 2. Upload to Supabase Storage
        upload_result = supabase_admin.storage.from_("complaint-photos").upload(
            path=file_name,
            file=photo_bytes,
            file_options={"content-type": photo.content_type or "image/jpeg"},
        )

        # 3. Get public URL
        public_url_data = supabase_admin.storage.from_("complaint-photos").get_public_url(file_name)

        # 4. Insert complaint record
        complaint_data = {
            "user_id": user_id,
            "description": description,
            "category": "pending",  # AI worker classifies this later
            "status": "Submitted",
            "photo_url": public_url_data,
            "latitude": latitude,
            "longitude": longitude,
        }
        if fp:
            complaint_data["device_fingerprint"] = fp

        result = (
            supabase_admin.table("complaints")
            .insert(complaint_data)
            .execute()
        )

        if not result.data:
            raise HTTPException(status_code=500, detail="Failed to create complaint record")

        complaint_id = result.data[0]["id"]

        # 5. Create initial audit log entry
        audit_entry = {
            "complaint_id": complaint_id,
            "action": "complaint_submitted",
            "new_value": "Submitted",
            "actor_role": "citizen",
            "actor_id": user_id,
            "notes": "Complaint submitted by citizen via mobile app.",
        }
        supabase_admin.table("audit_logs").insert(audit_entry).execute()

        elapsed = round((time.time() - start) * 1000)
        logger.info(f"Complaint {complaint_id} created in {elapsed}ms")

        # The database poller claims both REST and mobile submissions.
        return ComplaintSubmitResponse(id=complaint_id)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Complaint submission failed: {e}")
        raise HTTPException(status_code=500, detail=f"Submission failed: {str(e)}")


# ---------------------------------------------------------------------------
# GET /api/complaints — List complaints
# ---------------------------------------------------------------------------

@app.get(
    "/api/complaints",
    response_model=list[ComplaintListItem],
    tags=["Complaints"],
    summary="List all complaints (paginated)",
    dependencies=[Depends(limit_read)],
)
async def list_complaints(
    limit: int = Query(50, ge=1, le=100, description="Max results per page"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    status: Optional[str] = Query(None, description="Filter by status"),
):
    """
    Returns a paginated list of complaints, newest first.
    In Phase 4 (auth), this will be scoped to the authenticated user.
    """
    query = (
        supabase_admin.table("complaints")
        .select("id, description, category, status, photo_url, created_at")
        .order("created_at", desc=True)
        .range(offset, offset + limit - 1)
    )

    if status:
        query = query.eq("status", status)

    result = query.execute()

    return [
        ComplaintListItem(
            id=row["id"],
            description=row.get("description"),
            category=row.get("category"),
            status=row["status"],
            photo_url=row.get("photo_url"),
            created_at=row["created_at"],
        )
        for row in (result.data or [])
    ]


# ---------------------------------------------------------------------------
# GET /api/complaints/heatmap — Public heatmap data (FR-C8)
# ---------------------------------------------------------------------------

@app.get(
    "/api/complaints/heatmap",
    response_model=list[HeatmapPoint],
    tags=["Public"],
    summary="Anonymized complaint locations for public heatmap",
    dependencies=[Depends(limit_read)],
)
async def get_heatmap_data(
    limit: int = Query(500, ge=1, le=2000, description="Max points"),
):
    """
    Returns anonymized complaint locations for the public heatmap.
    Only includes complaints that have GPS coordinates.
    No PII is exposed (NFR-9: DPDP compliance).
    """
    result = (
        supabase_admin.table("complaints")
        .select("latitude, longitude, category, severity, status")
        .not_.is_("latitude", "null")
        .not_.is_("longitude", "null")
        .order("created_at", desc=True)
        .limit(limit)
        .execute()
    )

    return [
        HeatmapPoint(
            latitude=row["latitude"],
            longitude=row["longitude"],
            category=row.get("category"),
            severity=row.get("severity"),
            status=row["status"],
        )
        for row in (result.data or [])
    ]


# ---------------------------------------------------------------------------
# GET /api/complaints/{id} — Complaint detail with audit trail
# ---------------------------------------------------------------------------

@app.get(
    "/api/complaints/{complaint_id}",
    response_model=ComplaintDetailWithAudit,
    tags=["Complaints"],
    summary="Get full complaint details with audit trail",
    dependencies=[Depends(limit_read)],
)
async def get_complaint_detail(complaint_id: str):
    """
    Returns complete complaint data including AI classification results,
    assigned department/official info, SLA deadline, and the full audit trail.
    """
    # Fetch complaint
    result = (
        supabase_admin.table("complaints")
        .select("*")
        .eq("id", complaint_id)
        .execute()
    )

    if not result.data:
        raise HTTPException(status_code=404, detail="Complaint not found")

    complaint = result.data[0]

    # Fetch joined names (ward, department, official) if IDs exist
    ward_name = None
    department_name = None
    official_name = None

    if complaint.get("ward_id"):
        ward_result = (
            supabase_admin.table("wards")
            .select("name")
            .eq("id", complaint["ward_id"])
            .execute()
        )
        if ward_result.data:
            ward_name = ward_result.data[0]["name"]

    if complaint.get("department_id"):
        dept_result = (
            supabase_admin.table("departments")
            .select("name")
            .eq("id", complaint["department_id"])
            .execute()
        )
        if dept_result.data:
            department_name = dept_result.data[0]["name"]

    if complaint.get("assigned_to"):
        official_result = (
            supabase_admin.table("officials")
            .select("display_name")
            .eq("id", complaint["assigned_to"])
            .execute()
        )
        if official_result.data:
            official_name = official_result.data[0]["display_name"]

    # Fetch audit trail
    audit_result = (
        supabase_admin.table("audit_logs")
        .select("id, action, old_value, new_value, actor_id, actor_role, notes, created_at")
        .eq("complaint_id", complaint_id)
        .order("created_at", desc=False)
        .execute()
    )

    audit_trail = [
        AuditLogEntry(
            id=log["id"],
            action=log["action"],
            old_value=log.get("old_value"),
            new_value=log.get("new_value"),
            actor_id=str(log["actor_id"]) if log.get("actor_id") else None,
            actor_role=log.get("actor_role"),
            notes=log.get("notes"),
            created_at=log["created_at"],
        )
        for log in (audit_result.data or [])
    ]

    return ComplaintDetailWithAudit(
        id=complaint["id"],
        description=complaint.get("description"),
        category=complaint.get("category"),
        severity=complaint.get("severity"),
        status=complaint["status"],
        confidence_score=complaint.get("confidence_score"),
        ai_description=complaint.get("ai_description"),
        photo_url=complaint.get("photo_url"),
        latitude=complaint.get("latitude"),
        longitude=complaint.get("longitude"),
        ward_id=complaint.get("ward_id"),
        duplicate_of=complaint.get("duplicate_of"),
        field_worker=complaint.get("field_worker"),
        department_id=complaint.get("department_id"),
        assigned_to=complaint.get("assigned_to"),
        sla_deadline=str(complaint["sla_deadline"]) if complaint.get("sla_deadline") else None,
        resolved_at=str(complaint["resolved_at"]) if complaint.get("resolved_at") else None,
        closed_at=str(complaint["closed_at"]) if complaint.get("closed_at") else None,
        resolution_photo_url=complaint.get("resolution_photo_url"),
        resolution_notes=complaint.get("resolution_notes"),
        created_at=complaint["created_at"],
        updated_at=complaint.get("updated_at"),
        ward_name=ward_name,
        department_name=department_name,
        official_name=official_name,
        audit_trail=audit_trail,
    )


# ---------------------------------------------------------------------------
# POST /api/complaints/{id}/classify — Trigger or re-run AI pipeline
# ---------------------------------------------------------------------------

@app.post(
    "/api/complaints/{complaint_id}/classify",
    tags=["Complaints"],
    summary="Trigger or re-run AI classification and routing on an existing complaint",
    responses={503: {"description": "Classifier unavailable. The saved report can be retried."}},
    dependencies=[Depends(limit_staff_ip)],
)
async def classify_complaint_endpoint(
    complaint_id: str,
    request: Request,
    response: Response,
    admin=Depends(active_admin),
):
    limit_ai_trigger(request, response, admin["id"])
    """
    On-demand trigger to assess an existing complaint and route it.
    Useful for testing, backfilling, or admin re-evaluation.
    """
    res = (
        supabase_admin.table("complaints")
        .select("id, photo_url, description, latitude, longitude")
        .eq("id", complaint_id)
        .execute()
    )
    if not res.data:
        raise HTTPException(status_code=404, detail="Complaint not found")

    c = res.data[0]
    photo_url = c.get("photo_url")
    if not photo_url:
        raise HTTPException(status_code=400, detail="Complaint has no photo_url to classify")

    claim = (supabase_admin.table("complaints").update({"status": "Processing"})
             .eq("id", complaint_id).in_("status", ["Submitted", "Low-Confidence"]).execute())
    if not claim.data:
        raise HTTPException(409, "Only pending or unreviewed tickets can be classified.")
    result = await run_complaint_pipeline(
        complaint_id=complaint_id,
        photo_url=photo_url,
        user_description=c.get("description"),
        latitude=c.get("latitude"),
        longitude=c.get("longitude"),
    )
    if result.get("provider_unavailable"):
        raise HTTPException(503, result["error"])
    return result


# ---------------------------------------------------------------------------
# POST /api/sla/check — Manually trigger SLA escalation scan
# ---------------------------------------------------------------------------

@app.post(
    "/api/sla/check",
    tags=["System"],
    summary="Manually trigger SLA breach check and escalation",
)
async def manual_sla_check(admin=Depends(active_admin)):
    """
    On-demand SLA breach scanner. Useful for testing or admin-triggered checks.
    The background worker already runs this every 60 seconds automatically.
    """
    count = await check_and_escalate_sla_breaches()
    return {
        "escalated_count": count,
        "message": f"SLA check complete. {count} complaint(s) escalated." if count else "No SLA breaches found.",
    }


# ---------------------------------------------------------------------------
# POST /api/complaints/{id}/confirm — Citizen confirms resolution (FR-C7)
# ---------------------------------------------------------------------------

@app.post(
    "/api/complaints/{complaint_id}/confirm",
    response_model=ResolutionActionResponse,
    tags=["Citizen Resolution Loop"],
    summary="Citizen confirms issue resolution (FR-C7: Resolved -> Closed)",
    dependencies=[Depends(limit_citizen_ip)],
)
async def confirm_resolution(
    complaint_id: str,
    response: Response,
    body: Optional[ConfirmResolutionRequest] = None,
    user_id: str = Depends(signed_in_user),
):
    """
    FR-C7: Citizen confirms that the reported issue has been satisfactorily resolved.
    Transitions complaint status from 'Resolved' to 'Closed' and records an audit log entry.
    """
    enforce_citizen_actor_limit(response, user_id)
    res = (
        supabase_admin.table("complaints")
        .select("id, status")
        .eq("id", complaint_id).eq("user_id", user_id)
        .execute()
    )
    if not res.data:
        raise HTTPException(status_code=404, detail="Complaint not found")

    complaint = res.data[0]
    if complaint["status"] != "Resolved":
        raise HTTPException(
            status_code=400,
            detail=f"Only complaints in 'Resolved' status can be confirmed (current: '{complaint['status']}').",
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    changed = supabase_admin.table("complaints").update({
        "status": "Closed",
        "closed_at": now_iso,
    }).eq("id", complaint_id).eq("user_id", user_id).eq("status", "Resolved").execute()
    if not changed.data:
        raise HTTPException(409, "The ticket has already changed.")

    notes = (body.notes.strip() if body and body.notes else "") or "Citizen confirmed resolution. Ticket closed."
    audit_entry = {
        "complaint_id": complaint_id,
        "actor_role": "citizen",
        "actor_id": user_id,
        "action": "citizen_confirmed",
        "old_value": "Resolved",
        "new_value": "Closed",
        "notes": notes,
    }
    supabase_admin.table("audit_logs").insert(audit_entry).execute()

    logger.info(f"Complaint {complaint_id} confirmed by citizen -> Closed")
    return ResolutionActionResponse(
        id=complaint_id,
        status="Closed",
        message="Resolution confirmed successfully. Complaint is now Closed.",
    )


# ---------------------------------------------------------------------------
# POST /api/complaints/{id}/dispute — Citizen disputes resolution (FR-C7)
# ---------------------------------------------------------------------------

@app.post(
    "/api/complaints/{complaint_id}/dispute",
    response_model=ResolutionActionResponse,
    tags=["Citizen Resolution Loop"],
    summary="Citizen disputes resolution (FR-C7: Resolved -> Reopened)",
    dependencies=[Depends(limit_citizen_ip)],
)
async def dispute_resolution(
    complaint_id: str,
    response: Response,
    user_id: str = Depends(signed_in_user),
    reason: str = Form(..., description="Explanation of why the issue is still unresolved"),
    photo: Optional[UploadFile] = File(None, description="Optional photo proof of unresolved issue"),
):
    """
    FR-C7: Citizen disputes that the issue was resolved (e.g. work incomplete or sub-par).
    Transitions complaint status from 'Resolved' to 'Reopened' and logs the citizen's dispute notes and proof photo.
    """
    enforce_citizen_actor_limit(response, user_id)
    res = (
        supabase_admin.table("complaints")
        .select("id, status")
        .eq("id", complaint_id).eq("user_id", user_id)
        .execute()
    )
    if not res.data:
        raise HTTPException(status_code=404, detail="Complaint not found")

    complaint = res.data[0]
    if complaint["status"] != "Resolved":
        raise HTTPException(
            status_code=400,
            detail=f"Only complaints in 'Resolved' status can be disputed (current: '{complaint['status']}').",
        )

    dispute_photo_url = None
    if photo:
        try:
            photo_bytes = await photo.read()
            ext = photo.filename.split(".")[-1] if photo.filename else "jpg"
            file_name = f"dispute-{uuid.uuid4().hex}.{ext}"
            supabase_admin.storage.from_("complaint-photos").upload(
                path=file_name,
                file=photo_bytes,
                file_options={"content-type": photo.content_type or "image/jpeg"},
            )
            dispute_photo_url = supabase_admin.storage.from_("complaint-photos").get_public_url(file_name)
        except Exception as e:
            logger.warning(f"Could not upload dispute photo: {e}")

    # Reopen ticket
    changed = supabase_admin.table("complaints").update({
        "status": "Reopened",
    }).eq("id", complaint_id).eq("user_id", user_id).eq("status", "Resolved").execute()
    if not changed.data:
        raise HTTPException(409, "The ticket has already changed.")

    notes_str = f"Citizen disputed resolution: {reason.strip()}"
    if dispute_photo_url:
        notes_str += f" | Proof photo: {dispute_photo_url}"

    audit_entry = {
        "complaint_id": complaint_id,
        "actor_role": "citizen",
        "actor_id": user_id,
        "action": "citizen_disputed",
        "old_value": "Resolved",
        "new_value": "Reopened",
        "notes": notes_str,
    }
    supabase_admin.table("audit_logs").insert(audit_entry).execute()

    logger.info(f"Complaint {complaint_id} disputed by citizen -> Reopened")
    return ResolutionActionResponse(
        id=complaint_id,
        status="Reopened",
        message="Resolution disputed. Complaint has been reopened and returned to the department queue.",
    )


# ---------------------------------------------------------------------------
# POST /api/complaints/{id}/resolve — Official marks complaint Resolved (FR-O4)
# ---------------------------------------------------------------------------

@app.post(
    "/api/complaints/{complaint_id}/resolve",
    response_model=ResolutionActionResponse,
    tags=["Official Actions"],
    summary="Mark complaint as Resolved (FR-O4: Official attaches proof & notes)",
)
def resolve_complaint(
    complaint_id: uuid.UUID, resolution_notes: str = Form(..., max_length=2000),
    resolution_photo: UploadFile = File(...), officer=Depends(ward_officer),
):
    updated = officer_resolve(complaint_id, resolution_notes, resolution_photo, officer)
    return ResolutionActionResponse(**updated, message="Resolution submitted for citizen verification.")


# ---------------------------------------------------------------------------
# POST /api/sla/auto-close — Trigger auto-close check for Resolved complaints
# ---------------------------------------------------------------------------

@app.post(
    "/api/sla/auto-close",
    tags=["System"],
    summary="Trigger auto-close check for Resolved complaints older than 7 days",
)
async def manual_auto_close_check(days: int = Query(7, ge=1, le=30), admin=Depends(active_admin)):
    count = await check_and_autoclose_resolved_complaints(days_threshold=days)
    return {
        "closed_count": count,
        "message": f"{count} complaint(s) auto-closed after {days} days in Resolved." if count else "No stale resolved complaints found.",
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host=settings.host,
        port=settings.port,
        reload=True,
    )
