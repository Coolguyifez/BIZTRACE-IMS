
import os

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app


def get_storefront_fernet():
    """
    Return the Fernet encryption handler for storefront credentials.
    """

    key = current_app.config.get("STOREFRONT_ENCRYPTION_KEY")

    if not key:
        key = os.environ.get("STOREFRONT_ENCRYPTION_KEY")

    if not key:
        raise RuntimeError(
            "STOREFRONT_ENCRYPTION_KEY is not configured."
        )

    if isinstance(key, str):
        key = key.encode("utf-8")

    try:
        return Fernet(key)
    except (ValueError, TypeError):
        raise RuntimeError(
            "STOREFRONT_ENCRYPTION_KEY is invalid. "
            "Generate a valid Fernet key."
        )


def encrypt_storefront_secret(value):
    """
    Encrypt a company's Paystack secret or webhook secret.
    """

    if not value:
        return None

    fernet = get_storefront_fernet()

    return fernet.encrypt(
        value.strip().encode("utf-8")
    ).decode("utf-8")


def decrypt_storefront_secret(encrypted_value):
    """
    Decrypt a company's stored Paystack credential.
    """

    if not encrypted_value:
        return None

    fernet = get_storefront_fernet()

    try:
        return fernet.decrypt(
            encrypted_value.encode("utf-8")
        ).decode("utf-8")

    except (InvalidToken, ValueError, TypeError):
        current_app.logger.exception(
            "Could not decrypt storefront payment credentials."
        )

        raise RuntimeError(
            "The stored storefront payment credentials "
            "could not be decrypted."
        )
