"""Outgoing email. Only the verification magic link is sent today."""

import logging
import smtplib
from email.message import EmailMessage
from urllib.parse import quote

from starlette.concurrency import run_in_threadpool

from modules.auth.security import create_email_verification_token
from modules.environment_variable_settings import settings

logger = logging.getLogger(__name__)

_SMTP_TIMEOUT = 15


def _send(message: EmailMessage) -> None:
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=_SMTP_TIMEOUT) as smtp:
        if settings.smtp_starttls:
            smtp.starttls()
        if settings.smtp_username:
            smtp.login(settings.smtp_username, settings.smtp_password)
        smtp.send_message(message)


def verification_link(user_id: int, email: str) -> str:
    token = create_email_verification_token(user_id, email)
    base = settings.frontend_url.rstrip("/")
    return f"{base}/verify-email?token={quote(token)}"


async def send_verification_email(user_id: int, email: str, first_name: str) -> bool:
    """True if the message was handed to the SMTP server.

    Never raises: a mail outage must not turn signup into a 500 after the user
    row exists. The caller can offer a resend.
    """
    link = verification_link(user_id, email)

    message = EmailMessage()
    message["Subject"] = "Verify your email for OpenPing"
    message["From"] = settings.smtp_from
    message["To"] = email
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
