"""Ward officer queues and audited ticket actions."""
from io import BytesIO
from uuid import UUID, uuid4
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field

from admin_dashboard import Category, active_staff, all_rows, rows
from database import supabase_admin

router = APIRouter(prefix="/api/admin/officer", tags=["Ward officers"])
PROOF_LIMIT = 8 * 1024 * 1024


def ward_officer(staff=Depends(active_staff)):
    if staff["role"] != "official":
        raise HTTPException(403, "A ward officer account is required.")
    return staff


def officer_workspace(officer):
    wards = rows(supabase_admin.table("wards").select("id,code,name")
                 .eq("area_officer_id", officer["id"]).order("code"))
    reports = []
    if wards:
        reports = all_rows(
            supabase_admin.table("complaints")
            .select("id,category,severity,status,created_at,description,photo_url,field_worker,"
                    "sla_deadline,ward_id,departments(name),wards!inner(area_officer_id)")
            .eq("wards.area_officer_id", officer["id"])
            .in_("status", ["Low-Confidence", "Assigned", "In Progress", "Reopened", "Escalated"])
            .order("sla_deadline", nullsfirst=False).order("created_at").order("id")
        )
    return {"role": "official", "officer": officer["display_name"], "wards": wards, "reports": reports}


class Action(BaseModel):
    action: Literal["start", "review", "dismiss"]
    worker: str | None = Field(default=None, max_length=120)
    category: Category | None = None
    severity: Literal["low", "medium", "high"] | None = None
    notes: str | None = Field(default=None, max_length=2000)


def transition(actor, ticket, action, worker=None, category=None, severity=None, notes=None, proof=None):
    status = rows(supabase_admin.rpc("officer_ticket_action", {
        "p_actor": actor["id"], "p_ticket": str(ticket), "p_action": action,
        "p_worker": worker, "p_category": category, "p_severity": severity,
        "p_notes": notes, "p_proof": proof,
    }))
    return {"id": str(ticket), "status": status}


@router.post("/tickets/{ticket_id}/action")
def take_action(ticket_id: UUID, body: Action, officer=Depends(ward_officer)):
    return transition(officer, ticket_id, **body.model_dump())


def proof_jpeg(raw):
    try:
        with Image.open(BytesIO(raw)) as photo:
            if photo.format not in ("JPEG", "PNG", "WEBP") or photo.width * photo.height > 24_000_000:
                raise ValueError("Unsupported image")
            photo.thumbnail((2048, 2048))
            output = BytesIO()
            ImageOps.exif_transpose(photo).convert("RGB").save(output, "JPEG", quality=85)
            return output.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "Choose a valid JPEG, PNG or WebP photo under 24 megapixels.") from exc


@router.post("/tickets/{ticket_id}/resolve")
def resolve(ticket_id: UUID, resolution_notes: str = Form(..., max_length=2000),
            resolution_photo: UploadFile = File(...), officer=Depends(ward_officer)):
    if not resolution_notes.strip():
        raise HTTPException(422, "Describe the completed work.")
    found = rows(supabase_admin.table("complaints").select("status,wards!inner(area_officer_id)")
                 .eq("id", str(ticket_id)).eq("wards.area_officer_id", officer["id"]))
    if not found:
        raise HTTPException(403, "Ticket outside your assigned ward.")
    if found[0]["status"] not in ("In Progress", "Escalated"):
        raise HTTPException(409, "Start work before resolving this ticket.")
    raw = resolution_photo.file.read(PROOF_LIMIT + 1)
    if len(raw) > PROOF_LIMIT:
        raise HTTPException(413, "Choose a photo under 8 MB.")
    jpg = proof_jpeg(raw)
    bucket = supabase_admin.storage.from_("complaint-photos")
    path = f"resolution/{ticket_id}/{uuid4().hex}.jpg"
    bucket.upload(path, jpg, {"content-type": "image/jpeg"})
    try:
        return transition(officer, ticket_id, "resolve", notes=resolution_notes.strip(), proof=bucket.get_public_url(path))
    except Exception:
        try:
            bucket.remove([path])
        except Exception:
            pass
        raise
