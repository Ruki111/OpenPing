"""Outgoing email. Only verification magic links are sent today."""

import logging
import smtplib
from email.message import EmailMessage
from urllib.parse import quote

from starlette.concurrency import run_in_threadpool

from app.core.security import create_email_verification_token
from app.core.settings import settings

logger = logging.getLogger(__name__)

_SMTP_TIMEOUT = 15


def _send(message: EmailMessage) -> None:
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=_SMTP_TIMEOUT) as smtp:
        if settings.smtp_starttls:
            smtp.starttls()
        if settings.smtp_username:
            smtp.login(settings.smtp_username, settings.smtp_password)
        smtp.send_message(message)


def verification_link(user_id: str, email: str) -> str:
    token = create_email_verification_token(user_id, email)
    base = settings.frontend_url.rstrip("/")
    return f"{base}/verify-email?token={quote(token)}"


async def send_verification_email(user_id: str, email: str, first_name: str, *, changing: bool = False) -> bool:
    """Return SMTP acceptance; never raise after signup has persisted the user, so callers can
    offer a resend. `changing` words it for someone switching the address they sign in with."""
    link = verification_link(user_id, email)

    message = EmailMessage()
    message["Subject"] = "Confirm your new email for OpenPing" if changing else "Verify your email for OpenPing"
    message["From"] = settings.smtp_from
    message["To"] = email
    if changing:
        message.set_content(
            f"Hi {first_name},\n\n"
            "Confirm this address to use it for your OpenPing account:\n\n"
            f"{link}\n\n"
            "Until you do, you keep signing in with your current email. This link works once "
            "and expires in one hour. If you did not ask for this, ignore this email.\n"
        )
    else:
        message.set_content(
            f"Hi {first_name},\n\n"
            "Confirm your email address and sign in to OpenPing:\n\n"
            f"{link}\n\n"
            "This link works once and expires in one hour. If you did not create "
            "an OpenPing account, ignore this email.\n"
        )

    try:
        await run_in_threadpool(_send, message)
    except (OSError, smtplib.SMTPException):
        logger.exception("Could not send verification email to %s", email)
        return False
    return True
