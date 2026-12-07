
import json
import logging
import os
import html

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from flask import current_app, url_for

from sqlalchemy import func, or_

from app.extensions import db

from app.models import (
    Notification,
    NotificationRecipient,
    NotificationAssignment,
    PushSubscription,
    User,
    CompanyMembership,
    Branch,
    BranchMembership,
    Sale,
    SaleItem,
    Product,
    Expense,
    BranchStock,
)

from app.utils.company_settings import (
    company_now,
    format_currency,
    get_company_timezone,
)


logger = logging.getLogger(__name__)


# =========================================================
# NOTIFICATION CATEGORIES
# =========================================================

NOTIFICATION_CATEGORIES = [
    ("sale", "Sales"),
    ("purchase", "Purchases"),
    ("inventory", "Inventory"),
    ("expense", "Expenses"),
    ("cash_deposit", "Cash Deposits"),
    ("storefront_order", "Storefront Orders"),
    ("storefront_payment", "Storefront Payments"),
    ("storefront_sale", "Storefront Sales"),
    ("financial", "Financial"),
]

VALID_NOTIFICATION_CATEGORIES = {
    category
    for category, label in NOTIFICATION_CATEGORIES
}


# =========================================================
# SOUND TYPES
# =========================================================

SOUND_TYPES = {
    "success": {"sound": "success"},
    "system": {"sound": "system"},
    "error": {"sound": "error"},
    "net_loss": {"sound": "net-loss"},
    "gross_loss": {"sound": "gross-loss"},
    "low_stock": {"sound": "low-stock"},
}

VALID_SOUND_TYPES = set(SOUND_TYPES.keys())

SOUND_CATEGORIES = VALID_SOUND_TYPES


# =========================================================
# NOTIFICATION TYPE CONFIGURATION
# =========================================================

NOTIFICATION_TYPES = {
    "sale": {
        "priority": "normal",
        "sound": None,
    },
    "payment": {
        "priority": "normal",
        "sound": None,
    },
    "purchase": {
        "priority": "normal",
        "sound": None,
    },
    "inventory": {
        "priority": "normal",
        "sound": None,
    },
    "expense": {
        "priority": "normal",
        "sound": None,
    },
    "cash_deposit": {
        "priority": "normal",
        "sound": None,
    },
    "receivable": {
        "priority": "high",
        "sound": None,
    },
    "payable": {
        "priority": "high",
        "sound": None,
    },
    "financial": {
        "priority": "critical",
        "sound": None,
    },
    "storefront_order": {
        "priority": "high",
        "sound": None,
    },
    "storefront_payment": {
        "priority": "high",
        "sound": None,
    },
    "storefront_sale": {
        "priority": "normal",
        "sound": None,
    },
    "security": {
        "priority": "high",
        "sound": None,
    },
}


# =========================================================
# TIME HELPERS
# =========================================================

def utc_now():
    return datetime.now(timezone.utc)


def normalize_utc_datetime(value):
    if value is None:
        return None

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def to_company_datetime(value):
    value = normalize_utc_datetime(value)

    if value is None:
        return None

    return value.astimezone(get_company_timezone())


def company_day_boundaries(target_date=None):
    company_timezone = get_company_timezone()

    if target_date is None:
        target_date = company_now().date()

    local_start = datetime.combine(
        target_date,
        datetime.min.time(),
        tzinfo=company_timezone,
    )

    local_end = local_start + timedelta(days=1)

    return (
        local_start.astimezone(timezone.utc),
        local_end.astimezone(timezone.utc),
    )


def get_company_period_dates(start_datetime, end_datetime):
    """
    Convert a UTC datetime period into inclusive company-local
    calendar dates.

    This is intended for database columns stored as SQL DATE,
    such as Sale.sale_date and Expense.expense_date.
    """

    start_datetime = normalize_utc_datetime(start_datetime)
    end_datetime = normalize_utc_datetime(end_datetime)

    if not start_datetime or not end_datetime:
        return None, None

    company_start = to_company_datetime(start_datetime)
    company_end = to_company_datetime(end_datetime)

    if not company_start or not company_end:
        return None, None

    start_date = company_start.date()

    # The end boundary is exclusive.
    # Subtract one microsecond to get the last included date.
    end_date = (
        company_end - timedelta(microseconds=1)
    ).date()

    return start_date, end_date


# =========================================================
# SOUND HELPERS
# =========================================================

def normalize_sound(sound):
    if not sound:
        return None

    return (
        str(sound)
        .strip()
        .lower()
        .replace("_", "-")
    )


def is_sound_type(sound):
    if not sound:
        return False

    normalized = (
        str(sound)
        .strip()
        .lower()
        .replace("-", "_")
    )

    return normalized in VALID_SOUND_TYPES


def get_sound_config(sound):
    if not sound:
        return None

    normalized = (
        str(sound)
        .strip()
        .lower()
        .replace("-", "_")
    )

    return SOUND_TYPES.get(normalized)


# =========================================================
# CATEGORY HELPERS
# =========================================================

def is_notification_category(category):
    if not category:
        return False

    return (
        str(category).strip().lower()
        in VALID_NOTIFICATION_CATEGORIES
    )


def normalize_notification_category(category):
    if not category:
        return None

    category = (
        str(category)
        .strip()
        .lower()
        .replace("-", "_")
    )

    if category not in VALID_NOTIFICATION_CATEGORIES:
        logger.warning(
            "BIZTRACE NOTIFICATION: invalid delivery category=%s",
            category,
        )
        return None

    return category


# =========================================================
# COMPANY MEMBERSHIP HELPERS
# =========================================================

def user_has_active_company_membership(
    user_id,
    company_id,
):
    """
    Check whether the user belongs to the company through
    an active CompanyMembership.

    This avoids depending exclusively on User.company_id.
    """

    if not user_id or not company_id:
        return False

    membership = (
        CompanyMembership.query
        .filter(
            CompanyMembership.user_id == user_id,
            CompanyMembership.company_id == company_id,
            CompanyMembership.status == "active",
        )
        .first()
    )

    return membership is not None


# =========================================================
# BRANCH VALIDATION
# =========================================================

def get_notification_branch(company_id, branch_id):
    """
    Return a branch only when it belongs to the supplied company.

    None means company-wide notification.
    """

    if branch_id is None:
        return None

    if not company_id:
        return None

    return (
        Branch.query
        .filter(
            Branch.id == branch_id,
            Branch.company_id == company_id,
        )
        .first()
    )


