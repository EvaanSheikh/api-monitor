from fastapi import APIRouter

from app.api.v1 import analytics, auth, executions, incidents, monitors, workspaces

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(workspaces.router)
api_router.include_router(monitors.router)
api_router.include_router(executions.router)
api_router.include_router(incidents.router)
api_router.include_router(analytics.router)
api_router.include_router(analytics.workspace_router)
