"""Authentication for the web host.

DevAuth signs users in by email with a signed session cookie. That's enough for local use and tests.
A managed provider (Clerk, Auth0, Supabase Auth, ...) replaces it by verifying the provider's token
and calling `core.service.login(provider, subject, email, name)`. Core only ever sees user ids.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr

from vidgen.app import NotFound, dto

SESSION_KEY = "user_id"


class LoginRequest(BaseModel):
    email: EmailStr
    display_name: str = ""


def current_user(request: Request) -> dto.UserDTO:
    user_id = request.session.get(SESSION_KEY)
    if not user_id:
        raise HTTPException(401, "not signed in")
    try:
        return request.app.state.core.service.get_user(uuid.UUID(user_id))
    except (NotFound, ValueError):
        request.session.clear()
        raise HTTPException(401, "not signed in") from None


def router() -> APIRouter:
    r = APIRouter(prefix="/auth", tags=["auth"])

    @r.post("/login")
    def login(body: LoginRequest, request: Request) -> dto.UserDTO:
        email = body.email.lower()
        user = request.app.state.core.service.login("dev", email, email, body.display_name)
        request.session[SESSION_KEY] = str(user.id)
        return user

    @r.post("/logout")
    def logout(request: Request) -> dict:
        request.session.clear()
        return {"ok": True}

    @r.get("/me")
    def me(user: dto.UserDTO = Depends(current_user)) -> dto.UserDTO:
        return user

    return r