def user_belongs_to_notification_branch(user_id, branch_id):
    if not user_id or not branch_id:
        return False

    membership = (
        BranchMembership.query
        .filter(
            BranchMembership.user_id == user_id,
            BranchMembership.branch_id == branch_id,
            BranchMembership.status == "active",
        )
        .first()
    )

    return membership is not None


# =========================================================
# NOTIFICATION ASSIGNMENT HELPERS
# =========================================================

def get_company_notification_users(
    company_id,
    notification_category=None,
    branch_id=None,
):
    """
    Return eligible company users.

    Company eligibility:
        Active CompanyMembership.

    Branch-specific notification:
        Active BranchMembership.

    Notification category:
        Enabled NotificationAssignment.

    User notification settings:
        User.is_active and User.notification_enabled.
    """

    if not company_id:
        return []

    query = (
        User.query
        .join(
            CompanyMembership,
            CompanyMembership.user_id == User.id,
        )
        .filter(
            CompanyMembership.company_id == company_id,
            CompanyMembership.status == "active",
            User.is_active.is_(True),
            User.notification_enabled.is_(True),
        )
    )

    # -----------------------------------------------------
    # BRANCH FILTER
    # -----------------------------------------------------

    if branch_id is not None:

        branch = get_notification_branch(
            company_id,
            branch_id,
        )

        if not branch:
            logger.warning(
                "BIZTRACE NOTIFICATION: "
                "invalid branch. company=%s branch=%s",
                company_id,
                branch_id,
            )
            return []

        query = (
            query
            .join(
                BranchMembership,
                BranchMembership.user_id == User.id,
            )
            .filter(
                BranchMembership.branch_id == branch_id,
                BranchMembership.status == "active",
            )
        )

    # -----------------------------------------------------
    # CATEGORY ASSIGNMENT
    # -----------------------------------------------------

    if notification_category:

        notification_category = (
            normalize_notification_category(
                notification_category
            )
        )

        if not notification_category:
            return []

        query = (
            query
            .join(
                NotificationAssignment,
                NotificationAssignment.user_id == User.id,
            )
            .filter(
                NotificationAssignment.company_id == company_id,
                NotificationAssignment.notification_category
                == notification_category,
                NotificationAssignment.enabled.is_(True),
            )
        )

    users = query.distinct().all()

    logger.info(
        "BIZTRACE NOTIFICATION: eligible users=%s "
        "company=%s category=%s branch=%s",
        len(users),
        company_id,
        notification_category,
        branch_id,
    )

    return users


def user_has_notification_assignment(
    user_id,
    company_id,
    notification_category,
):
    if not user_id or not company_id:
        return False

    notification_category = (
        normalize_notification_category(
            notification_category
        )
    )

    if not notification_category:
        return False

    assignment = (
        NotificationAssignment.query
        .filter(
            NotificationAssignment.company_id == company_id,
            NotificationAssignment.user_id == user_id,
            NotificationAssignment.notification_category
            == notification_category,
            NotificationAssignment.enabled.is_(True),
        )
        .first()
    )

    return assignment is not None


def get_user_notification_categories(
    user_id,
    company_id,
):
    if not user_id or not company_id:
        return []

    if not user_has_active_company_membership(
        user_id,
        company_id,
    ):
        return []

    assignments = (
        NotificationAssignment.query
        .filter(
            NotificationAssignment.company_id == company_id,
            NotificationAssignment.user_id == user_id,
            NotificationAssignment.enabled.is_(True),
        )
        .order_by(
            NotificationAssignment.notification_category.asc()
        )
        .all()
    )

    return [
        assignment.notification_category
        for assignment in assignments
        if assignment.notification_category
        in VALID_NOTIFICATION_CATEGORIES
    ]


# =========================================================
# CREATE NOTIFICATION RECIPIENTS
# =========================================================

def create_notification_recipients(
    notification,
    users=None,
):
    """
    Create NotificationRecipient records.

    Every recipient must:
        - Have an active CompanyMembership.
        - Be an active user.
        - Have notifications enabled.
        - Have the required category assignment.
        - Have active branch membership when applicable.
    """

    if notification is None:
        return 0

    notification_category = (
        normalize_notification_category(
            notification.category
        )
    )

    if not notification_category:
        logger.error(
            "BIZTRACE NOTIFICATION: invalid category=%s",
            notification.category,
        )
        return 0

    company_id = notification.company_id
    branch_id = notification.branch_id

    # -----------------------------------------------------
    # VALIDATE BRANCH
    # -----------------------------------------------------

    if branch_id is not None:

        branch = get_notification_branch(
            company_id,
            branch_id,
        )

        if not branch:
            logger.error(
                "BIZTRACE NOTIFICATION: "
                "branch does not belong to company. "
                "notification=%s company=%s branch=%s",
                notification.id,
                company_id,
                branch_id,
            )
            return 0

    # -----------------------------------------------------
    # GET ELIGIBLE USERS
    # -----------------------------------------------------

    if users is None:

        users = get_company_notification_users(
            company_id=company_id,
            notification_category=notification_category,
            branch_id=branch_id,
        )

    created_count = 0

    # -----------------------------------------------------
    # CREATE RECIPIENTS
    # -----------------------------------------------------

    for user in users:

        if user is None:
            continue

        # Active company membership
        if not user_has_active_company_membership(
            user.id,
            company_id,
        ):
            continue

        # Active user
        if not user.is_active:
            continue

        # Master notification switch
        if not user.notification_enabled:
            continue

        # Branch membership
        if branch_id is not None:

            if not user_belongs_to_notification_branch(
                user.id,
                branch_id,
            ):
                continue

        # Category assignment
        if not user_has_notification_assignment(
            user.id,
            company_id,
            notification_category,
        ):
            continue

        # Duplicate protection
        existing = (
            NotificationRecipient.query
            .filter(
                NotificationRecipient.notification_id
                == notification.id,
                NotificationRecipient.user_id == user.id,
            )
            .first()
        )

        if existing:
            continue

        recipient = NotificationRecipient(
            notification_id=notification.id,
            user_id=user.id,
            is_read=False,
        )

        db.session.add(recipient)
        created_count += 1

    logger.info(
        "BIZTRACE NOTIFICATION: "
        "created=%s notification=%s company=%s "
        "branch=%s category=%s",
        created_count,
        notification.id,
        company_id,
        branch_id,
        notification_category,
    )

    return created_count


