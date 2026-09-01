# Thesis Structure Mapping — UniLabs

This document maps the concrete codebase (files, database models, API routes) of the UniLabs system to the standard academic chapter structure of the thesis. It is meant to serve as strict structural context when drafting the thesis chapters — every claim below is grounded in an actual file/route/model in `unilabs/`.

---

## Chapter 2 — Theoretical Background

Technologies used in the project and the rationale for choosing each one:

| Technology | Role in the Project | Why it was chosen |
|---|---|---|
| **Flask** (Python 3.11+) | Web application framework (`app/app.py` application factory, `app/routes/*.py` blueprints) | Lightweight, unopinionated micro-framework that allows explicit control over routing, RBAC decorators, and request lifecycle — well suited for a thesis-scale academic system without the overhead of a full-stack framework. |
| **SQLite** | Relational database engine (`app/data/labregister.sqlite`) | Zero-configuration, file-based database, ideal for an academic/single-department deployment scale with no need for a dedicated DB server; keeps installation trivial for evaluation/demo purposes. |
| **SQLAlchemy** (Flask-SQLAlchemy) | ORM layer (`app/models.py`) | Provides a declarative, Pythonic mapping of relational entities (`Student`, `Professor`, `CourseLab`, etc.) to database tables, and abstracts raw SQL while still allowing transactional control needed for safe concurrent enrollment. |
| **Bootstrap 5.3** | Frontend UI framework (`app/templates/*.html`, `app/static/`) | Enables a responsive, mobile-first, accessible UI (collapsible sidebar, cascading dropdowns, modals) without hand-rolling CSS/JS components, accelerating delivery of a professional-looking interface. |
| **CAS SSO** (Central Authentication Service) | Institutional single sign-on (`app/routes/auth_routes.py`, `/cas_callback`) | The University of Ioannina already operates a CAS identity provider; integrating with it avoids duplicating credential storage/management and gives students/staff a familiar, unified login experience. |
| **RBAC (Role-Based Access Control)** | Authorization model (`app/auth.py`, `app/templates/permission_matrix.json`) | Chosen over ad-hoc permission checks so that access rules (guest/student/professor/admin) are centralized, declarative, and auditable — critical for a system that exposes grades, absences and personal data. |

---

## Chapter 3 — System Analysis & Design

### 3.1 RBAC Matrix

The authorization model defines four roles — `guest`, `student`, `professor`, `admin` — declared in `app/templates/permission_matrix.json` and enforced server-side by the decorators in `app/auth.py` (`require_permission`, `require_role`). Frontend hiding of buttons is UX-only; every enforcement point is server-side.

Representative capability boundaries (see `permission_matrix.json` for the full resource list — `dashboard`, `labs`, `groups`, `students_list`, `professors_list`, `registrations`, `absences`, `user_management`):

