
import base64

from flask import current_app

from webauthn import (
    generate_registration_options,
    verify_registration_response,
    generate_authentication_options,
    verify_authentication_response,
    options_to_json,
    base64url_to_bytes,
)

from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    ResidentKeyRequirement,
    UserVerificationRequirement,
    PublicKeyCredentialDescriptor,
)


# ============================================================
# CONFIGURATION
# ============================================================

def get_webauthn_config():

    rp_id = current_app.config.get("WEBAUTHN_RP_ID")
    origin = current_app.config.get("WEBAUTHN_ORIGIN")
    rp_name = current_app.config.get(
        "WEBAUTHN_RP_NAME",
        "BizTrace IMS",
    )

    if not rp_id or not origin:
        raise RuntimeError(
            "WebAuthn RP ID and origin are not configured."
        )

    return {
        "rp_id": rp_id,
        "origin": origin,
        "rp_name": rp_name,
    }


# ============================================================
# BASE64URL ENCODING
# ============================================================

def encode_base64url(value):

    return base64.urlsafe_b64encode(
        value
    ).rstrip(b"=").decode("utf-8")


# ============================================================
# USER HANDLE
# ============================================================

def generate_user_handle(company_id, user_id):

    return (
        f"biztrace:{company_id}:{user_id}"
    ).encode("utf-8")


# ============================================================
# GENERATE REGISTRATION OPTIONS
# ============================================================

def generate_biometric_registration_options(
    company,
    user,
    existing_biometrics=None,
):

    config = get_webauthn_config()

    existing_biometrics = existing_biometrics or []

    excluded_credentials = []

    for biometric in existing_biometrics:

        if biometric.credential_id:

            excluded_credentials.append(
                PublicKeyCredentialDescriptor(
                    id=base64url_to_bytes(
                        biometric.credential_id
                    )
                )
            )

    email = getattr(user, "email", None)

    if not email:
        raise ValueError(
            "The staff account does not have an email address."
        )

    display_name = (
        getattr(user, "full_name", None)
        or getattr(user, "name", None)
        or email
    )

    options = generate_registration_options(
        rp_id=config["rp_id"],
        rp_name=config["rp_name"],
        user_id=generate_user_handle(
            company.id,
            user.id,
        ),
        user_name=email,
        user_display_name=display_name,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=excluded_credentials,
        timeout=60000,
    )

    return options


# ============================================================
# VERIFY REGISTRATION RESPONSE
# ============================================================

def verify_biometric_registration(
    credential,
    expected_challenge,
):

    config = get_webauthn_config()

    verification = verify_registration_response(
        credential=credential,
        expected_challenge=expected_challenge,
        expected_rp_id=config["rp_id"],
        expected_origin=config["origin"],
        require_user_verification=True,
    )

    return {
        "credential_id": encode_base64url(
            verification.credential_id
        ),
        "public_key": encode_base64url(
            verification.credential_public_key
        ),
        "sign_count": verification.sign_count,
    }


# ============================================================
# GENERATE AUTHENTICATION OPTIONS
# ============================================================

def generate_biometric_authentication_options(
    biometrics,
):

    config = get_webauthn_config()

    allowed_credentials = []

    for biometric in biometrics:

        if biometric.is_active and biometric.credential_id:

            allowed_credentials.append(
                PublicKeyCredentialDescriptor(
                    id=base64url_to_bytes(
                        biometric.credential_id
                    )
                )
            )

    if not allowed_credentials:
        raise ValueError(
            "No active biometric credentials are enrolled."
        )

    options = generate_authentication_options(
        rp_id=config["rp_id"],
        allow_credentials=allowed_credentials,
        user_verification=UserVerificationRequirement.REQUIRED,
        timeout=60000,
    )

    return options


# ============================================================
# VERIFY AUTHENTICATION RESPONSE
# ============================================================

def verify_biometric_authentication(
    credential,
    expected_challenge,
    biometric,
):

    config = get_webauthn_config()

    verification = verify_authentication_response(
        credential=credential,
        expected_challenge=expected_challenge,
        expected_rp_id=config["rp_id"],
        expected_origin=config["origin"],
        credential_public_key=base64url_to_bytes(
            biometric.public_key
        ),
        credential_current_sign_count=biometric.sign_count,
        require_user_verification=True,
    )

    return {
        "new_sign_count": verification.new_sign_count,
        "user_verified": verification.user_verified,
    }


# ============================================================
# CONVERT OPTIONS TO JSON
# ============================================================

def webauthn_options_to_json(options):

    return options_to_json(options)