# =========================================================
# CREATE NOTIFICATION
# =========================================================

def create_notification(
    company_id,
    title,
    message,
    category=None,
    user_id=None,
    priority=None,
    link=None,
    reference_type=None,
    reference_id=None,
    sound=None,
    send_browser=True,
    send_email=False,
    dedupe_key=None,
    commit=True,
    branch_id=None,
):
    """
    Create a notification.

    branch_id:
        Specific branch = notify eligible members of that branch.
        None = company-wide notification.

    CATEGORY controls DELIVERY.

    SOUND controls ONLY SOUND.

    user_id is retained as notification metadata.
    Actual recipients are determined by NotificationAssignment.
    """

    # -----------------------------------------------------
    # COMPANY
    # -----------------------------------------------------

    if not company_id:
        logger.warning(
            "BIZTRACE NOTIFICATION: "
            "notification attempted without company_id."
        )
        return None

    # -----------------------------------------------------
    # BRANCH VALIDATION
    # -----------------------------------------------------

    if branch_id is not None:

        branch = get_notification_branch(
            company_id,
            branch_id,
        )

        if not branch:
            logger.error(
                "BIZTRACE NOTIFICATION: "
                "invalid branch_id=%s for company_id=%s",
                branch_id,
                company_id,
            )
            return None

    # -----------------------------------------------------
    # CATEGORY
    # -----------------------------------------------------

    category = normalize_notification_category(category)

    if not category:
        logger.error(
            "BIZTRACE NOTIFICATION: "
            "invalid delivery category. title=%s",
            title,
        )
        return None

    config = NOTIFICATION_TYPES.get(category)

    if config is None:
        logger.error(
            "BIZTRACE NOTIFICATION: "
            "missing configuration for category=%s",
            category,
        )
        return None

    # -----------------------------------------------------
    # PRIORITY
    # -----------------------------------------------------

    if priority is None:
        priority = config["priority"]

    # -----------------------------------------------------
    # SOUND
    # -----------------------------------------------------

    if sound is not None:

        normalized_sound = normalize_sound(sound)

        if not is_sound_type(normalized_sound):
            logger.warning(
                "BIZTRACE NOTIFICATION: "
                "unknown sound=%s. No sound attached.",
                sound,
            )
            sound = None
        else:
            sound = normalized_sound

    else:
        sound = normalize_sound(config.get("sound"))

    # -----------------------------------------------------
    # DEDUPE
    # -----------------------------------------------------

    if dedupe_key:

        existing = (
            Notification.query
            .filter(
                Notification.dedupe_key == dedupe_key
            )
            .first()
        )

        if existing:
            logger.info(
                "BIZTRACE NOTIFICATION: "
                "duplicate prevented. existing=%s key=%s",
                existing.id,
                dedupe_key,
            )
            return existing

    # -----------------------------------------------------
    # CREATE
    # -----------------------------------------------------

    notification = Notification(
        company_id=company_id,
        branch_id=branch_id,
        user_id=user_id,
        title=title,
        message=message,
        category=category,
        priority=priority,
        sound=sound,
        reference_type=reference_type,
        reference_id=reference_id,
        link=link,
        dedupe_key=dedupe_key,
        is_read=False,
    )

    db.session.add(notification)
    db.session.flush()

    logger.info(
        "BIZTRACE NOTIFICATION: "
        "created id=%s category=%s sound=%s "
        "company=%s branch=%s",
        notification.id,
        notification.category,
        notification.sound,
        company_id,
        branch_id,
    )

    # -----------------------------------------------------
    # RECIPIENTS
    # -----------------------------------------------------

    recipient_count = create_notification_recipients(
        notification
    )

    logger.info(
        "BIZTRACE NOTIFICATION: "
        "notification=%s recipients=%s",
        notification.id,
        recipient_count,
    )

    # -----------------------------------------------------
    # COMMIT
    # -----------------------------------------------------

    if commit:
        db.session.commit()

    # -----------------------------------------------------
    # BROWSER PUSH
    # -----------------------------------------------------

    if send_browser and recipient_count > 0:

        try:
            send_browser_push(notification)

        except Exception:
            logger.exception(
                "BIZTRACE PUSH: failed notification=%s",
                notification.id,
            )

    # -----------------------------------------------------
    # EMAIL
    # -----------------------------------------------------

    if send_email and recipient_count > 0:

        try:
            send_email_notification(notification)

        except Exception:
            logger.exception(
                "BIZTRACE EMAIL: failed notification=%s",
                notification.id,
            )

    return notification


# =========================================================
# GET ACTUAL RECIPIENT IDS
# =========================================================

def get_notification_recipient_user_ids(notification):
    """
    NotificationRecipient is the source of truth for
    actual notification recipients.
    """

    if notification is None:
        return set()

    recipients = (
        NotificationRecipient.query
        .filter(
            NotificationRecipient.notification_id
            == notification.id,
        )
        .all()
    )

    return {
        recipient.user_id
        for recipient in recipients
    }


# =========================================================
# BROWSER PUSH
# =========================================================

