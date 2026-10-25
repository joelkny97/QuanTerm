"""Delivering password reset links.

With ``QUANTERM_SMTP_HOST`` set (and optionally ``QUANTERM_SMTP_PORT``, ``QUANTERM_SMTP_USER``, ``QUANTERM_SMTP_PASSWORD``,
``QUANTERM_SMTP_FROM``, ``QUANTERM_SMTP_TLS=0`` to skip STARTTLS), the link is emailed to the account's address. Otherwise,
or when the account has no email, it is written to the API server log for the operator to pass on; administrators also
see a "reset requested" badge on the Users page. Links point at ``QUANTERM_APP_URL`` (default http://localhost:3000).
"""
from __future__ import annotations

import logging
import os
import smtplib
from email.message import EmailMessage
from typing import Any, Dict
from urllib.parse import quote

log = logging.getLogger('quanterm.auth')


def reset_link(token: str) -> str:
    return f"{os.environ.get('QUANTERM_APP_URL', 'http://localhost:3000').rstrip('/')}/reset-password?token={quote(token)}"


def deliver_reset(user: Dict[str, Any], token: str) -> str:
    """'email' when sent, 'log' when written to the server log."""
    link = reset_link(token)
    host = os.environ.get('QUANTERM_SMTP_HOST')
    if host and user.get('email'):
        message = EmailMessage()
        message['Subject'] = 'Reset your QuanTerm password'
        message['From'] = os.environ.get('QUANTERM_SMTP_FROM', 'quanterm@localhost')
        message['To'] = user['email']
        message.set_content(f"Hi {user['display_name']},\n\nOpen this link within an hour to choose a new password for {user['username']}:\n\n{link}\n\n"
                            'If you did not ask for this, ignore this email; your password stays the same.\n')
        try:
            with smtplib.SMTP(host, int(os.environ.get('QUANTERM_SMTP_PORT', 587)), timeout=15) as smtp:
                if os.environ.get('QUANTERM_SMTP_TLS', '1') != '0':
                    smtp.starttls()
                if os.environ.get('QUANTERM_SMTP_USER'):
                    smtp.login(os.environ['QUANTERM_SMTP_USER'], os.environ.get('QUANTERM_SMTP_PASSWORD', ''))
                smtp.send_message(message)
            return 'email'
        except (OSError, smtplib.SMTPException) as exc:
            log.warning('Could not email the password reset for %s (%s); link follows in this log.', user['username'], exc)
    log.warning('Password reset requested for %s: %s (valid one hour, single use)', user['username'], link)
    return 'log'
