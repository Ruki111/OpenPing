from fastapi import Depends, HTTPException, status
from jwt import InvalidTokenError
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.concurrency import run_in_threadpool

from modules.auth.email import send_verification_email
from modules.auth.schemas import SignupRequest
from modules.auth.security import (
    create_access_token,
    decode_email_verification_token,
    hash_password,
    verify_password,
)
from modules.db.session import get_session
from modules.environment_variable_settings import settings
from modules.user.model import User
from modules.user.repository import UserRepository
from modules.user_roles.service import RoleService, get_role_service


class AuthService:
    def __init__(self, users: UserRepository, roles: RoleService):
        self.users = users
        self.roles = roles

    async def admin_signup(self, request: SignupRequest) -> User:
        # Public signup bootstraps the first admin only. Further accounts require invites to
        # prevent strangers accessing WABA templates through the server's token.
        if await self.users.count():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This workspace already has an owner",
            )
        if await self.users.get_by_email(request.email):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email already registered",
            )

        admin_role = await self.roles.get_or_create_admin_role()
        assert admin_role.id is not None

        user = await self.users.save(
            User(
                **request.model_dump(exclude={"password"}),
                # Offload bcrypt's CPU work so unauthenticated requests cannot block the event loop.
                password=await run_in_threadpool(hash_password, request.password),
                role_id=admin_role.id,
                # Verified outright when verification is off (development), so the
                # same login path works in both modes.
                email_verified=not settings.resolved_email_verification_required,
            )
        )
        assert user.id is not None
        if not user.email_verified:
            await send_verification_email(user.id, user.email, user.first_name)
        return user

    async def login(self, email: str, password: str) -> tuple[User, str]:
        user = await self.users.get_by_email(email)
        if not user or not await run_in_threadpool(verify_password, password, user.password):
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
        return user, create_access_token(user.id)

    async def verify_email(self, token: str) -> tuple[User, str]:
        """Consume a magic link: mark the address verified and sign the user in."""
        invalid = HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This verification link is invalid or has expired.",
        )
        try:
            user_id, email = decode_email_verification_token(token)
        except InvalidTokenError:
            raise invalid from None

        user = await self.users.get(user_id)
        if user is None or user.email != email:
            raise invalid

        if user.email_verified:
            # Single use. Otherwise a link left in an inbox is a standing login.
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This link was already used. Sign in with your password.",
            )

        user.email_verified = True
        user = await self.users.save(user)
        assert user.id is not None
        return user, create_access_token(user.id)

    async def resend_verification(self, email: str) -> None:
        user = await self.users.get_by_email(email)
        if (
            user is not None
            and user.id is not None
            and not user.email_verified
            and settings.resolved_email_verification_required
        ):
            await send_verification_email(user.id, user.email, user.first_name)


def get_auth_service(
    session: AsyncSession = Depends(get_session),
    roles: RoleService = Depends(get_role_service),
) -> AuthService:
    # FastAPI caches get_session per request, so roles and users share one transaction.
    return AuthService(UserRepository(session), roles)