def send_browser_push(notification):
    """
    Send Web Push only to actual notification recipients.

    Branch filtering has already happened when recipients
    were created.
    """

    logger.info(
        "BIZTRACE PUSH: starting notification=%s "
        "company=%s branch=%s category=%s sound=%s",
        notification.id,
        notification.company_id,
        notification.branch_id,
        notification.category,
        notification.sound,
    )

    try:
        from pywebpush import (
            webpush,
            WebPushException,
        )

    except ImportError:
        logger.error(
            "BIZTRACE PUSH: pywebpush is not installed."
        )
        return

    # -----------------------------------------------------
    # ACTUAL RECIPIENTS
    # -----------------------------------------------------

    recipient_user_ids = (
        get_notification_recipient_user_ids(notification)
    )

    if not recipient_user_ids:
        logger.info(
            "BIZTRACE PUSH: no recipients notification=%s",
            notification.id,
        )
        return

    # -----------------------------------------------------
    # SUBSCRIPTIONS
    # -----------------------------------------------------

    subscriptions = (
        PushSubscription.query
        .filter(
            PushSubscription.company_id == notification.company_id,
            PushSubscription.user_id.in_(recipient_user_ids),
        )
        .all()
    )

    if not subscriptions:
        logger.info(
            "BIZTRACE PUSH: no browser subscriptions "
            "notification=%s",
            notification.id,
        )
        return

    # -----------------------------------------------------
    # VAPID
    # -----------------------------------------------------

    vapid_private_key = current_app.config.get(
        "VAPID_PRIVATE_KEY"
    )

    vapid_subject = current_app.config.get(
        "VAPID_SUBJECT"
    )

    if not vapid_private_key:
        logger.error(
            "BIZTRACE PUSH: VAPID_PRIVATE_KEY is missing."
        )
        return

    if not vapid_subject:
        logger.error(
            "BIZTRACE PUSH: VAPID_SUBJECT is missing."
        )
        return

    # -----------------------------------------------------
    # PAYLOAD
    # -----------------------------------------------------

    payload = {
        "id": notification.id,
        "title": notification.title,
        "message": notification.message,
        "category": notification.category,
        "priority": notification.priority,
        "sound": normalize_sound(notification.sound),
        "sound_type": normalize_sound(notification.sound),
        "link": notification.link,
        "details_url": f"/notifications/{notification.id}",
        "branch_id": notification.branch_id,
        "created_at": (
            normalize_utc_datetime(
                notification.created_at
            ).isoformat()
            if notification.created_at
            else None
        ),
    }

    # -----------------------------------------------------
    # SEND
    # -----------------------------------------------------

    successful_sends = 0
    failed_sends = 0

    for subscription in subscriptions:

        subscription_info = {
            "endpoint": subscription.endpoint,
            "keys": {
                "p256dh": subscription.p256dh,
                "auth": subscription.auth,
            },
        }

        try:

            webpush(
                subscription_info,
                json.dumps(payload),
                vapid_private_key=vapid_private_key,
                vapid_claims={
                    "sub": vapid_subject,
                },
            )

            successful_sends += 1
            subscription.updated_at = utc_now()

        except WebPushException as exc:

            failed_sends += 1

            response = getattr(exc, "response", None)

            status_code = getattr(
                response,
                "status_code",
                None,
            )

            logger.error(
                "BIZTRACE PUSH: WebPushException "
                "subscription=%s user=%s status=%s error=%s",
                subscription.id,
                subscription.user_id,
                status_code,
                exc,
            )

            if status_code in {404, 410}:
                db.session.delete(subscription)

        except Exception as exc:

            failed_sends += 1

            logger.exception(
                "BIZTRACE PUSH: unexpected error "
                "subscription=%s user=%s: %s",
                subscription.id,
                subscription.user_id,
                exc,
            )

    # -----------------------------------------------------
    # STATUS
    # -----------------------------------------------------

    if successful_sends > 0:
        notification.browser_sent = True

    db.session.commit()

    logger.info(
        "BIZTRACE PUSH: completed notification=%s "
        "successful=%s failed=%s",
        notification.id,
        successful_sends,
        failed_sends,
    )


# =========================================================
# EMAIL - RESEND
# =========================================================

