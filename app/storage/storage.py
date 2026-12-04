import os
import io
import uuid
from functools import lru_cache

from flask import current_app
from PIL import Image, UnidentifiedImageError
from supabase import create_client


# ============================================================
# STORAGE SETTINGS
# ============================================================

MAX_IMAGE_SIZE = 5 * 1024 * 1024  # 5 MB

ALLOWED_FORMATS = {
    "JPEG": ("jpg", "image/jpeg"),
    "PNG": ("png", "image/png"),
    "WEBP": ("webp", "image/webp"),
}

MAX_IMAGE_DIMENSION = 6000


# ============================================================
# SUPABASE CLIENT
# ============================================================

def get_supabase_client():
    """
    Return the cached Supabase client for this Flask app.
    """

    client = current_app.extensions.get(
        "storefront_supabase_client"
    )

    if client is not None:
        return client

    supabase_url = current_app.config.get(
        "SUPABASE_URL"
    )

    supabase_key = current_app.config.get(
        "SUPABASE_SECRET_KEY"
    )

    if not supabase_url or not supabase_key:
        raise RuntimeError(
            "Supabase is not configured. "
            "Check SUPABASE_URL and SUPABASE_SECRET_KEY."
        )

    client = create_client(
        supabase_url,
        supabase_key
    )

    current_app.extensions[
        "storefront_supabase_client"
    ] = client

    return client


# ============================================================
# STORAGE BUCKET
# ============================================================

def get_storefront_bucket():
    """
    Return the configured storefront storage bucket.

    Falls back to storefront-assets if the configuration
    is missing, None, or an empty string.
    """

    bucket = (
        current_app.config.get("SUPABASE_STOREFRONT_BUCKET")
        or "storefront-assets"
    )

    bucket = str(bucket).strip()

    if not bucket:
        raise RuntimeError(
            "Supabase storefront storage bucket is not configured."
        )

    return bucket

# ============================================================
# IMAGE VALIDATION
# ============================================================

def validate_storefront_image(file_storage):
    """
    Validate uploaded image files.

    Supported:
        JPEG
        PNG
        WEBP

    Maximum:
        5 MB

    Returns:
        image_bytes
        extension
        content_type
    """

    if not file_storage:
        raise ValueError(
            "Please select an image."
        )

    image_bytes = file_storage.read()

    if not image_bytes:
        raise ValueError(
            "The selected image is empty."
        )

    if len(image_bytes) > MAX_IMAGE_SIZE:
        raise ValueError(
            "Image size cannot exceed 5 MB."
        )

    try:
        with Image.open(
            io.BytesIO(image_bytes)
        ) as image:

            image_format = image.format

            if image_format not in ALLOWED_FORMATS:
                raise ValueError(
                    "Only JPG, PNG and WEBP images are allowed."
                )

            width, height = image.size

            if (
                width <= 0
                or height <= 0
                or width > MAX_IMAGE_DIMENSION
                or height > MAX_IMAGE_DIMENSION
            ):
                raise ValueError(
                    "Image dimensions are invalid or too large."
                )

            image.verify()

        # Reopen and fully decode the image after verify().
        with Image.open(
            io.BytesIO(image_bytes)
        ) as image:

            image.load()

    except (
        UnidentifiedImageError,
        OSError,
        SyntaxError
    ):
        raise ValueError(
            "The uploaded file is not a valid image."
        )

    extension, content_type = ALLOWED_FORMATS[
        image_format
    ]

    return (
        image_bytes,
        extension,
        content_type
    )


# ============================================================
# STORAGE PATH GENERATOR
# ============================================================

def generate_storefront_image_path(
    company_id,
    image_type,
    extension,
    product_id=None
):
    """
    Generate a unique company-specific storage path.

    Supported image types:
        logo
        cover
        product
    """

    filename = (
        f"{uuid.uuid4().hex}.{extension}"
    )

    if image_type == "logo":

        return (
            f"companies/company_{company_id}/"
            f"logo/{filename}"
        )

    if image_type == "cover":

        return (
            f"companies/company_{company_id}/"
            f"cover/{filename}"
        )

    if image_type == "product":

        if product_id is None:
            raise ValueError(
                "Product ID is required for product images."
            )

        return (
            f"companies/company_{company_id}/"
            f"products/product_{product_id}/{filename}"
        )

    raise ValueError(
        "Unsupported storefront image type."
    )


