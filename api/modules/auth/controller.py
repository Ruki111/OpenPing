from fastapi import Request

from modules.auth.schemas import (
    LoginRequest,
    ResendVerificationRequest,
    SignupRequest,
    VerifyEmailRequest,
)
from modules.auth.service import AuthService
from modules.middlewares import current_role, current_user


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


def me(request: Request) -> dict:
    # Use the validated middleware user; list fields explicitly to avoid exposing future User
    # columns.
    user = current_user(request)
    return {
        "id": user.id,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "org_name": user.org_name,
        "role_type": current_role(request).role_type,
    }