def send_email_notification(notification):
    """
    Send notification emails using Resend.

    Only actual NotificationRecipient users are considered.
    Branch filtering is inherited from recipient creation.
    """

    try:
        import resend

    except ImportError:
        logger.exception(
            "Resend SDK is not installed."
        )
        return

    # -----------------------------------------------------
    # RESEND CONFIGURATION
    # -----------------------------------------------------

    api_key = (
        current_app.config.get("RESEND_API_KEY")
        or os.getenv("RESEND_API_KEY")
    )

    sender_email = (
        current_app.config.get("RESEND_FROM_EMAIL")
        or os.getenv("RESEND_FROM_EMAIL")
    )

    if not api_key:
        logger.error(
            "RESEND ERROR: RESEND_API_KEY is missing."
        )
        return

    if not sender_email:
        logger.error(
            "RESEND ERROR: RESEND_FROM_EMAIL is missing."
        )
        return

    resend.api_key = api_key

    # -----------------------------------------------------
    # ACTUAL RECIPIENTS
    # -----------------------------------------------------

    users = (
        User.query
        .join(
            NotificationRecipient,
            NotificationRecipient.user_id == User.id,
        )
        .filter(
            NotificationRecipient.notification_id
            == notification.id,
            User.is_active.is_(True),
            User.email.isnot(None),
        )
        .distinct()
        .all()
    )

    sent_count = 0
    failed_count = 0

    # -----------------------------------------------------
    # SAFE EMAIL CONTENT
    # -----------------------------------------------------

    safe_title = html.escape(
        notification.title or "BizTrace IMS Notification"
    )

    safe_message = html.escape(
        notification.message or ""
    ).replace("\n", "<br>")

    notification_link = (
        notification.link
        or current_app.config.get("APP_URL")
        or "https://biztraceimsapp.online"
    )

    safe_link = html.escape(
        notification_link,
        quote=True,
    )

    # -----------------------------------------------------
    # EMAIL HTML
    # -----------------------------------------------------

    email_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="UTF-8">
        <meta name="viewport"
              content="width=device-width, initial-scale=1.0">
    </head>

    <body style="
        margin:0;
        padding:0;
        background:#f4f6fa;
        font-family:Arial,Helvetica,sans-serif;
    ">

        <div style="
            max-width:600px;
            margin:30px auto;
            background:#ffffff;
            border-radius:12px;
            overflow:hidden;
            border:1px solid #e5e7eb;
        ">

            <div style="
                background:#0a84ff;
                padding:25px;
                color:#ffffff;
            ">
                <h2 style="margin:0;">
                    BizTrace IMS
                </h2>

                <p style="
                    margin:8px 0 0;
                    font-size:13px;
                ">
                    Business Management Notification
                </p>
            </div>

            <div style="padding:30px;">

                <h2 style="
                    color:#1f2937;
                    font-size:21px;
                    margin-top:0;
                ">
                    {safe_title}
                </h2>

                <p style="
                    color:#4b5563;
                    font-size:15px;
                    line-height:1.7;
                ">
                    {safe_message}
                </p>

                <div style="margin-top:30px;">

                    <a href="{safe_link}"
                       style="
                           display:inline-block;
                           background:#0a84ff;
                           color:#ffffff;
                           padding:13px 22px;
                           text-decoration:none;
                           border-radius:7px;
                           font-weight:bold;
                       ">
                        Open BizTrace IMS
                    </a>

                </div>

            </div>

            <div style="
                padding:20px;
                background:#f9fafb;
                text-align:center;
                color:#9ca3af;
                font-size:12px;
            ">
                This is an automated notification from BizTrace IMS.
                <br>
                Please do not reply directly to this email.
            </div>

        </div>

    </body>
    </html>
    """

    # -----------------------------------------------------
    # PLAIN TEXT
    # -----------------------------------------------------

    email_text = (
        f"{notification.title}\n\n"
        f"{notification.message}\n\n"
        f"Open BizTrace IMS:\n"
        f"{notification_link}\n\n"
        f"BizTrace IMS"
    )

    # -----------------------------------------------------
    # SEND EMAILS
    # -----------------------------------------------------

    for user in users:

        if not user.email_notification_enabled:
            continue

        try:

            response = resend.Emails.send({
                "from": sender_email,
                "to": [user.email],
                "subject": notification.title,
                "html": email_html,
                "text": email_text,
            })

            if response:
                sent_count += 1

                logger.info(
                    "BIZTRACE RESEND: notification=%s "
                    "email=%s sent successfully.",
                    notification.id,
                    user.email,
                )

        except Exception:

            failed_count += 1

            logger.exception(
                "BIZTRACE RESEND: "
                "unable to send notification email to %s",
                user.email,
            )

    # -----------------------------------------------------
    # UPDATE EMAIL STATUS
    # -----------------------------------------------------

    if sent_count > 0:
        notification.email_sent = True

    db.session.commit()

    logger.info(
        "BIZTRACE RESEND SUMMARY: "
        "notification=%s sent=%s failed=%s total=%s",
        notification.id,
        sent_count,
        failed_count,
        len(users),
    )


# =========================================================
# SUCCESS
# =========================================================

def notify_success(
    company_id,
    title,
    message,
    notification_category,
    user_id=None,
    link=None,
    reference_type=None,
    reference_id=None,
    branch_id=None,
):
    return create_notification(
        company_id=company_id,
        branch_id=branch_id,
        user_id=user_id,
        title=title,
        message=message,
        category=notification_category,
        priority="normal",
        sound="success",
        link=link,
        reference_type=reference_type,
        reference_id=reference_id,
        send_browser=True,
        send_email=False,
    )


# =========================================================
# ERROR
# =========================================================

def notify_error(
    company_id,
    title,
    message,
    notification_category,
    user_id=None,
    link=None,
    reference_type=None,
    reference_id=None,
    branch_id=None,
):
    return create_notification(
        company_id=company_id,
        branch_id=branch_id,
        user_id=user_id,
        title=title,
        message=message,
        category=notification_category,
        priority="high",
        sound="error",
        link=link,
        reference_type=reference_type,
        reference_id=reference_id,
        send_browser=True,
        send_email=True,
    )


# =========================================================
# LOW STOCK
# =========================================================

def notify_low_stock(
    product,
    user_id=None,
    branch_id=None,
):
    """
    Create a low-stock notification.

    Branch-specific:
        Uses BranchStock.quantity and BranchStock.minimum_stock.

    Company-wide:
        Uses Product.quantity and Product.minimum_stock.
    """

    if not product:
        logger.warning(
            "BIZTRACE LOW STOCK: "
            "notify_low_stock called without product."
        )
        return None

    company_id = product.company_id

    # -----------------------------------------------------
    # STOCK SOURCE
    # -----------------------------------------------------

    if branch_id is not None:

        branch = get_notification_branch(
            company_id,
            branch_id,
        )

        if not branch:
            logger.warning(
                "BIZTRACE LOW STOCK: invalid branch=%s",
                branch_id,
            )
            return None

        branch_stock = (
            BranchStock.query
            .filter_by(
                branch_id=branch_id,
                product_id=product.id,
            )
            .first()
        )

        if not branch_stock:
            logger.warning(
                "BIZTRACE LOW STOCK: "
                "no BranchStock found for product=%s branch=%s",
                product.id,
                branch_id,
            )
            return None

        quantity = Decimal(
            str(branch_stock.quantity or 0)
        )

        reserved_quantity = Decimal(
            str(branch_stock.reserved_quantity or 0)
        )

        minimum_stock = Decimal(
            str(branch_stock.minimum_stock or 0)
        )

        available_quantity = max(
            quantity - reserved_quantity,
            Decimal("0"),
        )

        stock_location = branch.name

    else:

        quantity = Decimal(
            str(product.quantity or 0)
        )

        reserved_quantity = Decimal("0")

        minimum_stock = Decimal(
            str(product.minimum_stock or 0)
        )

        available_quantity = quantity

        stock_location = "Company-wide"

    # -----------------------------------------------------
    # LOW STOCK CHECK
    # -----------------------------------------------------

    if quantity > minimum_stock:
        return None

    # -----------------------------------------------------
    # COMPANY DAY
    # -----------------------------------------------------

    company_today = company_now().date()

    today_start, tomorrow_start = (
        company_day_boundaries(company_today)
    )

    # -----------------------------------------------------
    # DAILY DUPLICATE CHECK
    # -----------------------------------------------------

    existing_query = (
        Notification.query
        .filter(
            Notification.company_id == company_id,
            Notification.category == "inventory",
            Notification.reference_type == "Product",
            Notification.reference_id == product.id,
            Notification.created_at >= today_start,
            Notification.created_at < tomorrow_start,
        )
    )

    if branch_id is None:
        existing_query = existing_query.filter(
            Notification.branch_id.is_(None)
        )
    else:
        existing_query = existing_query.filter(
            Notification.branch_id == branch_id
        )

    existing = (
        existing_query
        .order_by(Notification.created_at.desc())
        .first()
    )

    if existing:
        return existing

    # -----------------------------------------------------
    # LINK
    # -----------------------------------------------------

    try:
        link = url_for(
            "products.view_product",
            product_id=product.id,
        )

    except Exception:
        link = None

        logger.exception(
            "BIZTRACE LOW STOCK: "
            "unable to create product URL."
        )

    # -----------------------------------------------------
    # MESSAGE
    # -----------------------------------------------------

    if branch_id is not None:

        message = (
            f"{product.name} is low on stock at "
            f"{stock_location}. "
            f"Physical quantity: {quantity:g}. "
            f"Reserved quantity: {reserved_quantity:g}. "
            f"Available quantity: {available_quantity:g}. "
            f"Minimum stock: {minimum_stock:g}."
        )

    else:

        message = (
            f"{product.name} is low on stock. "
            f"Current quantity: {quantity:g}. "
            f"Minimum stock: {minimum_stock:g}."
        )

    # -----------------------------------------------------
    # CREATE NOTIFICATION
    # -----------------------------------------------------

    notification = create_notification(
        company_id=company_id,
        branch_id=branch_id,
        user_id=user_id,
        title="Low Stock Warning",
        message=message,
        category="inventory",
        priority="high",
        sound="low-stock",
        reference_type="Product",
        reference_id=product.id,
        link=link,
        send_browser=True,
        send_email=True,
    )

    if notification:
        logger.warning(
            "BIZTRACE LOW STOCK: "
            "created notification=%s product=%s branch=%s",
            notification.id,
            product.id,
            branch_id,
        )

    return notification


# ============================================================
# FINANCIAL ALERTS
# ============================================================


def check_financial_alerts(
    company_id,
    start_datetime,
    end_datetime,
    user_id=None,
    branch_id=None,
):
    """
    Calculate financial performance for a company or individual branch.

    All database datetime comparisons use UTC boundaries.

    Calculates:
        - Sales
        - COGS
        - Expenses
        - Gross Profit
        - Net Profit
        - Gross Loss
        - Net Loss

    When branch_id is supplied, all calculations and notifications
    are branch-specific.
    """

    # -----------------------------------------------------
    # DEFAULT RESULT
    # -----------------------------------------------------

    zero_result = {
        "sales": Decimal("0.00"),
        "cogs": Decimal("0.00"),
        "expenses": Decimal("0.00"),
        "gross_profit": Decimal("0.00"),
        "net_profit": Decimal("0.00"),
        "gross_loss": Decimal("0.00"),
        "net_loss": Decimal("0.00"),
        "missing_cost_count": 0,
        "branch_id": branch_id,
    }

    # -----------------------------------------------------
    # VALIDATE COMPANY
    # -----------------------------------------------------

    if not company_id:
        logger.error(
            "BIZTRACE FINANCIAL ALERT: company_id is missing."
        )
        return zero_result

    # -----------------------------------------------------
    # VALIDATE BRANCH
    # -----------------------------------------------------

    branch = None

    if branch_id is not None:

        branch = Branch.query.filter_by(
            id=branch_id,
            company_id=company_id,
        ).first()

        if not branch:
            logger.error(
                "BIZTRACE FINANCIAL ALERT: invalid branch. "
                "company=%s branch=%s",
                company_id,
                branch_id,
            )
            return zero_result

    # -----------------------------------------------------
    # NORMALIZE UTC DATETIMES
    # -----------------------------------------------------

    start_datetime = normalize_utc_datetime(
        start_datetime
    )

    end_datetime = normalize_utc_datetime(
        end_datetime
    )

    # -----------------------------------------------------
    # VALIDATE PERIOD
    # -----------------------------------------------------

    if (
        start_datetime is None
        or end_datetime is None
        or end_datetime <= start_datetime
    ):
        logger.error(
            "BIZTRACE FINANCIAL ALERT: invalid financial period. "
            "company=%s branch=%s start=%s end=%s",
            company_id,
            branch_id,
            start_datetime,
            end_datetime,
        )
        return zero_result

    # -----------------------------------------------------
    # COMPANY LOCAL DATE RANGE
    # -----------------------------------------------------

    start_date, end_date = get_company_period_dates(
        start_datetime,
        end_datetime,
    )

    if start_date is None or end_date is None:
        logger.error(
            "BIZTRACE FINANCIAL ALERT: "
            "unable to calculate company date range."
        )
        return zero_result

    logger.info(
        "BIZTRACE FINANCIAL ALERT: checking "
        "company=%s branch=%s "
        "local_period=%s to %s "
        "utc_period=%s to %s",
        company_id,
        branch_id,
        start_date,
        end_date,
        start_datetime,
        end_datetime,
    )

    # IMPORTANT:
    # Use start_datetime and end_datetime for database filtering.
    #
    # The end boundary is EXCLUSIVE.
    #
    # Example:
    # Lagos 07/12/2026:
    # UTC start = 2026-12-06 23:00:00
    # UTC end   = 2026-12-07 23:00:00

    # -----------------------------------------------------
    # SALES
    # -----------------------------------------------------

    sales_query = (
        db.session.query(
            func.coalesce(
                func.sum(Sale.total),
                0,
            )
        )
        .filter(
            Sale.company_id == company_id,
            Sale.sale_date >= start_datetime,
            Sale.sale_date < end_datetime,
        )
    )

    if branch_id is not None:
        sales_query = sales_query.filter(
            Sale.branch_id == branch_id
        )

    sales = sales_query.scalar() or 0

    # -----------------------------------------------------
    # COST OF GOODS SOLD
    # -----------------------------------------------------

    cogs_query = (
        db.session.query(
            func.coalesce(
                func.sum(
                    SaleItem.quantity
                    * func.coalesce(
                        SaleItem.unit_cost,
                        Product.purchase_price,
                    )
                ),
                0,
            )
        )
        .join(
            Sale,
            Sale.id == SaleItem.sale_id,
        )
        .outerjoin(
            Product,
            Product.id == SaleItem.product_id,
        )
        .filter(
            Sale.company_id == company_id,
            Sale.sale_date >= start_datetime,
            Sale.sale_date < end_datetime,
            SaleItem.item_type == "product",
            or_(
                SaleItem.unit_cost.isnot(None),
                Product.purchase_price.isnot(None),
            ),
        )
    )

    if branch_id is not None:
        cogs_query = cogs_query.filter(
            Sale.branch_id == branch_id
        )

    cogs = cogs_query.scalar() or 0

    # -----------------------------------------------------
    # MISSING PRODUCT COST CHECK
    # -----------------------------------------------------

    missing_cost_query = (
        db.session.query(
            func.count(SaleItem.id)
        )
        .join(
            Sale,
            Sale.id == SaleItem.sale_id,
        )
        .outerjoin(
            Product,
            Product.id == SaleItem.product_id,
        )
        .filter(
            Sale.company_id == company_id,
            Sale.sale_date >= start_datetime,
            Sale.sale_date < end_datetime,
            SaleItem.item_type == "product",
            SaleItem.unit_cost.is_(None),
            Product.purchase_price.is_(None),
        )
    )

    if branch_id is not None:
        missing_cost_query = missing_cost_query.filter(
            Sale.branch_id == branch_id
        )

    missing_cost_count = missing_cost_query.scalar() or 0

    if missing_cost_count:
        logger.warning(
            "BIZTRACE FINANCIAL ALERT: "
            "%s product SaleItems have no unit_cost "
            "or Product.purchase_price. "
            "company=%s branch=%s",
            missing_cost_count,
            company_id,
            branch_id,
        )

    # -----------------------------------------------------
    # EXPENSES
    # -----------------------------------------------------

    expenses_query = (
        db.session.query(
            func.coalesce(
                func.sum(Expense.amount),
                0,
            )
        )
        .filter(
            Expense.company_id == company_id,
            Expense.expense_date >= start_datetime,
            Expense.expense_date < end_datetime,
        )
    )

    if branch_id is not None:
        expenses_query = expenses_query.filter(
            Expense.branch_id == branch_id
        )

    expenses = expenses_query.scalar() or 0

    # -----------------------------------------------------
    # DECIMAL CONVERSION
    # -----------------------------------------------------

    sales = Decimal(str(sales))
    cogs = Decimal(str(cogs))
    expenses = Decimal(str(expenses))

    # -----------------------------------------------------
    # PROFIT CALCULATIONS
    # -----------------------------------------------------

    gross_profit = sales - cogs

    net_profit = gross_profit - expenses

    # -----------------------------------------------------
    # LOSS CALCULATIONS
    # -----------------------------------------------------

    gross_loss = (
        abs(gross_profit)
        if gross_profit < 0
        else Decimal("0.00")
    )

    net_loss = (
        abs(net_profit)
        if net_profit < 0
        else Decimal("0.00")
    )

    # -----------------------------------------------------
    # FINANCIAL DEBUG LOG
    # -----------------------------------------------------

    logger.warning(
        "BIZTRACE FINANCIAL ALERT DEBUG: "
        "company=%s branch=%s "
        "sales=%s cogs=%s expenses=%s "
        "gross_profit=%s net_profit=%s "
        "gross_loss=%s net_loss=%s "
        "period=%s to %s",
        company_id,
        branch_id,
        sales,
        cogs,
        expenses,
        gross_profit,
        net_profit,
        gross_loss,
        net_loss,
        start_date,
        end_date,
    )

    # -----------------------------------------------------
    # GROSS LOSS NOTIFICATION
    # -----------------------------------------------------

    create_loss_notification(
        company_id=company_id,
        branch_id=branch_id,
        user_id=user_id,
        loss_type="gross_loss",
        title="Gross Loss",
        amount=gross_loss,
        start_datetime=start_datetime,
        end_datetime=end_datetime,
    )

    # -----------------------------------------------------
    # NET LOSS NOTIFICATION
    # -----------------------------------------------------

    create_loss_notification(
        company_id=company_id,
        branch_id=branch_id,
        user_id=user_id,
        loss_type="net_loss",
        title="Net Loss",
        amount=net_loss,
        start_datetime=start_datetime,
        end_datetime=end_datetime,
    )

    # -----------------------------------------------------
    # RESULT
    # -----------------------------------------------------

    return {
        "sales": sales,
        "cogs": cogs,
        "expenses": expenses,
        "gross_profit": gross_profit,
        "net_profit": net_profit,
        "gross_loss": gross_loss,
        "net_loss": net_loss,
        "missing_cost_count": missing_cost_count,
        "start_date": start_date,
        "end_date": end_date,
        "branch_id": branch_id,
    }


# ============================================================
# LOSS NOTIFICATION
# ============================================================

def create_loss_notification(
    company_id,
    user_id,
    loss_type,
    title,
    amount,
    start_datetime,
    end_datetime,
    branch_id=None,
):
    """
    Create financial loss notifications only when the loss
    amount changes.

    Supports:
        - New loss
        - Increased loss
        - Reduced loss
        - Loss recovery
        - A new loss after a previous recovery

    Supports both company-wide and branch-specific alerts.

    Delivery:
        Financial category assignment.

    Sound:
        gross-loss or net-loss.
    """

    # -----------------------------------------------------
    # VALIDATE COMPANY
    # -----------------------------------------------------

    if not company_id:
        return None

    # -----------------------------------------------------
    # VALIDATE BRANCH
    # -----------------------------------------------------

    branch = None

    if branch_id is not None:

        branch = Branch.query.filter_by(
            id=branch_id,
            company_id=company_id,
        ).first()

        if not branch:
            logger.error(
                "BIZTRACE FINANCIAL ALERT: "
                "invalid notification branch. "
                "company=%s branch=%s",
                company_id,
                branch_id,
            )

            return None

    # -----------------------------------------------------
    # NORMALIZE DATES
    # -----------------------------------------------------

    start_datetime = normalize_utc_datetime(
        start_datetime
    )

    end_datetime = normalize_utc_datetime(
        end_datetime
    )

    if (
        start_datetime is None
        or end_datetime is None
        or end_datetime <= start_datetime
    ):
        return None

    company_start = to_company_datetime(
        start_datetime
    )

    company_end = to_company_datetime(
        end_datetime
    )

    if company_start is None or company_end is None:
        return None

    start_date = company_start.date()

    end_date = (
        company_end - timedelta(microseconds=1)
    ).date()

    period_key = f"{start_date}_{end_date}"

    display_period = (
        f"{start_date} to {end_date}"
    )

    # -----------------------------------------------------
    # BRANCH LABEL
    # -----------------------------------------------------

    if branch is not None:
        business_label = (
            f"Branch {branch.name}"
        )
    else:
        business_label = "Your business"

    # -----------------------------------------------------
    # LOSS TYPE
    # -----------------------------------------------------

    loss_type = (
        str(loss_type)
        .strip()
        .lower()
        .replace("-", "_")
    )

    if loss_type not in {
        "gross_loss",
        "net_loss",
    }:

        logger.error(
            "BIZTRACE FINANCIAL ALERT: invalid loss type=%s",
            loss_type,
        )

        return None

    sound = (
        "gross-loss"
        if loss_type == "gross_loss"
        else "net-loss"
    )

    loss_label = (
        "gross"
        if loss_type == "gross_loss"
        else "net"
    )

    # -----------------------------------------------------
    # NORMALIZE AMOUNT
    # -----------------------------------------------------

    try:

        current_loss = Decimal(
            str(amount or 0)
        ).quantize(
            Decimal("0.01")
        )

    except (
        InvalidOperation,
        ValueError,
        TypeError,
    ):

        logger.exception(
            "BIZTRACE FINANCIAL ALERT: "
            "invalid loss amount company=%s branch=%s type=%s",
            company_id,
            branch_id,
            loss_type,
        )

        return None

    if current_loss < 0:
        current_loss = abs(current_loss)

    # -----------------------------------------------------
    # TRACKING PREFIX
    # -----------------------------------------------------
    #
    # Company-wide and branch-specific notifications
    # must have separate tracking keys.
    #
    # -----------------------------------------------------

    branch_key = (
        str(branch_id)
        if branch_id is not None
        else "company"
    )

    tracking_prefix = (
        f"financial:v3:"
        f"{company_id}:"
        f"{branch_key}:"
        f"{loss_type}:"
        f"{period_key}:"
    )

    # -----------------------------------------------------
    # GET PREVIOUS NOTIFICATION
    # -----------------------------------------------------

    previous_notification_query = (
        Notification.query
        .filter(
            Notification.company_id == company_id,
            Notification.category == "financial",
            Notification.dedupe_key.startswith(
                tracking_prefix,
                autoescape=True,
            ),
        )
    )

    if branch_id is not None:

        previous_notification_query = (
            previous_notification_query.filter(
                Notification.branch_id == branch_id
            )
        )

    else:

        previous_notification_query = (
            previous_notification_query.filter(
                Notification.branch_id.is_(None)
            )
        )

    previous_notification = (
        previous_notification_query
        .order_by(
            Notification.created_at.desc(),
            Notification.id.desc(),
        )
        .first()
    )

    previous_loss = None

    if previous_notification:

        try:

            previous_amount_text = (
                previous_notification.dedupe_key[
                    len(tracking_prefix):
                ]
                .split(":")[-1]
            )

            previous_loss = Decimal(
                previous_amount_text
            )

        except (
            ValueError,
            TypeError,
            InvalidOperation,
            AttributeError,
        ):

            previous_loss = None

    # -----------------------------------------------------
    # NO PREVIOUS LOSS
    # -----------------------------------------------------

    if previous_loss is None:

        if current_loss <= 0:
            return None

        notification_title = (
            "Gross Loss Detected"
            if loss_type == "gross_loss"
            else "Net Loss Detected"
        )

        message = (
            f"{business_label} recorded a "
            f"{loss_label} loss of "
            f"{format_currency(current_loss)} "
            f"for {display_period}."
        )

        if loss_type == "gross_loss":

            message += (
                " Your cost of goods sold exceeded "
                "your total sales during this reporting period."
            )

        else:

            message += (
                " Your total expenses exceeded "
                "your gross profit during this reporting period."
            )

    # -----------------------------------------------------
    # NO CHANGE
    # -----------------------------------------------------

    elif current_loss == previous_loss:

        return None

    # -----------------------------------------------------
    # LOSS RECOVERED
    # -----------------------------------------------------

    elif (
        current_loss == 0
        and previous_loss > 0
    ):

        notification_title = (
            "Gross Loss Recovered"
            if loss_type == "gross_loss"
            else "Net Loss Recovered"
        )

        message = (
            f"{business_label} has recovered from its "
            f"{loss_label} loss for {display_period}. "
            f"The previous loss of "
            f"{format_currency(previous_loss)} "
            f"has been eliminated."
        )

    # -----------------------------------------------------
    # LOSS INCREASED
    # -----------------------------------------------------

    elif current_loss > previous_loss:

        notification_title = (
            "Gross Loss Increased"
            if loss_type == "gross_loss"
            else "Net Loss Increased"
        )

        message = (
            f"{business_label}'s {loss_label} loss increased "
            f"from {format_currency(previous_loss)} "
            f"to {format_currency(current_loss)} "
            f"for {display_period}."
        )

    # -----------------------------------------------------
    # LOSS REDUCED
    # -----------------------------------------------------

    else:

        notification_title = (
            "Gross Loss Reduced"
            if loss_type == "gross_loss"
            else "Net Loss Reduced"
        )

        message = (
            f"{business_label}'s {loss_label} loss reduced "
            f"from {format_currency(previous_loss)} "
            f"to {format_currency(current_loss)} "
            f"for {display_period}."
        )

    # -----------------------------------------------------
    # UNIQUE TRANSITION KEY
    # -----------------------------------------------------
    #
    # Include the previous notification ID so a repeated
    # loss after recovery can generate a new notification.
    #
    # -----------------------------------------------------

    previous_notification_id = (
        previous_notification.id
        if previous_notification
        else "initial"
    )

    dedupe_key = (
        tracking_prefix
        + f"{previous_notification_id}:"
        + format(current_loss, ".2f")
    )

    # -----------------------------------------------------
    # CREATE NOTIFICATION
    # -----------------------------------------------------

    notification = create_notification(
        company_id=company_id,
        branch_id=branch_id,
        user_id=user_id,
        title=notification_title,
        message=message,
        category="financial",
        priority="critical",
        sound=sound,
        reference_type="FinancialPeriod",
        reference_id=None,
        link=None,
        dedupe_key=dedupe_key,
        send_browser=True,
        send_email=True,
    )

    # -----------------------------------------------------
    # LOG RESULT
    # -----------------------------------------------------

    if notification:

        recipient_count = (
            NotificationRecipient.query
            .filter_by(
                notification_id=notification.id
            )
            .count()
        )

        logger.warning(
            "BIZTRACE FINANCIAL ALERT: "
            "notification=%s type=%s "
            "company=%s branch=%s "
            "previous_loss=%s current_loss=%s "
            "period=%s recipients=%s",
            notification.id,
            loss_type,
            company_id,
            branch_id,
            previous_loss,
            current_loss,
            period_key,
            recipient_count,
        )

    else:

        logger.error(
            "BIZTRACE FINANCIAL ALERT: "
            "notification creation returned None. "
            "company=%s branch=%s type=%s amount=%s",
            company_id,
            branch_id,
            loss_type,
            current_loss,
        )

    return notification