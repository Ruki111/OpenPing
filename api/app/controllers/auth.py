from fastapi import Request

from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    ResendVerificationRequest,
    SignupRequest,
    UpdateProfileRequest,
    VerifyEmailRequest,
)
from app.services.auth import AuthService
from app.dependencies import current_user, current_user_id
from app.core.settings import settings
from app.models.users import User


async def admin_signup(request: SignupRequest, service: AuthService) -> dict:
    user = await service.admin_signup(request)
    return {
        "message": "Signup successful",
        "verification_required": not user.email_verified,
        "user": user.model_dump(exclude={"password"}),
    }


async def login(request: LoginRequest, service: AuthService) -> tuple[dict, str]:
    user, access_token = await service.login(request.email, request.password)
    return user.model_dump(exclude={"password"}), access_token


async def verify_email(request: VerifyEmailRequest, service: AuthService) -> tuple[dict, str]:
    user, access_token = await service.verify_email(request.token)
    return user.model_dump(exclude={"password"}), access_token


async def resend_verification(request: ResendVerificationRequest, service: AuthService) -> dict:
    await service.resend_verification(request.email)
    # Same answer whether or not the address exists or is already verified.
    return {"message": "If that account needs verification, an email is on its way."}


def profile(user: User) -> dict:
    # List fields explicitly to avoid exposing future User columns.
    return {
        "id": user.id,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "org_name": user.org_name,
        "phone": user.phone,
        "email_verified": user.email_verified,
        "phone_verified": user.phone_verified,
        "pending_email": user.pending_email,
        "password_changed_at": user.password_changed_at,
        "email_change_needs_confirmation": settings.resolved_email_verification_required,
        "created_at": user.created_at,
    }


def me(request: Request) -> dict:
    # Use the validated middleware user rather than a second lookup.
    return profile(current_user(request))


async def update_profile(request: Request, body: UpdateProfileRequest, service: AuthService) -> dict:
    return profile(await service.update_profile(current_user_id(request), body))


async def change_password(request: Request, body: ChangePasswordRequest, service: AuthService) -> dict:
    await service.change_password(current_user_id(request), body.current_password, body.new_password)
    return {"message": "Password changed"}
