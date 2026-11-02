from fastapi import APIRouter, Depends, Request, Response

from app.controllers import auth as controller
from app.models.ids import Id
from app.utils.cookies import clear_access_token_cookie, set_access_token_cookie
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    ResendVerificationRequest,
    SignupRequest,
    UpdateBusinessRequest,
    UpdateProfileRequest,
    VerifyEmailRequest,
)
from app.services.auth import AuthService, get_auth_service
from app.services.sessions import SessionService, get_session_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/admin-signup")
async def admin_signup(request: SignupRequest, service: AuthService = Depends(get_auth_service)):
    return await controller.admin_signup(request, service)


@router.post("/login")
async def login(
    request: LoginRequest,
    http: Request,
    response: Response,
    service: AuthService = Depends(get_auth_service),
):
    user, access_token = await controller.login(request, http, service)
    set_access_token_cookie(response, access_token)
    return {"message": "Login successful", "user": user}


@router.post("/verify-email")
async def verify_email(
    request: VerifyEmailRequest,
    http: Request,
    response: Response,
    service: AuthService = Depends(get_auth_service),
):
    user, access_token = await controller.verify_email(request, http, service)
    if access_token is None:
        return {"message": "Email changed", "user": user, "signed_in": False}
    set_access_token_cookie(response, access_token)
    return {"message": "Email verified", "user": user, "signed_in": True}


@router.post("/resend-verification")
async def resend_verification(
    request: ResendVerificationRequest,
    service: AuthService = Depends(get_auth_service),
):
    return await controller.resend_verification(request, service)


@router.post("/logout")
async def logout(request: Request, response: Response, service: SessionService = Depends(get_session_service)):
    await controller.logout(request, service)
    clear_access_token_cookie(response)
    return {"message": "Logged out"}


@router.get("/me")
async def me(request: Request):
    return controller.me(request)


@router.patch("/me")
async def update_me(
    request: Request,
    body: UpdateProfileRequest,
    service: AuthService = Depends(get_auth_service),
):
    return await controller.update_profile(request, body, service)


@router.patch("/business")
async def update_business(
    request: Request,
    body: UpdateBusinessRequest,
    service: AuthService = Depends(get_auth_service),
):
    return await controller.update_business(request, body, service)


@router.post("/change-password")
async def change_password(
    request: Request,
    body: ChangePasswordRequest,
    service: AuthService = Depends(get_auth_service),
):
    return await controller.change_password(request, body, service)


@router.get("/sessions")
async def sessions(request: Request, service: SessionService = Depends(get_session_service)):
    return await controller.sessions(request, service)


@router.delete("/sessions")
async def revoke_other_sessions(request: Request, service: SessionService = Depends(get_session_service)):
    return await controller.revoke_other_sessions(request, service)


@router.delete("/sessions/{session_id}")
async def revoke_session(session_id: Id, request: Request, service: SessionService = Depends(get_session_service)):
    return await controller.revoke_session(request, session_id, service)