# ============================================================
# UPLOAD STOREFRONT IMAGE
# ============================================================

def upload_storefront_image(
    image_bytes,
    company_id,
    image_type,
    extension,
    content_type,
    product_id=None
):
    """
    Upload an already validated image to Supabase.

    Returns:
        Supabase object path.

    Store the returned object path in the database.
    """

    if not image_bytes:
        raise ValueError(
            "Image data is empty."
        )

    if len(image_bytes) > MAX_IMAGE_SIZE:
        raise ValueError(
            "Image size cannot exceed 5 MB."
        )

    object_path = generate_storefront_image_path(
        company_id=company_id,
        image_type=image_type,
        extension=extension,
        product_id=product_id
    )

    client = get_supabase_client()

    bucket = get_storefront_bucket()

    client.storage.from_(bucket).upload(
        path=object_path,
        file=image_bytes,
        file_options={
            "content-type": content_type,
            "cache-control": "3600",
            "upsert": "false"
        }
    )

    return object_path


# ============================================================
# PUBLIC IMAGE URL
# ============================================================

def get_storefront_image_url(object_path):
    """
    Convert a stored Supabase object path into a public image URL.
    """

    if not object_path:
        return None

    client = get_supabase_client()
    bucket = get_storefront_bucket()

    result = client.storage.from_(bucket).get_public_url(
        object_path
    )

    current_app.logger.info(
        "STOREFRONT IMAGE DEBUG: path=%s url=%s",
        object_path,
        result
    )

    if isinstance(result, str):
        return result

    if isinstance(result, dict):
        return result.get("publicUrl") or result.get("publicURL")

    return getattr(result, "public_url", None)

# ============================================================
# DELETE STOREFRONT IMAGE
# ============================================================

def delete_storefront_image(object_path):
    """
    Delete an image from Supabase.

    Only accepts paths belonging to the storefront-assets
    company directory.
    """

    if not object_path:
        return False

    if not isinstance(object_path, str):
        raise ValueError(
            "Invalid storage path."
        )

    if (
        not object_path.startswith("companies/company_")
        or ".." in object_path
        or object_path.startswith("/")
    ):
        raise ValueError(
            "Invalid storefront storage path."
        )

    client = get_supabase_client()

    bucket = get_storefront_bucket()

    client.storage.from_(bucket).remove(
        [object_path]
    )

    return True


# ============================================================
# REPLACE STOREFRONT IMAGE
# ============================================================

def replace_storefront_image(
    file_storage,
    company_id,
    image_type,
    old_object_path=None,
    product_id=None
):
    """
    Upload a replacement image.

    The old image is deleted only after the new upload
    succeeds.

    Returns:
        new object path.
    """

    (
        image_bytes,
        extension,
        content_type
    ) = validate_storefront_image(
        file_storage
    )

    new_object_path = upload_storefront_image(
        image_bytes=image_bytes,
        company_id=company_id,
        image_type=image_type,
        extension=extension,
        content_type=content_type,
        product_id=product_id
    )

    if old_object_path:
        try:
            delete_storefront_image(
                old_object_path
            )

        except Exception:
            current_app.logger.exception(
                "Old storefront image could not be deleted: %s",
                old_object_path
            )

    return new_object_path



# ============================================================
# PRIVATE PAYMENT EVIDENCE STORAGE
# ============================================================

PAYMENT_EVIDENCE_MAX_SIZE = 5 * 1024 * 1024

PAYMENT_EVIDENCE_ALLOWED_IMAGES = {
    "JPEG": ("jpg", "image/jpeg"),
    "PNG": ("png", "image/png"),
    "WEBP": ("webp", "image/webp"),
}


def get_payment_evidence_bucket():
    """Return the dedicated private payment evidence bucket."""
    bucket = (
        current_app.config.get("SUPABASE_PAYMENT_EVIDENCE_BUCKET")
        or os.getenv("SUPABASE_PAYMENT_EVIDENCE_BUCKET")
    )

    if not bucket:
        raise RuntimeError(
            "SUPABASE_PAYMENT_EVIDENCE_BUCKET is not configured."
        )

    return bucket

