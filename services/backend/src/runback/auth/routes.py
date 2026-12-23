from fastapi import APIRouter

router = APIRouter(tags=["auth"])

# Reachable without a session: only sign-in and setup status belong here.
public_router = APIRouter(tags=["auth"])
