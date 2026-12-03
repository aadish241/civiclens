# 🏛️ CivicLens
> **Smart Citizen Issue Reporting & Municipal Triage System**  
> AI-powered multimodal defect inspection, PostGIS geospatial ward routing, and dynamic SLA governance.

---

## 📌 Overview
CivicLens is an automated municipal complaint triage and civic governance platform. It bridges the gap between citizens reporting civic infrastructure defects (potholes, garbage overflows, non-functioning streetlights, water leaks) and municipal administration dispatch.

CivicLens assesses complaint photos and uses PostGIS to locate the responsible ward. The backend routes confident results to the municipal department and sends uncertain or unrelated photos to a ward officer for review.

---

## 🚀 Key Features

- **📸 Instant Citizen Reporting & Authentication**:
  - React Native / Expo cross-platform mobile client (iOS & Android) with Instagram-style 5-tab interface.
  - 8-digit email-based OTP passwordless authentication flow with anti-race state machine.
  - High-speed live hardware camera capture and hardware GPS coordinate extraction (gallery uploads blocked).
  - Direct-to-cloud upload to Supabase Cloud Storage (`< 1s` submission time).
  - Dynamic Home Screen with personalized greetings and live municipal status metrics.

- **Photo classification**
  - Set `GROQ_API_KEY` on the backend to enable Qwen vision on Groq. The service sends a resized photo and the citizen note. It returns a photo-specific description, potential hazard, category, severity, confidence and civic relevance in one request.
  - Before a key is configured, local CLIP categorizes images and produces a templated summary. If a configured vision provider fails, the report is saved for review and retry.
  - Citizen notes and repair evidence remain available for officer review.

- **🗺️ PostGIS Geospatial Ward Routing**:
  - Administrative boundary resolution using PostGIS polygon containment (`ST_Contains`).
  - Boundary buffer fallback (`ST_DWithin` with 500m radius) for borderline GPS points.
  - Category $\to$ Department lookup matrix with ward-specific routing overrides.

- **⏱️ Step 1: SLA Escalation Engine (Autonomous Scheduler)**:
  - Dynamic SLA deadlines computed per category and severity.
  - Background daemon scanning every 60s for expired SLAs.
  - Overdue tickets auto-escalate to `🚨 SLA Escalated`, alerting department supervisors.
  - Immutable audit trail (`audit_logs`) tracking exact overdue hours and system actions.

- **⚖️ Step 2: Citizen Confirmation & Dispute Loop (FR-C7 / FR-O4)**:
  - Official resolution proof card displaying official proof photo, remarks, and completion timestamp.
  - Citizen **Confirm Resolution ✅** action: verifies repair and transitions ticket to `Closed & Confirmed`.
  - Citizen **Dispute Work ❌** action: modal with mandatory explanation and optional camera proof photo transitions ticket back to `Reopened`.
  - **7-Day Auto-Closure Engine**: Automatically closes tickets left in `Resolved` for 7 days without citizen action.

- **📍 Hyperlocal 5km Geofenced Feed & Upvoting**:
  - Neighbourhood tab filtering tickets within 5.0 km using the Haversine formula.
  - Distance badges (`0.8 km away`) showing defect proximity.
  - Anonymous public cards (DPDP Act privacy compliant: no user names, emails, or phone numbers).
  - Atomic upvoting with database trigger synchronization preventing race conditions.

---

> 📖 **Evaluation & Viva Defense Guide**: For detailed system walkthroughs, viva questions, and architectural explanations, see [**Documentation/evaluation-defense-guide.md**](Documentation/evaluation-defense-guide.md).

---

## 🏗️ System Architecture

