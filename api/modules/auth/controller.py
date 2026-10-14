from fastapi import HTTPException, Request, status
from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.concurrency import run_in_threadpool

from jwt import InvalidTokenError

from modules.auth.email import send_verification_email
from modules.auth.schemas import (
    LoginRequest,
    ResendVerificationRequest,
    SignupRequest,
    VerifyEmailRequest,
)
from modules.auth.security import (
    create_access_token,
    decode_email_verification_token,
    hash_password,
    verify_password,
)
from modules.environment_variable_settings import settings
from modules.middlewares import current_role, current_user
from modules.user.model import User
from modules.user_roles.service import get_or_create_admin_role


async def admin_signup(request: SignupRequest, session: AsyncSession) -> dict:
    # Bootstrap only. This endpoint has to be public — there is nobody to
    # authenticate as before the first account exists — and it mints a role
    # holding every permission. Templates are scoped to the WhatsApp Business
    # Account rather than to a user, so a second admin created by a stranger
    # could read, edit and delete the organisation's live templates through
    # the server's own Meta token. Further accounts belong behind an invite.
    if (await session.exec(select(func.count()).select_from(User))).one():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This workspace already has an owner",
        )

    if (
        await session.exec(select(User).where(User.email == request.email))
    ).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    admin_role = await get_or_create_admin_role(session)
    assert admin_role.id is not None

    user = User(
        **request.model_dump(exclude={"password"}),
        # bcrypt burns ~200 ms of CPU. Left on the event loop it stalls every
        # other request in the worker, which makes an unauthenticated endpoint
        # a cheap way to freeze the API.
        password=await run_in_threadpool(hash_password, request.password),
        role_id=admin_role.id,
        # Verified outright when verification is off (development), so the
        # same login path works in both modes.
        email_verified=not settings.resolved_email_verification_required,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    assert user.id is not None

    verification_required = not user.email_verified
    if verification_required:
        await send_verification_email(user.id, user.email, user.first_name)

    return {
        "message": "Signup successful",
        "verification_required": verification_required,
        "user": user.model_dump(exclude={"password"}),
    }


async def login(request: LoginRequest, session: AsyncSession) -> tuple[dict, str]:
    result = await session.exec(select(User).where(User.email == request.email))
    user = result.first()
    if not user or not await run_in_threadpool(
        verify_password, request.password, user.password
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if settings.resolved_email_verification_required and not user.email_verified:
        # After the password check, so this does not reveal which addresses
        # are registered.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email not verified. Check your inbox for the verification link.",
        )

    assert user.id is not None
    access_token = create_access_token(user.id)

    return user.model_dump(exclude={"password"}), access_token


async def verify_email(
    request: VerifyEmailRequest, session: AsyncSession
) -> tuple[dict, str]:
    """Consume a magic link: mark the address verified and sign the user in."""
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="This verification link is invalid or has expired.",
    )
    try:
        user_id, email = decode_email_verification_token(request.token)
    except InvalidTokenError:
        raise invalid from None

    user = await session.get(User, user_id)
    if user is None or user.email != email:
        raise invalid

    if user.email_verified:
        # Single use. Otherwise a link left in an inbox is a standing login.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This link was already used. Sign in with your password.",
        )

    user.email_verified = True
    session.add(user)
    await session.commit()
    await session.refresh(user)
    assert user.id is not None

    return user.model_dump(exclude={"password"}), create_access_token(user.id)


async def resend_verification(
    request: ResendVerificationRequest, session: AsyncSession
) -> dict:
    # Same answer whether or not the address exists or is already verified.
    user = (
        await session.exec(select(User).where(User.email == request.email))
    ).first()
    if (
        user is not None
        and user.id is not None
        and not user.email_verified
        and settings.resolved_email_verification_required
    ):
        await send_verification_email(user.id, user.email, user.first_name)
    return {"message": "If that account needs verification, an email is on its way."}


def me(request: Request) -> dict:
    # The auth middleware already resolved and validated this user, so no DB
    # lookup is needed here. Listed field by field rather than dumped whole,
    # so a column added to User later is not published by accident.
    user = current_user(request)
    return {
        "id": user.id,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "org_name": user.org_name,
        "role_type": current_role(request).role_type,
    }
