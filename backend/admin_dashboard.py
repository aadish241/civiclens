"""City administration endpoints. Every live operation requires an active admin."""

from copy import copy
from datetime import datetime, time, timedelta, timezone
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from postgrest.exceptions import APIError
from pydantic import BaseModel, Field, FiniteFloat, model_validator
try:
    from supabase_auth.errors import AuthError
except ImportError:
    from gotrue.errors import AuthError

from config import get_settings
from database import supabase_admin
from rate_limiter import enforce_staff_actor_limit, limit_read, limit_staff_ip

router = APIRouter(prefix="/api/admin", tags=["City administration"])
bearer = HTTPBearer(auto_error=False)
CITY_TIME = timezone(timedelta(hours=5, minutes=30))
Category = Literal["pothole", "garbage", "streetlight", "water_leak", "other"]


def rows(query):
    try:
        return query.execute().data or []
    except APIError as exc:
        if exc.code == "42501":
            raise HTTPException(403, "This action is outside your assigned access.") from exc
        if exc.code in {"23505", "23503", "P0001"}:
            raise HTTPException(
                409,
                "The records changed or conflict with an existing entry. Refresh and check your selection.",
            ) from exc
        if exc.code in {"23514", "22023", "XX000"}:
            raise HTTPException(
                422, "Check the record values and polygon coordinates."
            ) from exc
        if exc.code == "PGRST202":
            raise HTTPException(
                503, "Apply the dashboard database migrations through 005 to use this action."
            ) from exc
        raise HTTPException(
            502, "The database could not complete this request."
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(503, "The database is temporarily unavailable.") from exc


def signed_in_user(
    response: Response, credentials: HTTPAuthorizationCredentials = Depends(bearer)
):
    response.headers["Cache-Control"] = "no-store"
    if not credentials:
        raise HTTPException(401, "Sign in to CivicLens.")
    try:
        user = supabase_admin.auth.get_user(credentials.credentials).user
    except AuthError as exc:
        if getattr(exc, "status", 401) not in (400, 401, 403):
            raise HTTPException(
                503, "Sign-in verification is temporarily unavailable."
            ) from exc
        raise HTTPException(401, "Your session has expired. Sign in again.") from exc
    except httpx.RequestError as exc:
        raise HTTPException(
            503, "Sign-in verification is temporarily unavailable."
        ) from exc
    if not user:
        raise HTTPException(401, "Sign in again.")
    return str(user.id)


def active_admin(
    response: Response,
    _ip_limit=Depends(limit_staff_ip),
    user_id=Depends(signed_in_user),
):
    enforce_staff_actor_limit(response, user_id)
    staff = rows(
        supabase_admin.table("officials")
        .select("id,display_name")
        .eq("id", user_id)
        .eq("role", "admin")
        .eq("is_active", True)
    )
    if not staff:
        raise HTTPException(403, "This account needs an active city admin role.")
    return staff[0]


def active_staff(
    response: Response,
    _ip_limit=Depends(limit_staff_ip),
    user_id=Depends(signed_in_user),
):
    enforce_staff_actor_limit(response, user_id)
    staff = rows(supabase_admin.table("officials").select("id,display_name,role")
                 .eq("id", user_id).eq("is_active", True))
    if not staff or staff[0]["role"] not in ("admin", "official"):
        raise HTTPException(403, "This account needs an active dashboard role.")
    return staff[0]


@router.get("/auth-config", dependencies=[Depends(limit_read)])
def auth_config():
    settings = get_settings()
    return {"url": settings.supabase_url, "key": settings.supabase_anon_key}


def all_rows(query):
    result = []
    while True:
        batch = rows(copy(query).range(len(result), len(result) + 499))
        result.extend(batch)
        if len(batch) < 500:
            return result


@router.get("/workspace")
def workspace(days: int = Query(30, ge=1, le=90), admin=Depends(active_staff)):
    if admin["role"] == "official":
        from officer_workflow import officer_workspace
        return officer_workspace(admin)
    today = datetime.now(CITY_TIME).date()
    start = datetime.combine(today - timedelta(days=days - 1), time.min, CITY_TIME)
    fields = "id,category,ward_id,department_id,created_at,status,resolved_at,sla_deadline"
    complaints = all_rows(
        supabase_admin.table("complaints")
        .select(fields)
        .gte("created_at", start.isoformat())
        .order("created_at")
        .order("id")
    )
    return {
        "role": "admin",
        "admin": admin["display_name"],
        "today": today.isoformat(),
        "reports": complaints,
        "departments": all_rows(
            supabase_admin.table("departments")
            .select("id,name")
            .order("name")
            .order("id")
        ),
        "wards": all_rows(
            supabase_admin.table("wards")
            .select("*")
            .order("code")
            .order("id")
        ),
        "routing": all_rows(
            supabase_admin.table("category_routing")
            .select("id,category,ward_id,department_id")
            .order("category")
            .order("id")
        ),
        "officers": all_rows(supabase_admin.table("officials").select("id,display_name")
                            .eq("role", "official").eq("is_active", True).order("display_name").order("id")),
        "sla": all_rows(
            supabase_admin.table("sla_rules")
            .select("id,category,severity,resolution_hours")
            .order("category")
            .order("id")
        ),
        "clusters": all_rows(
            supabase_admin.table("abuse_clusters")
            .select("*")
            .order("created_at", desc=True)
            .order("id")
        ),
    }


class NamedRecord(BaseModel):
    name: str = Field(min_length=1, max_length=120, pattern=r"\S")


class Polygon(BaseModel):
    type: Literal["Polygon"]
    coordinates: list[list[tuple[FiniteFloat, FiniteFloat]]]

    @model_validator(mode="after")
    def validate_rings(self):
        if not self.coordinates:
            raise ValueError("A boundary needs an exterior ring.")
        for ring in self.coordinates:
            if len(set(ring)) < 3 or ring[0] != ring[-1]:
                raise ValueError(
                    "Each polygon ring must close around at least three points."
                )
            if any(abs(lng) > 180 or abs(lat) > 90 for lng, lat in ring):
                raise ValueError("Use longitude and latitude in degrees.")
        return self


class Ward(NamedRecord):
    code: str = Field(min_length=1, max_length=30, pattern=r"\S")
    boundary: Polygon


class Routing(BaseModel):
    category: Category
    ward_id: UUID | None = None
    department_id: UUID


class SLA(BaseModel):
    resolution_hours: int = Field(gt=0, le=2_147_483_647)


def save(table, record, record_id):
    data = record.model_dump(mode="json")
    for key in ("name", "code"):
        if key in data:
            data[key] = data[key].strip()
    target = supabase_admin.table(table)
    result = rows(
        target.insert(data)
        if record_id is None
        else target.update(data).eq("id", str(record_id))
    )
    if not result:
        raise HTTPException(404, "The record no longer exists.")
    return {"id": result[0]["id"]}


@router.post("/departments", status_code=201)
def add_department(record: NamedRecord, admin=Depends(active_admin)):
    return save("departments", record, None)


@router.put("/departments/{record_id}")
def edit_department(record_id: UUID, record: NamedRecord, admin=Depends(active_admin)):
    return save("departments", record, record_id)


@router.post("/wards", status_code=201)
def add_ward(record: Ward, admin=Depends(active_admin)):
    return save("wards", record, None)


@router.put("/wards/{record_id}")
def edit_ward(record_id: UUID, record: Ward, admin=Depends(active_admin)):
    return save("wards", record, record_id)


class AreaAssignment(BaseModel):
    officer_id: UUID


@router.put("/wards/{ward_id}/officer")
def assign_area_officer(ward_id: UUID, assignment: AreaAssignment, admin=Depends(active_admin)):
    officer = str(assignment.officer_id)
    if not rows(supabase_admin.table("officials").select("id").eq("id", officer)
                .eq("role", "official").eq("is_active", True)):
        raise HTTPException(422, "Choose an active ward officer.")
    if not rows(supabase_admin.table("wards").update({"area_officer_id": officer}).eq("id", str(ward_id))):
        raise HTTPException(404, "Ward no longer exists.")
    return {"id": ward_id}


@router.post("/routing", status_code=201)
def add_routing(record: Routing, admin=Depends(active_admin)):
    if record.ward_id is None:
        raise HTTPException(
            422,
            "Select a ward for a new override. Edit the existing city default to change it.",
        )
    return save("category_routing", record, None)


@router.put("/routing/{record_id}")
def edit_routing(record_id: UUID, record: Routing, admin=Depends(active_admin)):
    # A rule keeps its category and scope; only its destination changes.
    target = supabase_admin.table("category_routing").update(
        {"department_id": str(record.department_id)}
    )
    if not rows(target.eq("id", str(record_id))):
        raise HTTPException(404, "Routing rule no longer exists.")
    return {"id": record_id}


@router.delete("/routing/{record_id}", status_code=204)
def remove_override(record_id: UUID, admin=Depends(active_admin)):
    if not rows(
        supabase_admin.table("category_routing")
        .delete()
        .eq("id", str(record_id))
        .not_.is_("ward_id", "null")
    ):
        raise HTTPException(409, "Only an existing ward override can be removed.")
    return Response(status_code=204)


@router.put("/sla/{record_id}")
def edit_sla(record_id: UUID, record: SLA, admin=Depends(active_admin)):
    return save("sla_rules", record, record_id)


class Review(BaseModel):
    action: Literal["dismiss", "review", "suspend", "merge"]
    complaint_id: UUID | None = None


@router.get("/clusters/{cluster_id}/reports")
def cluster_reports(cluster_id: UUID, admin=Depends(active_admin)):
    found = rows(
        supabase_admin.table("abuse_clusters")
        .select("complaint_ids")
        .eq("id", str(cluster_id))
    )
    if not found:
        raise HTTPException(404, "Cluster no longer exists.")
    ids = found[0]["complaint_ids"]
    reports = []
    for offset in range(0, len(ids), 50):
        reports.extend(
            rows(
                supabase_admin.table("complaints")
                .select("id,category,description,status,created_at,photo_url")
                .in_("id", ids[offset : offset + 50])
            )
        )
    return reports


@router.post("/clusters/{cluster_id}/review")
def review_cluster(cluster_id: UUID, review: Review, admin=Depends(active_admin)):
    if review.action in ("merge", "suspend") and not review.complaint_id:
        raise HTTPException(422, "Choose a report from this cluster.")
    if review.action == "merge":
        cluster = rows(supabase_admin.table("abuse_clusters").select("*").eq("id", str(cluster_id)))
        if cluster and cluster[0].get("kind") == "burst":
            raise HTTPException(422, "A reporting burst alone cannot establish a duplicate.")
    rows(
        supabase_admin.rpc(
            "admin_review_cluster",
            {
                "p_cluster": str(cluster_id),
                "p_actor": admin["id"],
                "p_action": review.action,
                "p_complaint": str(review.complaint_id)
                if review.complaint_id
                else None,
            },
        )
    )
    return {"ok": True}