```
┌─────────────────────────────────┐
│       Citizen Mobile App        │
│   (React Native / Expo Client)  │
└────────────────┬────────────────┘
                 │ 1. Direct photo upload & DB record (<1s)
                 ▼
┌─────────────────────────────────┐
│     Cloud Storage & Database    │
│  (Supabase / Postgres + PostGIS)│
└────────────────┬────────────────┘
                 ▲ 2. Background polling (every 3s)
                 │ 4. Update status, dept, ward, SLA & audit logs
                 ▼
┌─────────────────────────────────┐
│    Autonomous Backend Daemon    │
│   (FastAPI / Python Asyncio)    │
│   ├── Photo assessment          │
│   └── PostGIS Spatial Routing   │
└─────────────────────────────────┘
```

---

## 💻 Tech Stack

- **Mobile Client**: React Native, Expo SDK, React Navigation, Expo-Image-Picker, Expo-Location
- **Backend API & Daemon**: Python 3.11, FastAPI, Uvicorn, Asyncio, HTTPX
- **Database & GIS**: PostgreSQL 15, PostGIS extension, Supabase Auth & Storage
- **AI & Vision**: Qwen vision on Groq, or local CLIP on installations without a Groq key
- **Security**: PostgreSQL Row-Level Security (RLS) with `SECURITY DEFINER` helper functions

---

## 📂 Project Structure

```text
civiclens/
├── civiclens-app/          # React Native / Expo Mobile Application
│   ├── src/
│   │   ├── components/     # UI components
│   │   ├── constants/      # Design tokens (Colors, Typography, Spacing)
│   │   ├── lib/            # Supabase client configuration
│   │   └── screens/        # Home, Submit, Detail, MyComplaints, Status
│   ├── App.js              # Navigation & app entry
│   └── .env.example        # Environment variable template for mobile
│
├── backend/                # FastAPI Backend & Background Poller
│   ├── main.py             # API server & autonomous complaint poller
│   ├── ai_service.py       # Photo assessment and classification
│   ├── routing_service.py  # PostGIS ward lookup & SLA calculation
│   ├── database.py         # Supabase admin client
│   ├── config.py           # Configuration & settings management
│   ├── schemas.py          # Pydantic schemas
│   ├── requirements.txt    # Python dependencies
│   └── .env.example        # Environment variable template for backend
│
├── supabase/               # Database DDL & Seed Data
│   ├── schema.sql          # Full production schema, PostGIS tables & RPCs
│   └── seed.sql            # Sample wards, departments, and routing rules
│
└── requirements.md         # Comprehensive specifications & requirements
```

---

## ⚙️ Getting Started

