# API Monitor

This repository is being rebuilt from a Django prototype into the architecture
defined in `Required files/`. The old prototype remains reference material only.

## Local foundation

1. Copy `.env.example` to `.env` and replace `JWT_SECRET`.
2. Start PostgreSQL and Redis with `docker compose up -d`.
3. From `backend/`, install the project dependencies with your preferred Python
   environment manager.
4. Run `uvicorn app.main:app --reload`.
5. Open `http://localhost:8000/health`.

The next build slice adds Alembic migrations, authentication/workspaces, and
workspace-scoped monitor CRUD.
