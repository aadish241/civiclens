# CivicLens — Comprehensive Coding Agent Handoff & Context Guide

> **Classifier update** — The live code now uses quantized CLIP ViT-B/32 through ONNX Runtime. The Gemini descriptions below document the earlier implementation. See `backend/ai_service.py` for inference, `backend/prepare_clip.py` for model preparation, and `backend/clip_assets/` for the category and priority prompts.

> **Purpose**: Complete architectural, codebase, database, workflow, and status reference so another coding agent can immediately understand **what CivicLens is**, **everything implemented so far**, **exact file/symbol locations**, **verified quirks/bugs**, and **everything still pending**, without needing to rediscover the codebase from scratch.
>
> **Last Verified Against Codebase**: Commit `2eaa80e` on `main` + complete Admin/Ward Officer Dashboard (`admin-dashboard/`), Duplicate & Burst Screening (`report_screening.py`, migrations `004`/`005`), Expo SDK 58 upgrades, `demo/thapar/`, and automated unit tests (`backend/tests/`).

---

## 1. Project Overview & Domain Context

**CivicLens** is an AI-powered civic complaint triage, geospatial routing, and municipal accountability platform built for an academic capstone/course project (CSE, Thapar Institute of Engineering and Technology, Patiala; Team: Aadish Jain, Adarsh Sharma, Kovid Kumar).

### Core Problem Being Solved
Traditional civic grievance portals fail because:
1. Citizens misroute complaints across municipal departments.
2. Tickets stagnate without enforceable Service-Level Agreements (SLAs) or automatic escalation.
3. Officials can prematurely mark tickets "Resolved" without proof or citizen sign-off.
4. Open portals allowing gallery uploads are easily spammed or flooded with duplicates.

### Core CivicLens Architecture & Solution
CivicLens enforces structural accountability using a decoupled 3-tier architecture:
1. **Mobile Client (`civiclens-app/`, React Native + Expo SDK 57)**: Live-camera-only reporting (gallery blocked), auto-GPS capture, 8-digit Email OTP onboarding, live ticket tracking with 2.5s auto-polling, official proof verification (Confirm/Dispute), and a 5km Haversine geofenced community feed with anonymous upvoting.
2. **Cloud Data Tier (Supabase — PostgreSQL 15 + PostGIS + Auth + Storage)**: Relational schema, spatial polygon ward boundaries (`wards`), routing & SLA lookup tables, immutable audit ledger (`audit_logs`), trigger-synced upvotes (`complaint_upvotes`), Row-Level Security (RLS), and `complaint-photos` object storage.
3. **Autonomous Backend & Daemon (`backend/`, Python + FastAPI + Asyncio)**: REST API endpoints plus two background `asyncio` loops inside FastAPI's `lifespan` — a **3-second AI poller** (Google Gemini multimodal classification + PostGIS spatial routing + SLA calculation) and a **60-second SLA scheduler** (breach escalation + 7-day auto-closure).

### Pilot Region & Coordinate Anchor
- **Pilot City**: Patiala, Punjab, India.
- **Anchor Location**: Thapar University Campus (`30.3560° N, 76.3570° E`), inside Ward `W-01` (`Thapar / Bhadson Road`).
- **5 Seeded Wards**: `W-01` through `W-05` defined as approximate WGS-84 bounding-box polygons in `supabase/seed.sql`.

### Tech Stack Evolution (Spec vs Reality)
`requirements.md` initially proposed a React+Tailwind PWA, Redis+Celery, Claude/GPT-4, JWT auth, and Twilio/SendGrid. During implementation, the team pivoted to:
- **Mobile Frontend**: React Native + Expo SDK 57 (instead of PWA)
- **Database/Auth/Storage**: Supabase (PostgreSQL 15 + PostGIS + Supabase Auth + Storage)
- **AI Vision**: Google Gemini REST API via `httpx` (instead of Claude/GPT-4 or `google-generativeai` SDK)
- **Background Workers**: FastAPI `lifespan` `asyncio` background tasks (instead of Redis + Celery)

---

## 2. Repository Structure & File Inventory