| Resource / Action | Student | Professor | Admin |
|---|---|---|---|
| View labs/groups | ✅ | ✅ | ✅ |
| Create/edit/delete labs & groups | ❌ | ✅ | ✅ |
| Join / leave a group (self) | ✅ | ❌ | ❌ |
| Manage group enrollments (any student) | ❌ | ✅ | ✅ |
| View own absences | ✅ | ❌ | ❌ |
| View / edit group absences | ❌ | ✅ | ✅ |
| View own profile only | ✅ | — | — |
| Edit own professor profile | — | ✅ | ✅ (any) |
| Full student list | ❌ | ❌ (only own groups' students) | ✅ |
| User management (create/edit roles/delete) | ❌ | ❌ | ✅ |

Additional design constraints captured in the matrix's `notes` fields and implemented in `auth.py`:
- Students may only join a group if enrolled in the related course **and** the group has capacity (`transactional_enrollment` in `auth.py`, guarding against race conditions with a DB transaction).
- Absence edits must always be audit-logged (who, old value, new value, timestamp, reason) via `audit_log()`.
- Personal data (email, A.M., phone) is masked in public-facing views via `mask_pii()`.

### 3.2 Database Schema

Entities defined in `app/models.py` (SQLAlchemy models) and their relationships:

- **`Student`** (`am` PK) — a registered student; `am` is the Greek "Αριθμός Μητρώου" (Student ID), sourced from the CAS-provided `schGrAcPersonID` (last 5 characters).
- **`Professor`** (`prof_id` PK) — a registered professor/tutor; `status` holds the academic title (e.g. `Καθηγητής`, `Εργαστηριακός Συνεργάτης`).
- **`Coursename`** (`course_id` PK) — a university course (name, description, semester).
- **`CourseLab`** (`lab_id` PK) — a laboratory offering tied to a course, with `maxusers`, `reg_limit` (registration window), `max_misses`.
- **`LabGroup`** (`group_id` PK) — a scheduled lab session/group (day/time, academic year, finalization flag).
- **`RelCourseLab`** — many-to-many link between `Coursename` and `CourseLab`.
- **`RelLabGroup`** — many-to-many link between `CourseLab` and `LabGroup`.
- **`RelGroupStudent`** (`am`, `group_id` composite PK) — a student's enrollment in a specific lab group, with registration date metadata.
- **`RelLabStudent`** — per-lab record of a student's `misses`, `grade`, and `status` (in-progress / failed / completed).
- **`RelGroupProf`** — many-to-many link assigning professors to lab groups (drives "my groups" visibility).
- **`Coursetoprof`** — many-to-many link between courses and professors.
- **`StudentMissesPerGroup`** — auxiliary per-group absence tally.
- **`CourseEligibility`** — optional whitelist of student `am`s eligible to register for a course (imported via CSV by admins).

Relationship summary: `Coursename` 1—N `CourseLab` (via `RelCourseLab`) 1—N `LabGroup` (via `RelLabGroup`) 1—N `Student` enrollments (via `RelGroupStudent`); `Professor` N—N `LabGroup` (via `RelGroupProf`) and N—N `Coursename` (via `Coursetoprof`).

### 3.3 User Flow Requirements

- **Login**: CAS SSO (production) or a fake-user dev login (`AUTH_MODE=dev`) — both converge to the same session shape (`schGrAcPersonID`, `role`, `name`, `email`) consumed by the RBAC layer.
- **Student flow**: Login → cascading registration (Semester → Course → Lab → Group, `registration.html` + `/api/semesters`, `/api/courses/<semester>`, `/api/labs/<course_id>`, `/api/groups/<lab_id>`) → register/change/unenroll → view own enrollments, grades, and absence notifications.
- **Professor flow**: Login → "My Groups" (`my_groups.html`, `/api/professor/my-groups`) → view roster per group → record grades/absences → export CSV.
- **Admin flow**: Login → Admin dashboard views (`/admin/courses`, labs/groups/professors CRUD) → manage eligibility lists → manage professor accounts (the only path by which a `Professor` row can be created, per the CAS security rule in Chapter 4).

---

## Chapter 4 — Implementation

Mapping of concrete features to the code components that implement them:

| Feature | Implementing File(s) |
|---|---|
| CAS SSO login / ticket validation / XML parsing | `app/routes/auth_routes.py` (`cas_callback` route) |
| A.M. extraction from CAS `schGrAcPersonID` (`[-5:]` slice) | `app/routes/auth_routes.py` (`cas_callback`) |
| Tutor → `'Εργαστηριακός Συνεργάτης'` status mapping | `app/routes/auth_routes.py` (`cas_callback`, professor/tutor branch) |
| Strict rejection of unregistered professors (403) | `app/routes/auth_routes.py` (`cas_callback`); no auto-provisioning helper exists for professors by design |
| Student auto-provisioning on first CAS login | `app/helpers.py` (`create_or_get_student`) |
| Development login (fake users, no CAS) | `app/routes/auth_routes.py` (`login`/`cas_callback` dev branch), `app/templates/dev_login.html` |
| RBAC decorators & permission matrix enforcement | `app/auth.py` (`require_permission`, `require_role`, `PermissionMatrix`), `app/templates/permission_matrix.json` |
| Audit logging of critical actions | `app/auth.py` (`audit_log`) |
| PII masking | `app/auth.py` (`mask_pii`) |
| Transactional lab-group enrollment (race-condition safe) | `app/auth.py` (`transactional_enrollment`, `register_student_to_lab`, `change_student_group`) |
| Cascading Semester → Course → Lab → Group registration UI | `app/templates/registration.html` (fetches `/api/semesters`, `/api/courses/<semester>`, `/api/labs/<course_id>`, `/api/groups/<lab_id>`) |
| Cascading data REST endpoints | `app/routes/api.py` (`get_semesters`, `get_courses_by_semester`, and related lab/group endpoints) |
| Absence management (record/remove per-student absence) | `app/routes/api.py` (`/api/professor/group/<id>/student/<am>/absence` POST/DELETE), invoking `record_absence()` in `app/auth.py` |
| Grade management | `app/routes/api.py` (`/api/professor/group/<id>/student/<am>/grade` PUT) |
| Professor group roster & management UI | `app/templates/my_groups.html` (fetches `/api/professor/my-groups`, `/api/professor/group/<id>/students`, edit/remove/add student actions) |
| CSV import (eligibility) / export (group roster) | `app/routes/api.py` (`/api/admin/course/<id>/import-eligible`, `/api/professor/group/<id>/export`) |
| Admin CRUD (labs, groups, courses, professors) | `app/routes/api.py` (`/api/admin/*` endpoints), `app/routes/views.py` (`/admin/courses` and related admin view routes) |
| Internationalization (Greek/English) | `app/translations/` (Flask-Babel `.po`/`.mo` catalogs), `compile_translations.py` |
| Application bootstrap / config / dev vs. CAS mode switch | `app/app.py` (`AUTH_MODE` config, blueprint registration) |
