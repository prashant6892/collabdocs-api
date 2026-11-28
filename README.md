# CollabDocs API

Backend for a collaborative documents platform: workspaces, collaborators with roles, versioned documents, threaded comments, tags and an audit trail. Built with Django 5.2 (LTS), Django REST Framework and PostgreSQL. It's API-only; use Postman as the client.

**Demo video:** _add your Loom / Google Drive link here_

---

## 1. Setup

**Requirements:** Python 3.11+ and PostgreSQL 14+.

```bash
git clone <your-repo-url> collabdocs
cd collabdocs

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Create the database

```bash
psql -U postgres
```
```sql
CREATE USER collab WITH PASSWORD 'choose-a-password';
CREATE DATABASE collabdocs OWNER collab;
\q
```

### Configure environment variables

```bash
cp .env.example .env
```

Edit `.env` and set `DJANGO_SECRET_KEY` and the `DB_*` values. Credentials are read only from `.env`, never from code, and `.env` is git-ignored.

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | Django secret key (required) |
| `DJANGO_DEBUG` | `True` for local development |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hosts |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | PostgreSQL connection |
| `ALLOW_SIMULATED_FAILURES` | Enables `?simulate_failure=true` for the rollback demo (defaults to `DJANGO_DEBUG`) |

## 2. Apply migrations

```bash
python manage.py migrate
```

All migrations are committed and apply cleanly to an empty database. Optional admin user: `python manage.py createsuperuser`.

## 3. Run the server

```bash
python manage.py runserver
```

The API lives at `http://127.0.0.1:8000/api/`. Every request prints a line in the terminal from the custom middleware:

```
[API] POST /api/documents/ -> 201 (18.42 ms)
[API] GET /api/workspaces/3f1c.../stats/ -> 200 (7.10 ms)
```

## 4. Postman

1. Import `CollabDocs.postman_collection.json` from the repo root.
2. Start the server, then run the folders top to bottom (or click **Run collection**).

The collection signs up three fresh users on each run (`alice_<n>`, `bob_<n>`, `carol_<n>`) and stores the generated IDs in collection variables. It uses Basic Auth, set once at the collection level (alice by default). Requests made as bob or carol override it.

- `01`–`17` are the 17 required endpoints.
- `[setup]` requests create data, `[demo]` requests show rollbacks, `[error]` requests show 400/403/404/409 handling, and `[extra]` requests cover additional routes.
- Run `06 Workspace stats` again after the Documents and Comments folders to see populated numbers.

---

## 5. Data model (8 models, UUID primary keys)

| Model | Key fields | Notes |
|---|---|---|
| `User` (accounts) | username, email (unique), bio | Custom `AbstractUser` so the PK can be a UUID |
| `Workspace` | name, description, owner → User, `is_active` (default `True`) | Delete is a soft delete (`is_active=False`) |
| `WorkspaceMember` | workspace, user, `role` (TextChoices: admin / editor / viewer) | `UniqueConstraint(workspace, user)` named `unique_workspace_member` |
| `Document` | workspace, title, content, `status` (TextChoices: draft / published / archived), created_by, last_edited_by | |
| `DocumentVersion` | document, version_number, title/content/status snapshot, edited_by | `version_number = document.versions.count() + 1`; unique per document |
| `Comment` | document, author, body, `parent → self` (`SET_NULL`, `related_name="replies"`) | No parent means a top-level comment |
| `Tag` | name (unique), `documents = ManyToManyField(Document, related_name="tags")` | |
| `AuditLog` | actor, action (TextChoices), model_name, object_id, workspace, changes (JSON), timestamp | |

### Roles

| Action | viewer | editor | admin |
|---|:-:|:-:|:-:|
| Read workspace, documents, comments | ✓ | ✓ | ✓ |
| Comment / reply | ✓ | ✓ | ✓ |
| Create / edit documents, tag them | | ✓ | ✓ |
| Edit workspace, add members, delete documents | | | ✓ |

---

## 6. Endpoints

All endpoints except registration need Basic Auth. Lists are paginated (`?page=`, 20 per page).

| # | Method | Path | Notes |
|---|---|---|---|
| **Users** ||||
| 1 | POST | `/api/users/` | Register. Validates unique email, username format, password strength and password match |
| 2 | GET | `/api/users/` | `?search=` (Q, icontains) `?joined_after=` (gte) `?joined_before=` (lte); annotated `workspace_count` |
| **Workspaces** ||||
| 3 | POST | `/api/workspaces/` | Atomic: workspace + owner as admin member + audit log |
| 4 | GET | `/api/workspaces/` | `?search=` `?is_active=` `?created_after=` `?created_before=`; annotated `member_count`, `document_count` |
| 5 | POST | `/api/workspaces/{id}/members/` | Admin only. Body: one of `user_id`/`username`/`email`, plus `role`. 404 unknown user, **409 duplicate** |
| 6 | GET | `/api/workspaces/{id}/stats/` | `aggregate()` + `annotate()` with `Count` |
| **Documents** ||||
| 7 | POST | `/api/documents/` | Atomic: document + version 1 + audit log (signal); optional `tag_names` |
| 8 | GET | `/api/documents/` | `?search=` (title **OR** content, Q) `?mine=true` (Q) `?status=draft,published` (in) `?tag=` `?workspace=` `?author=` `?created_after=` `?created_before=` `?updated_after=` `?min_comments=` `?ordering=` |
| 9 | GET | `/api/documents/{id}/` | |
| 10 | PUT/PATCH | `/api/documents/{id}/` | Atomic: row lock + save + new version + audit log (signal) |
| 11 | GET | `/api/documents/{id}/versions/` | `@action`; `?from_version=` (gte) `?to_version=` (lte) |
| **Comments** ||||
| 12 | POST | `/api/comments/` | Body: `document`, `body`, optional `parent` |
| 13 | GET | `/api/comments/` | `?document=` `?author=` `?top_level=true` `?threaded=true` `?search=` `?created_after=` `?created_before=` |
| **Tags** ||||
| 14 | GET | `/api/tags/` | Annotated `document_count`; `?search=` `?names=a,b` (in) `?min_documents=` (gte) |
| 15 | POST | `/api/documents/{id}/tags/` | `@action`; `{"tags": [...], "mode": "add" \| "replace" \| "remove"}` (GET lists them) |
| **Audit logs** ||||
| 16 | GET | `/api/audit-logs/` | `?action=created,updated` (in) `?model_name=` `?object_id=` `?workspace=` `?actor=` `?since=` (gte) `?until=` (lte) |
| 17 | GET | `/api/audit-logs/summary/` | `@action`; totals and counts by action, model and actor |