def validate_payment_evidence(file_storage):
    """
    Validate uploaded payment evidence using its actual file content.

    Supported formats:
    - PDF
    - JPEG
    - PNG
    - WEBP

    Returns:
        (file_bytes, extension, content_type)
    """
    if not file_storage or not file_storage.filename:
        raise ValueError("Please select a payment evidence file.")

    file_bytes = file_storage.read()

    if not file_bytes:
        raise ValueError("The uploaded file is empty.")

    if len(file_bytes) > PAYMENT_EVIDENCE_MAX_SIZE:
        raise ValueError("Payment evidence must not exceed 5 MB.")

    # PDF validation
    if file_bytes.startswith(b"%PDF-"):
        return file_bytes, "pdf", "application/pdf"

    # Image validation
    try:
        image = Image.open(io.BytesIO(file_bytes))

        image_format = image.format
        image.verify()

        if image_format not in PAYMENT_EVIDENCE_ALLOWED_IMAGES:
            raise ValueError(
                "Only PDF, JPEG, PNG and WEBP files are supported."
            )

        # Reopen after verify() to inspect image dimensions.
        image = Image.open(io.BytesIO(file_bytes))

        width, height = image.size

        if width < 1 or height < 1:
            raise ValueError("The uploaded image is invalid.")

        if (
            width > MAX_IMAGE_DIMENSION
            or height > MAX_IMAGE_DIMENSION
        ):
            raise ValueError(
                "The uploaded image dimensions are too large."
            )

        extension, content_type = (
            PAYMENT_EVIDENCE_ALLOWED_IMAGES[image_format]
        )

        return file_bytes, extension, content_type

    except UnidentifiedImageError:
        raise ValueError(
            "Unsupported file. Upload a PDF, JPEG, PNG or WEBP file."
        )

    except OSError:
        raise ValueError("The uploaded file is invalid.")


def generate_payment_evidence_path(
    company_id,
    order_id,
    extension,
):
    """
    Generate a unique private object path for payment evidence.
    """
    if extension not in {"pdf", "jpg", "png", "webp"}:
        raise ValueError("Unsupported payment evidence format.")

    filename = f"{uuid.uuid4().hex}.{extension}"

    return (
        f"companies/company_{company_id}/"
        f"orders/order_{order_id}/payment-evidence/{filename}"
    )


def upload_payment_evidence(
    file_storage,
    company_id,
    order_id,
):
    """
    Validate and upload payment evidence to the private bucket.

    Returns the private storage object path, not a public URL.
    """
    file_bytes, extension, content_type = (
        validate_payment_evidence(file_storage)
    )

    bucket = get_payment_evidence_bucket()

    path = generate_payment_evidence_path(
        company_id,
        order_id,
        extension,
    )

    client = get_supabase_client()

    client.storage.from_(bucket).upload(
        path,
        file_bytes,
        file_options={
            "content-type": content_type,
            "cache-control": "no-store",
            "upsert": "false",
        },
    )

    return path


def get_payment_evidence_signed_url(
    path,
    expires_in=300,
):
    """
    Generate a temporary signed URL for authorised staff.

    Default expiry: 5 minutes.

    The caller must first verify company, order and branch access.
    """
    if not path:
        raise ValueError("Payment evidence path is missing.")

    if (
        not isinstance(path, str)
        or path.startswith("/")
        or ".." in path.split("/")
        or not path.startswith("companies/company_")
    ):
        raise ValueError("Invalid payment evidence path.")

    try:
        expires_in = int(expires_in)
    except (TypeError, ValueError):
        raise ValueError("Invalid signed URL expiry.")

    if expires_in < 1 or expires_in > 3600:
        raise ValueError(
            "Signed URL expiry must be between 1 and 3600 seconds."
        )

    bucket = get_payment_evidence_bucket()
    client = get_supabase_client()

    response = client.storage.from_(bucket).create_signed_url(
        path,
        expires_in,
    )

    signed_url = (
        response.get("signedURL")
        or response.get("signedUrl")
    )

    if not signed_url:
        raise RuntimeError(
            "Supabase did not return a signed payment evidence URL."
        )

    return signed_url


def delete_payment_evidence(path):
    """
    Delete a payment evidence object from the private bucket.
    """
    if not path:
        return False

    if (
        not isinstance(path, str)
        or path.startswith("/")
        or ".." in path.split("/")
        or not path.startswith("companies/company_")
    ):
        raise ValueError("Invalid payment evidence path.")

    bucket = get_payment_evidence_bucket()
    client = get_supabase_client()

    client.storage.from_(bucket).remove([path])

    return True
