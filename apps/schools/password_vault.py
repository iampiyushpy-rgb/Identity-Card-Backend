import base64
import hashlib
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _get_fernet() -> Fernet:
    """Derive a deterministic Fernet cipher from Django SECRET_KEY."""
    digest = hashlib.sha256(settings.SECRET_KEY.encode('utf-8')).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_school_password(raw_password: str) -> str:
    """Encrypt a school admin password for Super Admin retrieval."""
    if not raw_password:
        return ''
    return _get_fernet().encrypt(raw_password.encode('utf-8')).decode('utf-8')


def decrypt_school_password(token: str) -> str:
    """Decrypt a stored school admin password; return empty string if unavailable."""
    if not token:
        return ''
    try:
        return _get_fernet().decrypt(token.encode('utf-8')).decode('utf-8')
    except (InvalidToken, ValueError, TypeError):
        return ''
