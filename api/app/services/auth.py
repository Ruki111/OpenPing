import re
from datetime import UTC, datetime

from fastapi import Depends, HTTPException, status
from jwt import InvalidTokenError
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.email import send_verification_email
from app.schemas.auth import SignupRequest, UpdateBusinessRequest, UpdateProfileRequest
from app.core.security import (
    create_access_token,
    decode_email_verification_token,
    hash_password,
    verify_password,
)
from app.core.db import get_session
from app.core.settings import settings
from app.models.users import User
from app.repositories.sessions import SessionRepository
from app.repositories.users import UserRepository
from app.utils.devices import describe_device


def _digits(phone: dict) -> tuple[str, str]:
    """The number itself, ignoring "+" and spacing, so an unchanged phone isn't a change."""
    return tuple(re.sub(r"\D", "", str(phone.get(key, ""))) for key in ("country_code", "number"))  # type: ignore[return-value]


class AuthService:
    def __init__(self, users: UserRepository, sessions: SessionRepository):
        self.users = users
        self.sessions = sessions

    async def _sign_in(self, user: User, user_agent: str | None) -> tuple[User, str]:
        """Record this device as signed in; returns the user and the cookie that proves it."""
        user_id = user.id
        assert user_id is not None
        device, kind = describe_device(user_agent)
        row = await self.sessions.create(user_id, device, kind)
        # The commit expired the user; load it again for the caller.
        user = await self.users.get(user_id)
        assert user is not None
        return user, create_access_token(user_id, row.id)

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

        user = await self.users.save(
            User(
                **request.model_dump(exclude={"password"}),
                # Offload bcrypt's CPU work so unauthenticated requests cannot block the event loop.
                password=await run_in_threadpool(hash_password, request.password),
                # Verified outright when verification is off (development), so the
                # same login path works in both modes.
                email_verified=not settings.resolved_email_verification_required,
            )
        )
        assert user.id is not None
        if not user.email_verified:
            await send_verification_email(user.id, user.email, user.first_name)
        return user

    async def login(self, email: str, password: str, user_agent: str | None) -> tuple[User, str]:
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

        return await self._sign_in(user, user_agent)

    async def verify_email(self, token: str, user_agent: str | None) -> tuple[User, str | None]:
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
        if user is None:
            raise invalid

        if user.pending_email is not None and user.pending_email == email:
            # Confirming a new sign-in address from Settings.
            holder = await self.users.get_by_email(email)
            if holder is not None and holder.id != user.id:
                raise invalid
            user.email, user.pending_email, user.email_verified = email, None, True
            # No sign-in: whoever owns a mistyped address would get the account without its password.
            return await self.users.save(user), None

        if user.email != email:
            raise invalid

        if user.email_verified:
            # Single use. Otherwise a link left in an inbox is a standing login.
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This link was already used. Sign in with your password.",
            )

        user.email_verified = True
        user = await self.users.save(user)
        return await self._sign_in(user, user_agent)

    async def update_profile(self, user_id: str, request: UpdateProfileRequest) -> User:
        user = await self.users.get(user_id)
        assert user is not None
        phone = request.phone_number().model_dump()

        if request.email == user.email:
            if user.pending_email is not None:
                # Explicit cancel: the form was set back to the address they sign in with.
                user.pending_email = None
        elif request.email == user.pending_email:
            # Other fields changed; leave the waiting confirmation alone.
            pass
        else:
            holder = await self.users.get_by_email(request.email)
            if holder is not None and holder.id != user.id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="That email is already in use",
                )
            if settings.resolved_email_verification_required:
                # Sent before anything is saved, so a mail failure leaves the profile untouched.
                if not await send_verification_email(
                    user_id, request.email, request.first_name, changing=True
                ):
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="We couldn't send the confirmation email. Try again in a moment.",
                    )
                user.pending_email = request.email
            else:
                user.email, user.pending_email, user.email_verified = request.email, None, True

        if _digits(phone) != _digits(user.phone):
            user.phone, user.phone_verified = phone, False
        user.first_name, user.last_name = request.first_name, request.last_name
        return await self.users.save(user)

    async def update_business(self, user_id: str, request: UpdateBusinessRequest) -> User:
        user = await self.users.get(user_id)
        assert user is not None
        user.org_name = request.org_name
        user.org_website = request.org_website or None
        user.timezone = request.timezone or None
        # Keeps what Settings doesn't edit (the second address line).
        user.address = {
            **user.address,
            "address_line_1": request.address_line_1,
            "city": request.city,
            "state": request.state,
            "postal_code": request.postal_code,
            "country": request.country,
        }
        return await self.users.save(user)

    async def change_password(
        self, user_id: str, current_password: str, new_password: str, keep_session: str | None
    ) -> User:
        user = await self.users.get(user_id)
        assert user is not None
        if not await run_in_threadpool(verify_password, current_password, user.password):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Your current password isn't right",
            )
        if current_password == new_password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Pick a password you haven't used here",
            )
        user.password = await run_in_threadpool(hash_password, new_password)
        user.password_changed_at = datetime.now(UTC)
        user = await self.users.save(user)
        # A password change usually means another device shouldn't stay in.
        await self.sessions.delete_except(user_id, keep_session)
        return user

    async def resend_verification(self, email: str) -> None:
        user = await self.users.get_by_email(email)
        if (
            user is not None
            and user.id is not None
            and not user.email_verified
            and settings.resolved_email_verification_required
        ):
            await send_verification_email(user.id, user.email, user.first_name)


def get_auth_service(session: AsyncSession = Depends(get_session)) -> AuthService:
    return AuthService(UserRepository(session), SessionRepository(session))
