# Prototype Migration Audit

## Decision

The existing Django project is retained as a read-only reference during the
replacement. New production code belongs in `backend/` and `frontend/`.

| Existing file or area | Decision | Rationale |
| --- | --- | --- |
| `manage.py`, `config/` | Remove from the production path | Django conflicts with the required FastAPI backend. |
| `monitors/models.py` | Replace | The two models lack workspaces, configuration versions, execution attempts, policies, and indexes. |
| `monitors/services.py` | Replace | It uses `requests`, has blanket exception handling, and has no SSRF boundary. |
| `monitors/stats.py` | Refactor | Its uptime and latency concepts carry forward, implemented as bounded database aggregations. |
| `monitors/admin.py` | Remove | Admin is not the specified product UI. |
| `monitors/views.py`, `tests.py` | Replace | The MVP requires versioned FastAPI endpoints and security-focused tests. |
| `db.sqlite3`, `__pycache__/` | Remove from Git | Generated local artifacts; PostgreSQL is authoritative. |
| `requirements.txt` | Replace | Dependencies move to `backend/pyproject.toml`. |

## Migration Rules

- Do not import code from the Django prototype into the new runtime.
- Do not copy the SQLite database into PostgreSQL.
- Preserve only behavior that is compatible with the documented architecture.
- Delete the prototype only after the replacement MVP is verified and its data,
  if any, has an explicit migration plan.