`ModelViewSet` also provides the usual detail, update and delete routes, for example `GET /api/workspaces/{id}/`, `GET /api/workspaces/{id}/members/`, `DELETE /api/documents/{id}/` and `PUT /api/comments/{id}/`.

### Error format

Every error has the same shape:

```json
{ "error": "'bob' is already a member of this workspace.", "status_code": 409 }
{ "error": "Validation failed.", "status_code": 400, "details": { "title": ["Title must be at least 3 characters long."] } }
```

| Code | When |
|---|---|
| 400 | Validation failures, malformed UUIDs or numbers in query params, updates with no changes |
| 401 | Missing or invalid credentials |
| 403 | Your role is too low, or you are not a member |
| 404 | Object not found, including an unknown user when adding a member (`DoesNotExist`) |
| 409 | Duplicate workspace member (`IntegrityError`), or deleting a tag that is still in use |
| 500 | Only from the deliberate `?simulate_failure=true` demo; the response includes `"rolled_back": true` |

---

## 7. Where each requirement lives

| Requirement | Location |
|---|---|
| Request-logging middleware | `core/middleware.py`, registered first in `MIDDLEWARE` |
| `post_save` signal → AuditLog | `documents/signals.py`, connected in `DocumentsConfig.ready()` (`documents/apps.py`) |
| Workspace + member in one `transaction.atomic()` | `workspaces/views.py` → `WorkspaceViewSet.create` |
| Document save + version in one `transaction.atomic()` | `documents/services.py` |
| `IntegrityError` → 409, `DoesNotExist` → 404 | `WorkspaceViewSet.members`, plus `core/exceptions.py` as a global fallback |
| Custom validation (4 serializers) | `UserRegisterSerializer`, `WorkspaceSerializer`, `DocumentSerializer`, `CommentSerializer` (and the tag serializers) |
| `SerializerMethodField` | `WorkspaceSerializer.my_role`, `DocumentSerializer.tags`, `CommentSerializer.replies` / `reply_count`, `AuditLogSerializer.description` |
| `select_related` / `prefetch_related` | Every viewset `get_queryset` |
| Q objects (OR) | Document list `search` and `mine`, user search, audit-log visibility |
| `Count` with `aggregate` / `annotate` | Users, workspaces list, workspace stats, documents, tags, audit summary |
| `values_list` for IDs only | `core/permissions.py` → `member_workspace_ids`, `get_role`; document tag names |

### A note on `_state.adding` in the signal

Django sets `instance._state.adding = False` before it sends `post_save`, so reading it inside a `post_save` receiver always looks like an update. The project therefore records `_state.adding` in a `pre_save` receiver, while it is still accurate, and reads that value in `post_save`. See the docstring in `documents/signals.py`.

### Why the AuditLog row is inside the same transaction

Signals run synchronously in the same thread and on the same database connection. The `post_save` receiver therefore executes inside the view's `transaction.atomic()` block. If anything later in that block raises, the document, its version and the audit row are all rolled back together.

---

## 8. Demo script (5–10 minutes)

1. **Middleware:** keep the `runserver` terminal visible and point out the `[API]` lines after each request.
2. **Atomic rollback:**
   - Run `Workspaces → [demo] Create workspace with simulated failure` (500, `rolled_back: true`), then `[demo] Confirm rolled-back workspace does not exist` (count 0).
   - Run `Documents → [demo] Update with simulated failure`, then `11 Document version history`. There are still 2 versions and the content is unchanged.
3. **Aggregation:** run `06 Workspace stats` and `17 Audit log summary`.
4. **Signal writes AuditLog:** run `10 Update document`, then `16 List audit logs`. A new `updated` entry appears with the changed fields.
5. **Errors:** show the 409 duplicate member, the 403 viewer request and the 400 validation requests.

## 9. Project layout

```
config/       settings, urls
core/         middleware, exception handler, role helpers, utils
accounts/     User model, registration
workspaces/   Workspace, WorkspaceMember, members/stats actions
documents/    Document, DocumentVersion, Comment, Tag, services (atomic writes), signals
audit/        AuditLog, log_action helper, list/summary
```
