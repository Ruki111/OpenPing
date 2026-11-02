from fastapi import APIRouter, Depends, Request, Response

from app.controllers import auth as controller
from app.utils.cookies import clear_access_token_cookie, set_access_token_cookie
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    ResendVerificationRequest,
    SignupRequest,
    UpdateProfileRequest,
    VerifyEmailRequest,
)
from app.services.auth import AuthService, get_auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/admin-signup")
async def admin_signup(request: SignupRequest, service: AuthService = Depends(get_auth_service)):
    return await controller.admin_signup(request, service)


@router.post("/login")
async def login(
    request: LoginRequest,
    response: Response,
    service: AuthService = Depends(get_auth_service),
):
    user, access_token = await controller.login(request, service)
    set_access_token_cookie(response, access_token)
    return {"message": "Login successful", "user": user}


@router.post("/verify-email")
async def verify_email(
    request: VerifyEmailRequest,
    response: Response,
    service: AuthService = Depends(get_auth_service),
):
    user, access_token = await controller.verify_email(request, service)
    set_access_token_cookie(response, access_token)
    return {"message": "Email verified", "user": user}


@router.post("/resend-verification")
async def resend_verification(
    request: ResendVerificationRequest,
    service: AuthService = Depends(get_auth_service),
):
    return await controller.resend_verification(request, service)


@router.post("/logout")
async def logout(response: Response):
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


@router.post("/change-password")
async def change_password(
    request: Request,
    body: ChangePasswordRequest,
    service: AuthService = Depends(get_auth_service),
):
    return await controller.change_password(request, body, service)