### 1. Database Setup (Supabase)
1. Create a project on [Supabase](https://supabase.com).
2. In your Supabase Dashboard, navigate to **Database > Extensions** and enable `postgis` and `uuid-ossp`.
3. Open the **SQL Editor** and run `supabase/schema.sql`, followed by `supabase/seed.sql`.
4. Ensure the `complaint-photos` storage bucket is created and set to public.

### 2. Backend Setup
1. Navigate to the backend directory:
   ```bash
   cd backend
   ```
2. Create and activate a virtual environment:
   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```
3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   python prepare_clip.py
   ```
4. Configure environment variables:
   ```bash
   cp .env.example .env
   ```
   Fill in your `SUPABASE_URL`, `SUPABASE_ANON_KEY`, and `SUPABASE_SERVICE_ROLE_KEY`.
5. Run the server:
   ```bash
   python main.py
   ```

### 3. Mobile App Setup
1. Navigate to the mobile app directory:
   ```bash
   cd civiclens-app
   ```
2. Install dependencies:
   ```bash
   npm install
   ```
3. Configure environment variables:
   ```bash
   cp .env.example .env
   ```
   Fill in your `EXPO_PUBLIC_SUPABASE_URL` and `EXPO_PUBLIC_SUPABASE_ANON_KEY`.
4. Start the Expo development server:
   ```bash
   npx expo start -c
   ```
5. Scan the QR code with **Expo Go** (Android / iOS).

### 4. City Admin & Ward Officer Dashboard

With FastAPI running, open [the municipal dashboard](http://localhost:8000/admin/) and sign in with a Supabase email and password. Staff accounts must have a matching row in `officials` (`role = 'admin'` or `'official'`, `is_active = true`). Area officers assigned to wards via `wards.area_officer_id` receive a ward-scoped **Ward work queue** and **Classification review** queue (`Low-Confidence`), and must upload a repair proof photo + notes before resolving tickets (`In Progress` / `Escalated` → `Resolved`).

Apply incremental migrations in the Supabase SQL Editor in order:
1. `backend/migrations/003_complaint_upvotes.sql` (upvotes + trigger sync)
2. `backend/migrations/004_admin_review.sql` (admin cluster moderation RPC, suspension guards, user profile creation policy)
3. `backend/migrations/005_ward_workflow_screening.sql` (ward area officer ownership, `officer_ticket_action` RPC, 64-bit dHash duplicate + 10-minute burst screening RPC, mobile intake protection)

The overview groups complaints by submission date in India Standard Time. SLA compliance is the percentage of resolved or closed reports with a recorded resolution time and deadline that were resolved on time. Average resolution time measures submission to recorded resolution. Configuration edits affect future routing. Duplicate & burst screening (`poll_report_screening`) scans every 8s and flags related reports into `abuse_clusters` for admin inspection, duplicate merging, or account suspension.

### 5. Free Cloud Deployment (Render Blueprint)

The repository includes [`render.yaml`](render.yaml) to deploy **both** the FastAPI APIs (`/docs`, `/api/...`) and the mounted Admin/Officer Dashboard (`/admin/`) together on Render's free web tier (backed by cloud Supabase):

1. Create a **New -> Blueprint** (or **Web Service**) on Render connected to this repository (keep **Root Directory** blank at repo root so `/admin` can mount `admin-dashboard/`).
2. Use the build and start commands in `render.yaml`. The build downloads and checksum-verifies the pinned CLIP image encoder. Services using an older build command can fetch the same file on first classification.
3. Set `SUPABASE_URL`, `SUPABASE_ANON_KEY`, and `SUPABASE_SERVICE_ROLE_KEY` in Render.
4. Point `EXPO_PUBLIC_API_URL` in `civiclens-app/.env` to your `https://<service>.onrender.com` URL so mobile clients reach the hosted backend over HTTPS.

---

## 🔒 Security & Privacy

- **Server credentials**: Keep the Supabase service role key in backend environment variables.
- **Row-Level Security (RLS)**: Enforced across PostgreSQL tables.
- **Recursion-Free Admin Checks**: Uses a `SECURITY DEFINER` function `is_admin()` to avoid RLS circular evaluation.
- **Immutable Audit Trail**: Append-only log for every state transition and system action.

---

## 🗺️ Project Development Roadmap

| Phase | Milestone / Feature | Status |
|---|---|:---:|
| **Step 1** | **SLA Escalation Engine** (Autonomous 60s Background Poller, Auto-Escalation, Audit Trail) | ✅ Completed |
| **Step 2** | **Citizen Confirmation & Dispute Loop** (FR-C7 / FR-O4, Proof Photo, 7-Day Auto-Close) | ✅ Completed |
| **Neighbourhood** | **5km Geofenced Feed & Atomic Upvotes** (Haversine Filter, Anonymous Cards, Trigger Sync) | ✅ Completed |
| **Step 3** | **City Admin & Ward Officer Web Portal** (`/admin/` Dashboard, Area Officer Assignment, Ward Queue, Triage & Proof Resolution) | ✅ Completed |
| **Step 4** | **Push Notifications** (Real-time updates on ticket assignment, escalation, and resolution) | 📋 Planned |
| **Step 5** | **Admin Analytics & Spatial Heatmaps** (Admin Metrics & Performance ✅; Public No-Login Heatmap UI 📋) | ⏳ Partial |
| **Step 6** | **Duplicate & Burst Abuse Screening** (64-bit dHash + 50m Proximity Matching, 10m Burst Detection & Admin Review Queue) | ✅ Completed |

---

## 📜 License
This project is developed for civic governance research and academic evaluation.
