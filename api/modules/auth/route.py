from fastapi import APIRouter, Depends, Request, Response
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.auth import controller
from modules.auth.cookies_utility import clear_access_token_cookie, set_access_token_cookie
from modules.auth.schema import (
    LoginRequest,
    ResendVerificationRequest,
    SignupRequest,
    VerifyEmailRequest,
)
from modules.db.session import get_session

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/admin-signup")
async def admin_signup(request: SignupRequest, session: AsyncSession = Depends(get_session)):
    return await controller.admin_signup(request, session)


@router.post("/login")
async def login(
    request: LoginRequest,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    user, access_token = await controller.login(request, session)
    set_access_token_cookie(response, access_token)
    return {"message": "Login successful", "user": user}


@router.post("/verify-email")
async def verify_email(
    request: VerifyEmailRequest,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    user, access_token = await controller.verify_email(request, session)
    set_access_token_cookie(response, access_token)
    return {"message": "Email verified", "user": user}


@router.post("/resend-verification")
async def resend_verification(
    request: ResendVerificationRequest,
    session: AsyncSession = Depends(get_session),
):
    return await controller.resend_verification(request, session)


@router.post("/logout")
async def logout(response: Response):
    clear_access_token_cookie(response)
    return {"message": "Logged out"}


@router.get("/me")
async def me(request: Request):
    return controller.me(request)
