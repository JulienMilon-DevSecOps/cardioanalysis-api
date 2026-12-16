"""Sending e-mails over SMTP: the application e-mails Keycloak does not send.

Keycloak sends the identity e-mails (address verification, forgotten
password). The API sends the others: account opened, request not accepted,
new request (to the administrator), registration reopened (waiting list).

One e-mail per recipient, never a list of visible addresses. Each e-mail has a
plain text part and an HTML part, a ``Reply-To`` (replies reach a mailbox
someone reads, not the sending account) and ``Auto-Submitted: auto-generated``
(asks servers not to send automatic replies).

Connection modes (``SMTP_SECURITY``):

* ``ssl``: TLS from the start (port 465);
* ``starttls``: plain connection upgraded to TLS (port 587);
* ``none``: no encryption, for the local Mailpit only. A password is never
  sent over such a connection: the mailer refuses to send.

Certificates are always verified. The password is never logged nor put in an
exception message.
"""

from __future__ import annotations

import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from typing import Protocol

from app.config import (
    MAIL_REPLY_TO,
    SMTP_HOST,
    SMTP_PASSWORD,
    SMTP_PORT,
    SMTP_SECURITY,
    SMTP_SENDER,
    SMTP_SENDER_NAME,
    SMTP_USER,
)

SECURITY_MODES = ("ssl", "starttls", "none")
_TIMEOUT_SECONDS = 15


class MailerUnavailableError(Exception):
    """The mailer is not configured, or its configuration is unsafe."""


@dataclass(frozen=True)
class Email:
    """One e-mail to one recipient."""

    to: str
    subject: str
    text: str
    html: str


class Mailer(Protocol):
    """What the API needs to send an e-mail."""

    def ensure_configured(self) -> None:
        """Raise ``MailerUnavailableError`` if e-mails cannot be sent."""

    def send(self, email: Email) -> None:
        """Send one e-mail (``smtplib.SMTPException`` or ``OSError`` on failure)."""


@dataclass(frozen=True)
class SmtpSettings:
    """Connection to the SMTP server and sender of the e-mails."""

    host: str
    port: int
    security: str
    user: str
    password: str = field(repr=False)
    sender: str
    sender_name: str = "cardioanalysis"
    reply_to: str = ""


def build_message(email: Email, settings: SmtpSettings) -> EmailMessage:
    """Build the MIME message: text part, HTML alternative and headers."""
    message = EmailMessage()
    message["From"] = formataddr((settings.sender_name, settings.sender))
    message["To"] = email.to
    if settings.reply_to:
        message["Reply-To"] = settings.reply_to
    message["Subject"] = email.subject
    message["Date"] = formatdate(usegmt=True)
    domain = settings.sender.rpartition("@")[2] or None
    message["Message-ID"] = make_msgid(domain=domain)
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(email.text)
    message.add_alternative(email.html, subtype="html")
    return message


class SmtpMailer:
    """Send e-mails through an SMTP server, one connection per e-mail.

    Sending is rare (a few e-mails a day): no connection is kept open.
    """

    def __init__(self, settings: SmtpSettings) -> None:
        """Keep the settings; nothing is checked before the first use."""
        self._settings = settings

    def ensure_configured(self) -> None:
        """Refuse a missing or unsafe configuration.

        Raises:
            MailerUnavailableError: no host or sender, unknown security mode,
                or a password with ``security = none``.

        """
        settings = self._settings
        if not settings.host or not settings.sender:
            raise MailerUnavailableError("SMTP_HOST or SMTP_SENDER not set")
        if settings.security not in SECURITY_MODES:
            raise MailerUnavailableError(
                f"SMTP_SECURITY must be one of {', '.join(SECURITY_MODES)}"
            )
        if settings.security == "none" and settings.password:
            raise MailerUnavailableError(
                "a password is never sent over an unencrypted connection"
            )

    def send(self, email: Email) -> None:
        """Send one e-mail.

        Raises:
            MailerUnavailableError: see :meth:`ensure_configured`.
            smtplib.SMTPException, OSError: the server refused or is unreachable.

        """
        self.ensure_configured()
        settings = self._settings
        message = build_message(email, settings)
        context = ssl.create_default_context()
        if settings.security == "ssl":
            client = smtplib.SMTP_SSL(
                settings.host, settings.port, timeout=_TIMEOUT_SECONDS, context=context
            )
        else:
            client = smtplib.SMTP(
                settings.host, settings.port, timeout=_TIMEOUT_SECONDS
            )
        with client:
            if settings.security == "starttls":
                client.starttls(context=context)
            if settings.user:
                client.login(settings.user, settings.password)
            client.send_message(message)


_shared: SmtpMailer | None = None


def shared_mailer() -> SmtpMailer:
    """Return the mailer configured from the environment (one per process)."""
    global _shared  # noqa: PLW0603 — built once, on first use
    if _shared is None:
        _shared = SmtpMailer(
            SmtpSettings(
                host=SMTP_HOST,
                port=SMTP_PORT,
                security=SMTP_SECURITY,
                user=SMTP_USER,
                password=SMTP_PASSWORD,
                sender=SMTP_SENDER,
                sender_name=SMTP_SENDER_NAME,
                reply_to=MAIL_REPLY_TO,
            )
        )
    return _shared
