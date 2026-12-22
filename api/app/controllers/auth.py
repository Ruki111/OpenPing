from fastapi import Request
from jwt import InvalidTokenError

from app.schemas.auth import (
    ChangePasswordRequest,
    CreateApiTokenRequest,
    LoginRequest,
    SignupRequest,
    UpdateBusinessRequest,
    UpdateProfileRequest,
)
from app.core import token_scopes
from app.core.security import decode_access_token
from app.services.api_tokens import ApiTokenService
from app.services.auth import AuthService
from app.services.sessions import SessionService
from app.dependencies import current_user, current_user_id
from app.core.settings import settings
from app.models.users import User


async def admin_signup(request: SignupRequest, service: AuthService) -> dict:
    user = await service.admin_signup(request)
    return {"message": "Signup successful", "user": user.model_dump(exclude={"password"})}


async def login(request: LoginRequest, http: Request, service: AuthService) -> tuple[dict, str]:
    user, access_token = await service.login(request.email, request.password, http.headers.get("user-agent"))
    return user.model_dump(exclude={"password"}), access_token


def profile(user: User) -> dict:
    # List fields explicitly to avoid exposing future User columns.
    return {
        "id": user.id,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "org_name": user.org_name,
        "org_website": user.org_website,
        "address": user.address,
        "timezone": user.timezone,
        "phone": user.phone,
        "password_changed_at": user.password_changed_at,
        "created_at": user.created_at,
    }


def me(request: Request) -> dict:
    # Use the validated middleware user rather than a second lookup.
    return profile(current_user(request))


async def update_profile(request: Request, body: UpdateProfileRequest, service: AuthService) -> dict:
    return profile(await service.update_profile(current_user_id(request), body))


async def update_business(request: Request, body: UpdateBusinessRequest, service: AuthService) -> dict:
    return profile(await service.update_business(current_user_id(request), body))


async def change_password(request: Request, body: ChangePasswordRequest, service: AuthService) -> dict:
    await service.change_password(
        current_user_id(request), body.current_password, body.new_password, request.state.session_id
    )
    return {"message": "Password changed"}


async def sessions(request: Request, service: SessionService) -> dict:
    return {"sessions": await service.list(current_user_id(request), request.state.session_id)}


async def revoke_session(request: Request, session_id: str, service: SessionService) -> dict:
    await service.revoke(current_user_id(request), session_id, request.state.session_id)
    return {"message": "Signed out"}


async def revoke_other_sessions(request: Request, service: SessionService) -> dict:
    return {"signed_out": await service.revoke_others(current_user_id(request), request.state.session_id)}


async def api_tokens(request: Request, service: ApiTokenService) -> dict:
    return {"tokens": await service.list(current_user_id(request)), "scopes": token_scopes.listed()}


async def create_api_token(request: Request, body: CreateApiTokenRequest, service: ApiTokenService) -> dict:
    return await service.create(current_user_id(request), body.name, body.scopes, body.expires_in_days)


async def revoke_api_token(request: Request, token_id: str, service: ApiTokenService) -> dict:
    await service.revoke(current_user_id(request), token_id)
    return {"message": "Token revoked"}


async def logout(request: Request, service: SessionService) -> None:
    """Public route, so read the cookie ourselves: a stale or missing one just means nothing to end."""
    try:
        user_id, session_id = decode_access_token(request.cookies.get(settings.jwt_cookie_name, ""))
    except InvalidTokenError:
        return
    await service.end(user_id, session_id)
