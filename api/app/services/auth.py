import logging
from contextlib import suppress
from datetime import UTC, datetime

from fastapi import Depends, HTTPException, status
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.schemas.auth import SignupRequest, UpdateBusinessRequest, UpdateProfileRequest
from app.core.audience import RedisError, _redis
from app.core.security import create_access_token, hash_password, verify_password
from app.core.db import get_session
from app.core.settings import settings
from app.models.users import User
from app.repositories.api_tokens import ApiTokenRepository
from app.repositories.sessions import SessionRepository
from app.repositories.users import UserRepository
from app.utils.devices import describe_device

logger = logging.getLogger(__name__)

_NO_ACCOUNT = hash_password("no such account")
# ponytail: per email only, since a proxy hides client IPs. Five guesses a minute caps a brute force
# at ~7k/day. The flip side: anyone who keeps guessing at the owner's email keeps the owner locked
# out too. Add a per-IP key or a CAPTCHA if that is ever abused.
_LOGIN_ATTEMPTS, _LOGIN_WINDOW_SECONDS = 5, 60


def _attempts_key(email: str) -> str:
    # Prefixed with the database name, as audience keys are, so tests never touch the app's.
    return f"{settings.database_url.rsplit('/', 1)[-1]}:login-attempts:{email.lower()}"


class AuthService:
    def __init__(self, users: UserRepository, sessions: SessionRepository, tokens: ApiTokenRepository):
        self.users = users
        self.sessions = sessions
        self.tokens = tokens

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
            )
        )
        return user

    async def login(self, email: str, password: str, user_agent: str | None) -> tuple[User, str]:
        # Count before checking, so parallel guesses can't all slip under the limit. The window
        # starts at the first guess and isn't extended by later ones.
        attempts = _attempts_key(email)
        try:
            async with _redis().pipeline(transaction=True) as pipe:
                count, _ = await pipe.incr(attempts).expire(attempts, _LOGIN_WINDOW_SECONDS, nx=True).execute()
        except RedisError:
            logger.warning("Redis unavailable; login attempts are not being counted")
            count = 0
        if count > _LOGIN_ATTEMPTS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many attempts. Wait a minute and try again.",
            )
        user = await self.users.get_by_email(email)
        # Hash either way: a quick refusal would tell the caller which emails have accounts.
        hashed = user.password if user else _NO_ACCOUNT
        if not await run_in_threadpool(verify_password, password, hashed) or not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )
        with suppress(RedisError):
            await _redis().delete(attempts)
        return await self._sign_in(user, user_agent)

    async def update_profile(self, user_id: str, request: UpdateProfileRequest) -> User:
        user = await self.users.get(user_id)
        assert user is not None
        if request.email != user.email:
            holder = await self.users.get_by_email(request.email)
            if holder is not None and holder.id != user.id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="That email is already in use",
                )
            user.email = request.email
        user.phone = request.phone_number().model_dump()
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
        self, user_id: str, current_password: str, new_password: str, keep_session: str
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
        # A password change usually means another device shouldn't stay in, nor a token one minted.
        await self.sessions.delete_except(user_id, keep_session)
        await self.tokens.delete_all(user_id)
        return user


def get_auth_service(session: AsyncSession = Depends(get_session)) -> AuthService:
    return AuthService(UserRepository(session), SessionRepository(session), ApiTokenRepository(session))