```text
civiclens/
├── AGENT_CONTEXT.md                  # THIS FILE — comprehensive agent handoff context
├── README.md                         # Project overview, architecture, roadmap
├── requirements.md                   # Formal FR-C/O/A/AI/L/T/S & NFR-1..12 specs
├── .gitignore                        # NOTE: contains `lib/` bug ignoring src/lib/ (see §9.1)
│
├── backend/                          # ACTIVE — FastAPI API + Asyncio Background Daemons
│   ├── main.py                       # FastAPI app, lifespan workers (AI 3s + SLA 60s), 11 endpoints
│   ├── ai_service.py                 # Gemini REST vision pipeline + 3-model fallback chain
│   ├── routing_service.py            # PostGIS ward RPC, dept lookup, official RPC, SLA RPC, audit log
│   ├── sla_scheduler.py              # SLA breach scanner + 7-day Resolved auto-close logic
│   ├── schemas.py                    # Pydantic request/response schemas & enums
│   ├── config.py                     # pydantic-settings loading backend/.env (incl. RATE_LIMIT_*)
│   ├── rate_limiter.py               # In-memory sliding-window rate limiter (FR-T3 / NFR-7)
│   ├── database.py                   # supabase_admin (service_role) & supabase_public (anon)
│   ├── requirements.txt              # Python deps (fastapi, uvicorn, supabase, pydantic, httpx, etc.)
│   ├── .env.example                  # Required backend env var template
│   ├── .gitignore                    # Backend gitignore
│   ├── migrations/
│   │   └── 003_complaint_upvotes.sql # complaint_upvotes table, upvote_count column, trigger, RLS
│   ├── tests/
│   │   ├── __init__.py
│   │   ├── test_api_endpoints.py     # Pytest TestClient smoke tests (health, list, heatmap, 404)
│   │   └── test_rate_limiter.py      # Sliding-window & FastAPI 429 integration tests
│   ├── test_api.py                   # Manual httpx smoke script against localhost:8000
│   ├── test_ai_pipeline.py           # Manual Phase 3 verification script (hardcoded complaint UUID)
│   └── create_user.py                # One-off dev script creating aadish241@gmail.com + backfilling complaints
│
├── civiclens-app/                    # ACTIVE — React Native / Expo SDK 57 Mobile Client
│   ├── App.js                        # Root AuthContext provider, NavigationContainer, Stack & 5-Tab Bar
│   ├── app.json                      # Expo config (scheme: civiclensapp, reactCompiler: true)
│   ├── package.json                  # Expo ~57.0.21, React 19.2.3, RN 0.86.3, React Nav v7, Supabase v2
│   ├── .env.example                  # Mobile env template (EXPO_PUBLIC_SUPABASE_URL/ANON_KEY/API_URL)
│   ├── .gitignore                    # Expo gitignore
│   └── src/
│       ├── constants/
│       │   ├── design.js             # ACTIVE design tokens (Colors, Shadows, Radius, FontSize, Spacing)
│       │   └── theme.ts              # UNUSED Expo starter template file
│       ├── context/
│       │   └── AuthContext.js        # React context + useAuth() hook
│       ├── lib/                      # ⚠️ IGNORED BY ROOT .gitignore (`lib/`) — NOT ON GITHUB!
│       │   ├── api.js                # FastAPI HTTP client (8s timeout + Metro host IP auto-discovery)
│       │   └── supabase.js           # Supabase client singleton with AsyncStorage persistence
│       ├── screens/
│       │   ├── HomeScreen.js         # Welcome header, latest user complaint card, Report CTA
│       │   ├── SubmitComplaintScreen.js # Live camera + GPS (Thapar fallback) + direct Supabase insert
│       │   ├── ComplaintDetailScreen.js # Status, AI card, ward/SLA, official proof, confirm/dispute, audit trail
│       │   ├── MyComplaintsScreen.js # Authenticated user's complaint list
│       │   ├── NeighbourhoodScreen.js# 5km Haversine active-issue feed + optimistic atomic upvoting
│       │   ├── ProfileScreen.js      # User avatar/initials, email, total/resolved/pending counts, sign out
│       │   ├── LoginScreen.js        # Email/password sign-in + 5-attempt / 60s client lockout
│       │   ├── SignupScreen.js       # 3-step signup (Info -> 8-digit Email OTP -> Password + profile upsert)
│       │   ├── ForgotPasswordScreen.js # 3-step recovery (Email -> 8-digit Recovery OTP -> New Password)
│       │   └── StatusScreen.js       # Legacy simpler status screen (still in Stack navigator)
│       ├── components/               # UNUSED Expo create-expo-app starter template TSX/CSS files
│       ├── hooks/                    # UNUSED Expo starter theme hooks
│       └── global.css                # UNUSED Expo starter CSS
│
├── supabase/                         # Database Schema & Pilot Seed Data
│   ├── schema.sql                    # Full DDL (11 core tables, indexes, RLS, storage bucket, 3 RPCs)
│   └── seed.sql                      # 5 Patiala departments, 5 ward polygons, 5 category_routing rules
│
├── Documentation/                    # Project & Evaluation Documentation
│   ├── api.md                        # FastAPI + Supabase PostgREST endpoint reference
│   ├── design.md                     # Architecture, Mermaid ER diagram, end-to-end sequence diagram
│   ├── evaluation-defense-guide.md   # Comprehensive viva defense guide, demo script, Q&A
│   ├── test-plan.md                  # 25 FR/NFR test cases & evaluation metrics table
│   ├── user-manual.md                # Citizen operating manual
│   ├── CivicLens_Project_Report_Latex.tex # Formal academic LaTeX report
│   ├── CivicLens_Pitch_Deck.pptx     # Presentation deck
│   └── assets/                       # ER diagram PNG & home_screen.jpg screenshot
│
├── app/                              # LEGACY Week-1 Skeleton Prototype (superseded by civiclens-app/)
│   ├── App.js                        # Old 2-screen stack (Submit -> Status)
│   └── src/                          # Old SubmitComplaintScreen, StatusScreen, supabase.js
│
└── antigravity_export/               # Gitignored exported prior planning transcript
```

---

## 3. System Architecture & Runtime Data Flows

### 3.1 Critical Architectural Reality: Dual Backend + Direct Supabase Pattern
The mobile app does **not** route all operations exclusively through FastAPI. Depending on the screen, it uses either direct Supabase PostgREST/Storage or the FastAPI server:

