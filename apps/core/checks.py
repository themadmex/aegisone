from email.utils import parseaddr
from math import isfinite
from urllib.parse import urlsplit

from django.conf import settings
from django.core.checks import Error, register
from django.core.exceptions import ValidationError
from django.core.validators import validate_email


@register(deploy=True)
def check_mail(**kwargs):
    errors = []
    try:
        url = urlsplit(settings.APP_BASE_URL)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.query or url.fragment or url.path or url.hostname in {"localhost", "127.0.0.1", "::1"}
                or url.port == 0):
            raise ValueError
    except ValueError:
        errors.append(Error("Set APP_BASE_URL to the public HTTPS origin.", id="core.E001"))
    try:
        sender = parseaddr(settings.DEFAULT_FROM_EMAIL)[1]
        validate_email(sender)
        if sender.lower().endswith("@localhost"):
            raise ValueError
    except (ValidationError, ValueError):
        errors.append(Error("Configure a valid public sender.", id="core.E002"))
    if (settings.EMAIL_BACKEND != "django.core.mail.backends.smtp.EmailBackend"
            or settings.EMAIL_HOST in {"", "localhost"} or not settings.EMAIL_HOST_USER
            or not settings.EMAIL_HOST_PASSWORD or settings.EMAIL_USE_SSL == settings.EMAIL_USE_TLS
            or not 0 < settings.EMAIL_PORT <= 65535 or not isfinite(settings.EMAIL_TIMEOUT)
            or settings.EMAIL_TIMEOUT <= 0):
        errors.append(Error("Configure authenticated SMTP with SSL or STARTTLS and a timeout.", id="core.E003"))
    return errors