1. **Complaint Submission (`SubmitComplaintScreen.js`) — Direct Supabase**:
   - Even though `civiclens-app/src/lib/api.js` defines `submitComplaintToBackend()` targeting `POST /api/complaints`, `SubmitComplaintScreen.js` imports it **but does not call it**.
   - Instead, `SubmitComplaintScreen.js` reads the photo as Base64 via `expo-file-system/legacy`, uploads directly to Supabase Storage bucket `complaint-photos`, and inserts a row directly into Supabase `complaints` (`status: 'Submitted'`, `category: 'pending'`). This delivers `< 1s` intake latency and works even when FastAPI isn't reachable over mobile LAN.
   - *(See Bug #2 in Section 9: `SubmitComplaintScreen.js` currently forgets to include `user_id` on insert.)*

2. **Autonomous AI Poller (`poll_unprocessed_complaints` in `backend/main.py`)**:
   - Runs continuously every **3 seconds** in FastAPI's `lifespan`.
   - Queries `complaints` where `status = 'Submitted' AND category = 'pending'` (oldest first, `LIMIT 5`).
   - Atomically updates `status = 'Processing'` (optimistic lock against double-processing) and spawns `asyncio.create_task(run_complaint_pipeline(...))`.
   - This automatically catches complaints inserted directly by the mobile app into Supabase!

3. **Complaint Detail Retrieval & Live Polling (`ComplaintDetailScreen.js`)**:
   - Calls `fetchComplaintDetail(complaintId)` (`GET http://<host>:8000/api/complaints/{id}`) with an **8-second `AbortController` timeout**.
   - **If FastAPI succeeds**: displays joined `ward_name`, `department_name`, `official_name`, SLA deadline, and real rows from `audit_logs`.
   - **If FastAPI fails/times out**: transparently falls back to querying `supabase.from('complaints').select('*').eq('id', complaintId).single()`, maps `ward_id` / `department_id` via hardcoded `KNOWN_WARDS` / `KNOWN_DEPARTMENTS` maps, and synthesizes a client-side `audit_trail` array from status/timestamp columns.
   - Auto-polls every **2.5 seconds** while `status` is `'Submitted'`, `'Processing'`, or `category === 'pending'`.

4. **Citizen Verification & Official Resolution Actions (`ComplaintDetailScreen.js`) — FastAPI Only**:
   - **Confirm** -> `POST /api/complaints/{id}/confirm`
   - **Dispute** -> `POST /api/complaints/{id}/dispute` (with optional camera photo multipart upload)
   - **Dev Simulate Official Resolve** -> `POST /api/complaints/{id}/resolve`
   - **Re-run AI Classification** -> updates row back to `Submitted`/`pending` in Supabase, then hits `POST /api/complaints/{id}/classify`.

5. **Home, History, Profile, Neighbourhood Feed — Direct Supabase**:
   - `HomeScreen.js`, `MyComplaintsScreen.js`, `ProfileScreen.js`, and `NeighbourhoodScreen.js` communicate exclusively with Supabase Auth & PostgREST (`@supabase/supabase-js`).

### 3.2 Autonomous AI Classification Pipeline (`backend/ai_service.py`)
`analyze_complaint_image(photo_url, user_description=None)`:
1. Downloads image bytes from `photo_url` using `httpx.AsyncClient(timeout=20.0)` and Base64-encodes them with response `content-type`.
2. Injects `SYSTEM_PROMPT` instructing Gemini to act as "CivicLens AI" for Patiala, Punjab, returning strict JSON (`response_mime_type: "application/json"`, `temperature: 0.2`) with:
   - `category`: one of `pothole`, `garbage`, `streetlight`, `water_leak`, `other`
   - `severity`: one of `low`, `medium`, `high`
   - `confidence_score`: float `0.0` to `1.0`
   - `ai_description`: concise 1-2 sentence formal municipal assessment
   - `hazard_assessment`: public safety note or `"None"`
   - `is_civic_issue`: boolean spam/authenticity filter (`false` for selfies, keyboards, indoor objects, animals, spam)
3. **Model Fallback Chain** (raw HTTP POST via `httpx.AsyncClient(timeout=15.0)` to `generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`):
   - Tries in order: `["gemini-3.1-flash-lite", "gemini-3.6-flash", "gemini-3.5-flash"]`
   - Continues to next candidate on HTTP `429`, `503`, `404`, non-200 responses, or request exceptions.
   - Immediately returns a low-confidence non-civic fallback (`confidence=0.1`, `is_civic_issue=False`) on HTTP `400` containing `"Unable to process input image"`.
4. **Parse & Normalization**: On JSON decode error, falls back to `{category: "other", severity: "low", confidence_score: 0.5, is_civic_issue: True}`. Clamps confidence to `[0.0, 1.0]`.
5. On unrecoverable pipeline exception inside `run_complaint_pipeline()` (`backend/main.py`), updates complaint to `status="Low-Confidence"`, `category="other"`, `severity="low"`, and inserts an `ai_pipeline_failed` row into `audit_logs`.

### 3.3 Geospatial Routing & SLA Assignment (`backend/routing_service.py`)
`route_and_assign_complaint(complaint_id, ai_result, latitude=None, longitude=None)`:
1. **Ward Lookup**: Calls Supabase RPC `find_ward_for_point(lat, lng)` (`ST_Contains` first, then `ST_DWithin` 500m fallback), then fetches `wards.name`.
2. **Department Lookup**: Queries `category_routing` with `category` + `ward_id` first (ward override); if none, queries `category_routing` with `category` and `ward_id IS NULL` (city-wide default), joining `departments(name)`.
3. **Official Load-Balanced Assignment**: If both `ward_id` and `department_id` exist, calls RPC `find_official_for_complaint(p_ward_id, p_department_id)`.
4. **SLA Deadline**: Calls RPC `compute_sla_deadline(p_category, p_severity)`.
5. **Status Gate (FR-AI2)**:
   - `(not is_civic) or (confidence < settings.ai_confidence_threshold)` (default `0.6`) -> `Low-Confidence`
   - Else if `department_id is not None` -> `Assigned`
   - Else -> `Submitted`
6. Updates `complaints` and inserts an `ai_classification_and_routing` row into `audit_logs` (`actor_role="system"`).

### 3.4 SLA Escalation & Auto-Close Daemon (`backend/sla_scheduler.py`)
Called every **60 seconds** (after an initial 10s boot delay) by `poll_sla_escalations()` in `backend/main.py`:
- **`check_and_escalate_sla_breaches()`**:
  - Selects up to **20** complaints where `status IN ('Assigned', 'In Progress')`, `sla_deadline IS NOT NULL`, and `sla_deadline < NOW()` (UTC), ordered oldest-deadline first.
  - Updates `status = 'Escalated'`, calculates `overdue_hours`, and writes a `sla_escalation` entry in `audit_logs` (`actor_role='system'`).
- **`check_and_autoclose_resolved_complaints(days_threshold=7)`**:
  - Fetches up to **20** complaints with `status = 'Resolved'`, parses `resolved_at` (or fallback `updated_at`), and for any older than `days_threshold` days updates `status = 'Closed'`, sets `closed_at`, and inserts an `auto_closed` audit entry (`actor_role='system'`).

### 3.5 API Rate Limiting (`backend/rate_limiter.py`)
Protects FastAPI routes from burst abuse and Gemini cost spikes using an in-memory thread-safe `SlidingWindowRateLimiter` configured via `backend/config.py`:
- `POST /api/complaints`: `8` requests / 600s per `user_id` and per `X-Device-Fingerprint` (from `civiclens-app/src/lib/api.js` or `device_fingerprint` form field), plus `25` / 600s per IP (`limit_submit_ip` + `enforce_submit_actor_limit`).
- `POST /api/complaints/{id}/classify`: `10` / min per IP and admin `actor_id` (`limit_ai_trigger`), layered with staff limits.
- `POST /api/complaints/{id}/confirm` & `/dispute`: `20` / min per IP and citizen `user_id` (`limit_citizen_ip` + `enforce_citizen_actor_limit`).
- Staff/Admin/Officer routes (`/api/admin/*`, `/api/admin/officer/*`, `/resolve`, `/sla/*`): `60` / min per IP and staff `actor_id` (`limit_staff_ip` + `enforce_staff_actor_limit` inside `active_admin` / `active_staff`).
- Read routes (`GET /api/complaints`, `/heatmap`, `/{id}`, `/api/admin/auth-config`): `120` / min per IP + route template (`limit_read`).
- Exceeded requests return HTTP `429` with `Retry-After` and `X-RateLimit-{Limit,Remaining,Reset}` headers (exposed via CORS). `TRUST_PROXY_HEADERS` defaults to `false` so spoofed `X-Forwarded-For` headers are ignored unless enabled. Note: direct Supabase PostgREST inserts from `SubmitComplaintScreen.js` do not pass through FastAPI.

---

## 4. Database Schema, RLS, RPCs & Seed Data (`supabase/` + `backend/migrations/`)

All SQL lives in [`supabase/schema.sql`](supabase/schema.sql), [`supabase/seed.sql`](supabase/seed.sql), and [`backend/migrations/003_complaint_upvotes.sql`](backend/migrations/003_complaint_upvotes.sql).

### 4.1 Extensions
- `uuid-ossp` (`uuid_generate_v4()`)
- `postgis` (`geometry(Polygon, 4326)`, `ST_Contains`, `ST_DWithin`, `ST_Distance`, `ST_MakePoint`, `ST_SetSRID`)

### 4.2 Tables (12 Total)

| Table | Primary Key | Key Columns & Constraints | Purpose |
|---|---|---|---|
| **`users`** | `id` (UUID FK -> `auth.users`) | `phone` (unique), `display_name`, `trust_score` (real default `0.5`, check `0.0..1.0`), `is_suspended` (bool default `false`), `created_at`, `updated_at` | Citizen profiles & anti-abuse trust tracking |
| **`wards`** | `id` (UUID) | `name` (unique), `code` (unique e.g. `W-01`), `boundary` (`geometry(Polygon, 4326)` GiST indexed), `created_at` | Municipal ward boundaries |
| **`departments`** | `id` (UUID) | `name` (unique), `created_at` | Municipal departments |
| **`officials`** | `id` (UUID FK -> `auth.users`) | `department_id` (FK -> `departments`), **`display_name`** (NOT `name`), `role` (`'official' | 'supervisor' | 'admin'`), `is_active` (bool default `true`), `created_at` | Municipal staff linked to Auth |
| **`official_wards`** | `(official_id, ward_id)` | FKs to `officials`, `wards` (CASCADE) | M:N mapping officials to wards |
| **`category_routing`** | `id` (UUID) | `category`, `ward_id` (nullable FK -> `wards`), `department_id` (FK -> `departments`), `UNIQUE(category, ward_id)` | Configurable routing matrix (`ward_id IS NULL` = city default) |
| **`sla_rules`** | `id` (UUID) | `category`, `severity` (`low | medium | high`), `resolution_hours` (int > 0), `UNIQUE(category, severity)` | SLA hours matrix (15 rows seeded in `schema.sql`) |
| **`complaints`** | `id` (UUID) | Citizen: `user_id` (nullable FK -> `users`), `description`, `photo_url`, `latitude`, `longitude`; AI: `category` (default `'pending'`), `severity` (`low|medium|high`), `confidence_score` (`0..1`), `ai_description`; Routing: `ward_id`, `department_id`, `assigned_to` (FK -> `officials`); Lifecycle: `status` (9 allowed states), `is_verified` (default `false`), `sla_deadline`, `escalated_at`, `resolved_at`, `closed_at`; Proof: `resolution_photo_url`, `resolution_notes`; Anti-abuse: `perceptual_hash`, `exif_timestamp`, `exif_latitude`, `exif_longitude`, `device_fingerprint`; Timestamps: `created_at`, `updated_at`; Migration 003: `upvote_count` (int default `0`) | Core complaint lifecycle table |
| **`complaint_duplicates`** | `id` (UUID) | `canonical_id`, `duplicate_id` (FKs -> `complaints`), `match_reason`, `UNIQUE(canonical_id, duplicate_id)` | Duplicate complaint linking (FR-T4 — not yet populated in code) |
| **`audit_logs`** | `id` (bigint identity) | `complaint_id` (FK -> `complaints`), `actor_id` (FK -> `auth.users`), `actor_role`, `action`, `old_value`, `new_value`, `notes`, `prev_hash`, `row_hash`, `created_at` | Append-only audit ledger (`prev_hash`/`row_hash` currently unpopulated) |
| **`abuse_clusters`** | `id` (UUID) | `description`, `complaint_ids` (`uuid[]`), `status` (`flagged|reviewed|dismissed|actioned`), `reviewed_by`, `created_at`, `reviewed_at` | Flood/coordinated abuse review queue (FR-T5 — not yet populated in code) |
| **`complaint_upvotes`** | `id` (UUID) | `complaint_id` (FK -> `complaints`), `user_id` (FK -> `auth.users`), `created_at`, `UNIQUE(complaint_id, user_id)` | Added via `backend/migrations/003_complaint_upvotes.sql` |

### 4.3 Allowed `complaints.status` Values
`'Submitted'`, `'Processing'`, `'Low-Confidence'`, `'Assigned'`, `'In Progress'`, `'Resolved'`, `'Closed'`, `'Reopened'`, `'Escalated'`

### 4.4 Indexes, Triggers, Storage & RPC Functions
- **Indexes**:
  - `idx_wards_boundary` (GiST on `wards.boundary`)
  - `idx_complaints_user`, `idx_complaints_status`, `idx_complaints_ward`, `idx_complaints_assigned`
  - `idx_complaints_sla` (partial index on `sla_deadline WHERE status IN ('Assigned', 'In Progress')`)
  - `idx_complaints_phash` (partial index WHERE `perceptual_hash IS NOT NULL`)
  - `idx_complaints_location` (GiST on `ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)`)
  - `idx_audit_logs_complaint` on `(complaint_id, id)`
  - `idx_upvotes_complaint`, `idx_upvotes_user`
- **Triggers**:
  - `trg_complaints_updated_at`: `BEFORE UPDATE` on `complaints` -> calls `set_updated_at()`.
  - `trg_upvote_count` (Migration 003): `AFTER INSERT OR DELETE` on `complaint_upvotes` -> calls `update_upvote_count()` (`SECURITY DEFINER`) updating `complaints.upvote_count`.
- **Storage Bucket**:
  - `complaint-photos` (`public = true`), RLS allows `anon` and `authenticated` `INSERT` and `SELECT`.
- **SQL Helper Functions**:
  - `is_admin(user_id uuid default auth.uid()) -> boolean` (`SECURITY DEFINER`, avoids recursive RLS on `officials`)
  - `find_ward_for_point(lat, lng, fallback_distance_meters default 500.0) -> uuid`
  - `find_official_for_complaint(p_ward_id, p_department_id) -> uuid` (picks active `role='official'` with fewest `Assigned`/`In Progress` tickets)
  - `compute_sla_deadline(p_category, p_severity) -> timestamptz` (falls back to `72 hours` if rule missing)

### 4.5 RLS Policies Summary
- `complaints`: `SELECT` open to `anon, authenticated` (`using (true)`); `INSERT` allows `auth.uid() IS NULL OR auth.uid() = user_id`; `UPDATE` restricted to matching ward+dept official or admin.
- `audit_logs`: `SELECT` for authenticated owner or any official; **no client INSERT/UPDATE/DELETE policy** (writes go through `supabase_admin` service role key).
- `users`: `SELECT` and `UPDATE` only where `auth.uid() = id`. *(Note: `SignupScreen.js` runs `.from('users').upsert(...)` while signed in; insert/upsert works only if an insert policy was added in dashboard or update path hits — verify RLS in live Supabase if new signups hit insert errors!)*
- `complaint_upvotes`: `authenticated` can `SELECT` all, `INSERT`/`DELETE` own (`auth.uid() = user_id`).
- Reference tables (`wards`, `departments`, `sla_rules`, `category_routing`): `SELECT` open to all, write/manage restricted to `is_admin()`.

### 4.6 Seeded Data (`seed.sql` + `schema.sql`)
- **Departments**:
  - `00000000-0000-0000-0000-000000000001`: `Roads & Infrastructure`
  - `00000000-0000-0000-0000-000000000002`: `Sanitation & Waste`
  - `00000000-0000-0000-0000-000000000003`: `Electrical & Streetlights`
  - `00000000-0000-0000-0000-000000000004`: `Water Supply & Drainage`
  - `00000000-0000-0000-0000-000000000005`: `General Maintenance`
- **Wards (Patiala)**:
  - `10000000-0000-0000-0000-000000000001`: `Thapar / Bhadson Road` (`W-01`)
  - `10000000-0000-0000-0000-000000000002`: `Urban Estate / Sector 7` (`W-02`)
  - `10000000-0000-0000-0000-000000000003`: `Old City / Purani Mandi` (`W-03`)
  - `10000000-0000-0000-0000-000000000004`: `Model Town / Lajpat Nagar` (`W-04`)
  - `10000000-0000-0000-0000-000000000005`: `Rajpura Road / Bahadurgarh` (`W-05`)
- **SLA Rules (`resolution_hours`)**:
  - `pothole`: low 168h, medium 72h, high 24h
  - `garbage`: low 120h, medium 48h, high 24h
  - `streetlight`: low 168h, medium 72h, high 24h
  - `water_leak`: low 72h, medium 24h, high 12h
  - `other`: low 168h, medium 72h, high 48h
- **Note**: `officials` and `official_wards` have **no seed rows** in `seed.sql` (because `officials.id` references `auth.users(id)`).

---

## 5. FastAPI Backend Specification (`backend/`)

### 5.1 Configuration (`backend/config.py` & `backend/database.py`)
- Reads from `backend/.env` via `pydantic_settings.BaseSettings`:
  - `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY` (required)
  - `GEMINI_API_KEY` (default `""`)
  - `HOST` (default `"0.0.0.0"`), `PORT` (default `8000`)
  - `AI_CONFIDENCE_THRESHOLD` (default `0.6`)
- `database.py` exports `supabase_admin` (service role key, bypasses RLS) and `supabase_public` (anon key, currently unused).

### 5.2 Implemented Endpoints (`backend/main.py` — 11 Routes)
*Note: **None** of the FastAPI endpoints currently enforce JWT authentication or RBAC.*

| Method | Path | Input | Response Model / Output | Behavior |
|---|---|---|---|---|
| `GET` | `/health` | — | `HealthResponse` (`{status:"ok", version:"0.1.0", service:"civiclens-backend"}`) | Liveness probe |
| `POST` | `/api/complaints` | `multipart/form-data`: `photo` (File), `latitude` (float), `longitude` (float), `description` (str?) | `201`, `ComplaintSubmitResponse` | Uploads photo, inserts complaint (`Submitted`, `pending`), logs `complaint_submitted`, enqueues `run_complaint_pipeline` in `BackgroundTasks`. *(Does not accept/store `user_id`.)* |
| `GET` | `/api/complaints` | Query: `limit` (1..100, def 50), `offset` (>=0, def 0), `status` (str?) | `list[ComplaintListItem]` | Paginated complaints newest-first |
| `GET` | `/api/complaints/heatmap` | Query: `limit` (1..2000, def 500) | `list[HeatmapPoint]` (`lat, lng, category, severity, status`) | Public DPDP-compliant coordinates only (no PII). Declared *before* `/{complaint_id}` route. |
| `GET` | `/api/complaints/{complaint_id}` | Path: `complaint_id` | `ComplaintDetailWithAudit` | Joins ward name, department name, official name, and chronological `audit_trail[]`. *(Bug if `assigned_to` set: see §9.3.)* |
| `POST` | `/api/complaints/{complaint_id}/classify` | Path: `complaint_id` | Routing summary `dict` | Synchronously awaits `run_complaint_pipeline()` on existing complaint's `photo_url`. |
| `POST` | `/api/sla/check` | — | `{escalated_count, message}` | Manually triggers `check_and_escalate_sla_breaches()` |
| `POST` | `/api/complaints/{complaint_id}/confirm` | Path + optional JSON `ConfirmResolutionRequest` (`{notes?}`) | `ResolutionActionResponse` | Requires `status == 'Resolved'`; sets `Closed`, `closed_at`, logs `citizen_confirmed`. |
| `POST` | `/api/complaints/{complaint_id}/dispute` | Path + `multipart/form-data`: `reason` (Form, required), `photo` (File, optional) | `ResolutionActionResponse` | Requires `status == 'Resolved'`; uploads optional photo, sets `Reopened`, logs `citizen_disputed`. |
| `POST` | `/api/complaints/{complaint_id}/resolve` | Path + `multipart/form-data`: `resolution_notes` (Form, required), `resolution_photo` (File, optional) | `ResolutionActionResponse` | Allows resolving from any current status; uploads optional proof photo, sets `Resolved` + `resolved_at` + `resolution_notes` + `resolution_photo_url`, logs `official_resolved`. |
| `POST` | `/api/sla/auto-close` | Query: `days` (1..30, def 7) | `{closed_count, message}` | Manually triggers `check_and_autoclose_resolved_complaints(days)` |

*(Note: `schemas.py` defines `DisputeResolutionRequest` and `OfficialResolveRequest`, which are imported in `main.py` but unused because those endpoints accept `Form(...)` + `File(...)` directly.)*

### 5.3 Tests & Utility Scripts (`backend/`)
- `backend/tests/test_api_endpoints.py`: `pytest` + FastAPI `TestClient` suite covering 4 cases (`test_health_probe`, `test_list_complaints_endpoint`, `test_public_heatmap_endpoint`, `test_get_nonexistent_complaint`). Hits live Supabase configured in `.env`.
- `backend/test_api.py`: Standalone `httpx` smoke script hitting a running server at `localhost:8000` (submits a minimal fake JPEG header).
- `backend/test_ai_pipeline.py`: Standalone `httpx` script triggering `POST /api/complaints/{id}/classify` on hardcoded UUID `bffb95a9-64c8-4e35-962b-4a177d0d3d3e`.
- `backend/create_user.py`: Dev helper creating `aadish241@gmail.com`, upserting profile in `users`, and assigning all existing complaints' `user_id` to that user.

---

## 6. Mobile App Architecture & Screens (`civiclens-app/`)

### 6.1 Navigation & Auth Gating (`civiclens-app/App.js`)
```text
AuthContext.Provider ({ signOut, completeAuth, setSuppressAutoNav, isAuthenticated })
 └─ NavigationContainer
     └─ Stack.Navigator
         ├── [isAuthenticated === true]
         │   ├── MainTabs (BottomTabNavigator — emoji icons, SafeAreaInsets height)
         │   │   ├── HomeTab          -> HomeScreen (🏠 Home)
         │   │   ├── MyComplaintsTab  -> MyComplaintsScreen (📋 My Reports)
         │   │   ├── SubmitTab        -> SubmitComplaintScreen (📸 Report)
         │   │   ├── NeighbourhoodTab -> NeighbourhoodScreen (🏘️ Nearby)
         │   │   └── ProfileTab       -> ProfileScreen (👤 Profile)
         │   ├── ComplaintDetail      -> ComplaintDetailScreen ("Complaint Status")
         │   └── Status               -> StatusScreen ("Status" — legacy fallback screen)
         └── [isAuthenticated === false]
             ├── Login                -> LoginScreen
             ├── Signup               -> SignupScreen
             └── ForgotPassword       -> ForgotPasswordScreen
```
- **Auth Race Guard (`suppressAutoNav`)**: Because `supabase.auth.verifyOtp` creates a live session on Step 2 (before the user sets their chosen password and saves their `display_name` in Step 3), `SignupScreen` and `ForgotPasswordScreen` set `suppressAutoNav(true)` on mount so `onAuthStateChange` ignores `SIGNED_IN` until Step 3 explicitly calls `completeAuth()`.

### 6.2 API Client (`civiclens-app/src/lib/api.js`)
- **`getApiBaseUrl()` resolution priority**:
  1. Expo Metro host (`Constants.expoConfig?.hostUri?.split(':')[0]`) -> `http://<metroHost>:8000`
  2. `process.env.EXPO_PUBLIC_API_URL`
  3. Android emulator loopback `http://10.0.2.2:8000`
  4. Web `http://localhost:8000`
  5. Hardcoded fallback `http://172.16.212.212:8000`
- **`fetchWithTimeout()`**: Wraps `fetch()` with an **8000ms `AbortController` timeout** on all backend calls (`submitComplaintToBackend` on web, `fetchComplaintDetail`, `triggerAiClassification`, `confirmComplaintResolution`, `disputeComplaintResolution`, `resolveComplaintByOfficial`). Native multipart uploads use `expo-file-system/legacy`'s `FileSystem.uploadAsync()`.

### 6.3 Screen Summary
- **`HomeScreen.js`**: Refreshes on `focus`; displays citizen's `display_name` (`users` table), most recent complaint card filtered by `user_id`, and "Report New Issue" CTA navigating to `SubmitTab`. *(Note: does NOT currently render the 3-status metrics counter bar mentioned in `user-manual.md`.)*
- **`SubmitComplaintScreen.js`**: 3-step form: (1) Live camera only via `ImagePicker.launchCameraAsync({ quality: 0.6 })`, (2) GPS via `Location.getCurrentPositionAsync` with a manual toggle for `THAPAR_COORDS` (`30.3560, 76.3570`), (3) Optional text note. Submits directly to Supabase Storage + `complaints` table.
- **`ComplaintDetailScreen.js`** (1,502 lines): Full ticket view — status banner, Official Resolution Report card (photo, notes, timestamp), **Citizen Verification card** (`Confirm Resolution ✅` & `Dispute Work ❌` modal with text + optional camera proof photo) visible only when `status === 'Resolved'`, Closed/Reopened banners, original photo, meta grid (ID, category, severity, confidence), Municipal Routing card (ward, dept, SLA window), Gemini AI Assessment card, 5-step Lifecycle Stepper, Immutable Audit Trail ledger, purple `[Test Step 2] Simulate Official Marking as Resolved` dev helper button (visible when `Assigned | In Progress | Escalated`), and `Re-run AI Classification & Routing` button.
- **`MyComplaintsScreen.js`**: `FlatList` of complaints where `user_id = session.user.id`, refreshes on `focus` + pull-to-refresh, navigates to `ComplaintDetail`.
- **`NeighbourhoodScreen.js`**: Fetches up to 200 complaints in `['Assigned', 'In Progress', 'Escalated']`, filters within `RADIUS_KM = 5` using client-side `haversineKm()` sorted nearest-first, strips all reporter PII, and lets authenticated users toggle upvotes on `complaint_upvotes` with optimistic UI updates + double-tap lock (`upvotingId`).
- **`ProfileScreen.js`**: Shows initials avatar, `display_name`, email, join date, complaint counts (`total`, `resolved`, `pending`), truncated user ID, and Sign Out button. *(Does not currently display `users.trust_score`.)*
- **`LoginScreen.js`**: Email regex validation, Supabase password login, 5 failed attempts -> 60s lockout.
- **`SignupScreen.js`**: Step 1 (Name + Email -> `signUp` with random temp password; checks `user.identities.length === 0` for duplicate accounts) -> Step 2 (8-digit `verifyOtp({ type: 'signup' })`) -> Step 3 (`updateUser({ password })` + `users` upsert -> `completeAuth()`). Intercepts Android hardware back button.
- **`ForgotPasswordScreen.js`**: Step 1 (`resetPasswordForEmail`) -> Step 2 (8-digit `verifyOtp({ type: 'recovery' })`) -> Step 3 (`updateUser({ password })` -> `completeAuth()`). Intercepts hardware back button.

---

## 7. What Is Completed vs. Pending

### 7.1 Completed & Working in Code
- [x] **Database Schema & Migrations**: Core PostGIS schema (`supabase/schema.sql`), Patiala seed (`supabase/seed.sql`), `003_complaint_upvotes.sql`, `004_admin_review.sql` (admin cluster moderation + user profile RLS/suspension guards), `005_ward_workflow_screening.sql` (ward area officer ownership, `officer_ticket_action`, `screen_civic_report`, mobile intake guard + trigger). *Note: Run `004` then `005` in Supabase SQL Editor if not yet applied to live Supabase.*
- [x] **FastAPI Core & Async AI Pipeline**: REST endpoints, 3s autonomous AI poller, Gemini multimodal classification + spam filtering + 3-model fallback chain, PostGIS ward containment + 500m buffer + routing + SLA computation.
- [x] **Step 1 — SLA Escalation Scheduler (`sla_scheduler.py`)**: 60s `asyncio` daemon escalating breached `Assigned`/`In Progress` tickets to `Escalated` with `escalated_at` & audit logs.
- [x] **Step 2 — Citizen Confirmation & Dispute Loop (`FR-C7`)**: Citizen-owned `/confirm` & `/dispute` endpoints, 7-day auto-close daemon, verification/dispute UI in `ComplaintDetailScreen.js`.
- [x] **Step 3 — City Admin & Ward Officer Dashboard (`admin-dashboard/`, `backend/admin_dashboard.py`, `backend/officer_workflow.py`)**: Served at `/admin/`. Admin analytics overview, Wards/Departments/Routing/SLA config, Area Officer assignment to wards, Ward Officer queue (`Low-Confidence` review/dismiss, `Assigned`/`Reopened` start with field worker, mandatory photo+notes `resolve`), and Flagged Clusters review queue.
- [x] **Step 6 (Core) — Duplicate & Burst Screening (`backend/report_screening.py`)**: 8s background poller computing 64-bit Pillow dHash fingerprints (`photo_fingerprint`) + SSRF-safe storage fetch (`storage_fingerprint`) + DB matching (`screen_civic_report` 50m/30d Hamming `<= 5` duplicate detection & 10-min/100m burst detection across $\ge 3$ accounts) -> `abuse_clusters` admin inspect/merge/suspend/dismiss workflow.
- [x] **Neighbourhood 5km Feed & Mobile App (Expo SDK 58)**: Email + 8-digit OTP auth, live-camera submission with `user_id` check, Haversine 5km nearby feed + atomic upvotes, and 23 passing pytest cases across `backend/tests/`.

### 7.2 Remaining Proposal & Production Items
- **Apply `004_admin_review.sql` & `005_ward_workflow_screening.sql` in Supabase SQL Editor** (if not yet applied on live DB) and verify phone <-> FastAPI LAN/tunnel connectivity (`civiclens-app/.env`).
- **Remaining Proposal v1 Gaps**:
  - `FR-C4`: Immediate provisional estimated SLA deadline returned at submission (before AI completes).
  - `FR-T1`: Verification gating before starting the official SLA clock (`is_verified` currently unused).
  - `FR-S2`: Supervisor assignment/queue for escalated tickets (`role='supervisor'`).
  - `FR-T2`, `FR-T3`, `FR-T6`, `NFR-7`: Dynamic `trust_score` updates, submission rate limiting, EXIF timestamp/GPS cross-checks.
  - `FR-AI4`, `NFR-3`, `NFR-10`: Explicit in-photo prompt-injection guardrail text + durable retry queue with exponential backoff.
  - `FR-C8`, `FR-C1`, `FR-C6`: No-login public heatmap/accountability page, Phone + OTP auth, Push/SMS/Email notifications.
  - `NFR-4`, `NFR-6`, `NFR-8`, `NFR-5`: Signed time-limited photo URLs, `audit_logs` SHA-256 hash-chaining, auth on read endpoints, CI/CD & staging deployment.

---

## 8. Git History & Uncommitted Local State

- **Remote**: `origin` -> `https://github.com/aadish241/civiclens.git`, branch `main`.
- **Recent Commits**:
  - `2eaa80e` (Oct 22, 2026): `feat: implement SLA escalation scheduler, citizen verification loop, 5km neighbourhood feed with upvotes, and evaluation docs`
  - `e34c2fe`: `Added ER diagram`
  - `07c377e`: `updated documentation`
  - `e23ad9b`: `docs: move documentation into Documentation folder`
  - `b8ecb1e`: `docs: add design specification, API reference, user manual, test plan, and test suite`
  - `484aa70`: `Initial commit`
- **Current Uncommitted Local Changes** (from debugging ticket loading hang right before this doc):
  1. `civiclens-app/src/screens/ComplaintDetailScreen.js` (tracked, modified): Added `error` state, clears error on fetch, and renders an `Unable to load ticket` screen with `Retry` button if loading fails.
  2. `civiclens-app/src/lib/api.js` (**untracked/gitignored!**, modified locally): Added `API_TIMEOUT_MS = 8000` + `fetchWithTimeout()` wrapper with `AbortController` across all API `fetch` calls, plus `console.log('[CivicLens API] ...')` debug logs in `getApiBaseUrl()`.
- **Local Networking Note (Windows)**: On the owner's Windows machine, FastAPI binds to `0.0.0.0:8000`, which works on `localhost` and LAN IP locally, but physical phones running Expo Go were blocked from reaching port `8000` by **Windows Firewall** (causing `fetchComplaintDetail` to time out and fall back to Supabase). Allowing TCP port `8000` inbound requires an elevated PowerShell rule:
  `netsh advfirewall firewall add rule name="CivicLens FastAPI" dir=in action=allow protocol=TCP localport=8000`

---

## 9. Critical Bugs, Quirks & Gotchas Verified in Code

Fix or account for these **verified issues** immediately when resuming work:

1. **CRITICAL — Root `.gitignore` Ignores `civiclens-app/src/lib/` (`api.js` and `supabase.js` are NOT on GitHub!)**
   - Root `.gitignore` line 76 has `lib/` (intended for Python virtualenvs). Because there is no leading slash, Git ignores **all** `lib/` folders anywhere, including `civiclens-app/src/lib/api.js`, `civiclens-app/src/lib/supabase.js`, and `app/src/lib/supabase.js`.
   - `git ls-files civiclens-app/src/lib/api.js` returns empty! Fix `.gitignore` (`lib/` -> `/lib/` or `backend/lib/`) and stage/commit `civiclens-app/src/lib/` immediately so the repo works on clean clones.

2. **`SubmitComplaintScreen.js` Does Not Save `user_id` & Calls Nonexistent `supabase.table()`**
   - `civiclens-app/src/screens/SubmitComplaintScreen.js` (lines 134–145) inserts into `complaints` **without `user_id`**, while `HomeScreen.js`, `MyComplaintsScreen.js`, and `ProfileScreen.js` all query `.eq('user_id', userId)`. New mobile submissions therefore **do not appear** in the user's Home / My Reports / Profile stats until `user_id` is included in the insert payload (and/or in `POST /api/complaints`).
   - Line 152 calls `supabase.table('audit_logs').insert(...)` — Supabase JS uses `.from(...)`, not `.table(...)` (silently swallowed by `try/catch`; and `audit_logs` has no client INSERT RLS policy anyway).

3. **`backend/main.py` Queries Nonexistent Column `officials.name`**
   - Line 458 in `GET /api/complaints/{complaint_id}` runs `supabase_admin.table("officials").select("name").eq(...)`.
   - `supabase/schema.sql` line 74 defines the column as **`display_name`**, not `name`. This will throw a PostgREST column error as soon as any complaint has a non-null `assigned_to`.

4. **Navigation Route Typo in `MyComplaintsScreen.js`**
   - Line 183 (empty-state "Report an Issue" button) calls `navigation.navigate('Submit')`, whereas `App.js` defines the tab route as **`'SubmitTab'`**.

5. **Undefined Design Tokens (`Colors.cardBg` & `Colors.error`)**
   - `ComplaintDetailScreen.js` and `SubmitComplaintScreen.js` use `Colors.cardBg`, while `SignupScreen.js` and `ForgotPasswordScreen.js` use `Colors.error`. Neither key exists in `civiclens-app/src/constants/design.js` (which defines `Colors.card` and `Colors.danger`), causing transparent backgrounds / missing error colors.

6. **Outdated Hardcoded Fallback Maps in `ComplaintDetailScreen.js`**
   - Lines 50–64 (`KNOWN_WARDS`, `KNOWN_DEPARTMENTS`) do not match `supabase/seed.sql` (e.g., `...0002` is `'Model Town'` in JS vs `'Urban Estate / Sector 7'` in SQL; `...0003` is `'Lehal Colony'` vs `'Old City / Purani Mandi'`; dept names also differ slightly). Line 104 also defaults unknown ward UUIDs to `'W-01 — Thapar / Bhadson Road'`.

7. **Minor Incomplete Wiring & Schema/Doc Drifts**
   - `sla_scheduler.py` (line 63) sets `status = 'Escalated'` on SLA breach, but does **not** set `escalated_at` (column exists in `schema.sql`).
   - `backend/ai_service.py` checks `candidate_models = ["gemini-3.1-flash-lite", "gemini-3.6-flash", "gemini-3.5-flash"]` (note: line 17 `GEMINI_API_URL` is unused; verify valid active Gemini model IDs when testing live AI calls).
   - `backend/schemas.py` defines `Severity.critical`, `DisputeResolutionRequest`, and `OfficialResolveRequest`, none of which are currently used in `ai_service.py` or `main.py` endpoints.
   - `Documentation/evaluation-defense-guide.md` and `Documentation/api.md` contain minor drifts from code (e.g., mentioning Google GenAI SDK instead of `httpx` REST, `0.70` confidence threshold instead of `config.py`'s `0.6`, trigger `sync_complaint_upvote_count` instead of `trg_upvote_count`/`update_upvote_count()`). `Documentation/user-manual.md` describes a 3-counter metrics bar on `HomeScreen` that was replaced by the Latest Report card in commit `2eaa80e`. `Documentation/test-plan.md` still marks `FR-C7` and `FR-S2` as "Not yet run".

---

## 10. Quick-Start Developer Commands

### Backend (FastAPI + Background Workers)
```powershell
cd c:\Users\aadis\Desktop\CivicLens\civiclens\backend
# Ensure .env exists (copied from .env.example with Supabase + Gemini keys)
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py                  # Starts Uvicorn on 0.0.0.0:8000 (reload=True)
```

### Run Backend Tests
```powershell
cd c:\Users\aadis\Desktop\CivicLens\civiclens\backend
pytest                          # Runs tests/test_api_endpoints.py (requires valid .env)
python test_api.py              # Smoke test against running http://localhost:8000
python test_ai_pipeline.py      # Phase 3 test against hardcoded complaint UUID
```

### Mobile App (React Native / Expo)
```powershell
cd c:\Users\aadis\Desktop\CivicLens\civiclens\civiclens-app
# Ensure .env exists (EXPO_PUBLIC_SUPABASE_URL, EXPO_PUBLIC_SUPABASE_ANON_KEY, optional EXPO_PUBLIC_API_URL)
npm install
npx expo start -c               # Scan QR with Expo Go (ensure TCP 8000 open in Windows Firewall for API calls)
```

### Database Setup Order (Supabase SQL Editor)
1. Enable `postgis` and `uuid-ossp` extensions.
2. Run [`supabase/schema.sql`](supabase/schema.sql).
3. Run [`supabase/seed.sql`](supabase/seed.sql).
4. Run [`backend/migrations/003_complaint_upvotes.sql`](backend/migrations/003_complaint_upvotes.sql).
