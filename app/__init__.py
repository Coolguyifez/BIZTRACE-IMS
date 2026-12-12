import hmac
import os
from flask import (
    Flask,
    redirect,
    url_for,
    flash,
    send_from_directory,
    render_template,
    request,
    g,
    session,
    abort,
    jsonify,
)

from sqlalchemy import event
from sqlalchemy.engine import Engine

from .attendance.tasks import (
    process_attendance_monitoring,
)
import time

from flask_login import current_user, logout_user

from config import Config

from .extensions import (
    db,
    migrate,
    login_manager,
    csrf,
    mail,
)

import click

from .models import (
    User,
    Company,
    SystemSetting,
    Subscription,
    CompanyMembership,
    Branch,
)

from .utils.company_settings import (
    format_currency,
    format_company_date,
    format_company_time,
    format_company_datetime,
    get_currency_code,
    get_currency_symbol,
    get_decimal_places,
    get_currency_position,
    get_date_format,
    get_time_format,
    get_company_timezone_name,
    company_now,
)

from .extensions import csrf


def create_app(config_class=Config):

    app = Flask(__name__)

    # ============================================================
    # LOAD CONFIGURATION
    # ============================================================

    app.config.from_object(config_class)


    # ============================================================
    # AUTOMATIC SUBSCRIPTION LIFECYCLE SETTINGS
    # ============================================================
    #
    # The subscription lifecycle is checked at most once every
    # hour by the running web application.
    #
    # 600 seconds = 10 min.
    #
    # The timestamp is kept in application memory so that the
    # lifecycle checker does not run on every request.
    #
    # ============================================================

    app.config["SUBSCRIPTION_LIFECYCLE_INTERVAL"] = 600

    app.config[
        "SUBSCRIPTION_LIFECYCLE_LAST_RUN"
    ] = 0.0

    # ============================================================
    # DATABASE DEBUG
    # ============================================================

    database_uri = app.config.get(
        "SQLALCHEMY_DATABASE_URI",
        ""
    )

    if database_uri.startswith("sqlite"):
        print(
            "DATABASE: SQLite (Local Development)"
        )

    elif database_uri.startswith("postgresql"):
        print(
            "DATABASE: PostgreSQL"
        )

    else:
        print(
            "DATABASE:",
            database_uri.split("://")[0]
            if "://" in database_uri
            else "Unknown"
        )

    # ============================================================
    # JINJA GLOBALS
    # ============================================================

    app.jinja_env.globals.update(
        format_currency=format_currency,
        format_company_date=format_company_date,
        format_company_time=format_company_time,
        format_company_datetime=format_company_datetime,

        get_currency_code=get_currency_code,
        get_currency_symbol=get_currency_symbol,
        get_decimal_places=get_decimal_places,
        get_currency_position=get_currency_position,

        get_date_format=get_date_format,
        get_time_format=get_time_format,
        get_company_timezone_name=get_company_timezone_name,

        company_now=company_now,
    )

    # ============================================================
    # INITIALIZE EXTENSIONS
    # ============================================================

    db.init_app(app)

    # ============================================================
    # SQLITE DATABASE CONCURRENCY CONFIGURATION
    # ============================================================

    database_uri = app.config.get(
        "SQLALCHEMY_DATABASE_URI",
        ""
    )

    if database_uri.startswith("sqlite"):

        @event.listens_for(Engine, "connect")
        def configure_sqlite_connection(
                dbapi_connection,
                connection_record,
        ):

            if (
                    dbapi_connection.__class__.__module__
                    != "sqlite3"
            ):
                return

            cursor = dbapi_connection.cursor()

            try:
                # Wait up to 30 seconds for database locks.
                cursor.execute(
                    "PRAGMA busy_timeout=30000"
                )

                # Reduce synchronization overhead.
                cursor.execute(
                    "PRAGMA synchronous=NORMAL"
                )

            finally:
                cursor.close()

    migrate.init_app(app, db)
    login_manager.init_app(app)
    mail.init_app(app)
    csrf.init_app(app)

    # ============================================================
    # LOGIN MANAGER SETTINGS
    # ============================================================

    login_manager.login_view = "auth.login"

    login_manager.login_message = (
        "Please log in to access this page."
    )

    login_manager.login_message_category = "info"

    # ============================================================
    # REGISTER BLUEPRINTS
    # ============================================================

    from .auth.routes import auth_bp
    from .dashboard.routes import dashboard_bp
    from .products.routes import products_bp
    from .inventory.routes import inventory_bp
    from .sales.routes import sales_bp
    from .purchases.routes import purchases_bp
    from .expenses.routes import expenses_bp
    from .payments.routes import payments_bp
    from .receivables.routes import receivables_bp
    from .payables.routes import payables_bp
    from .system_admin.routes import system_admin_bp
    from .subscription import subscription_bp
    from app.company_admin import company_admin_bp
    from app.reports import reports_bp
    from .main import main_bp
    from app.notifications import notifications_bp
    from app.settings import settings_bp
    from app.support import support_bp
    from app.search import search_bp
    from app.services import services_bp
    from app.production import production_bp
    from .storefront import (
        storefront_bp,
        storefront_admin_bp,
        storefront_payment_bp
    )
    from .attendance import attendance_bp


    # ============================================================
    # REGISTER BLUEPRINTS
    # ============================================================

    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(products_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(sales_bp)
    app.register_blueprint(purchases_bp)
    app.register_blueprint(expenses_bp)
    app.register_blueprint(payments_bp)
    app.register_blueprint(receivables_bp)
    app.register_blueprint(payables_bp)
    app.register_blueprint(system_admin_bp)
    app.register_blueprint(subscription_bp)
    app.register_blueprint(company_admin_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(notifications_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(support_bp)
    app.register_blueprint(search_bp)
    app.register_blueprint(services_bp)
    app.register_blueprint(production_bp)
    app.register_blueprint(storefront_bp)
    app.register_blueprint(storefront_admin_bp)
    app.register_blueprint(storefront_payment_bp)
    app.register_blueprint(attendance_bp)
    # ============================================================
    # STOREFRONT PAYSTACK WEBHOOK CSRF EXEMPTION
    # ============================================================

    csrf.exempt(
        app.view_functions["storefront_payment.webhook"]
    )

    # ============================================================
    # ATTENDANCE MONITORING SCHEDULER
    # ============================================================

    @app.route(
        "/internal/attendance/monitor",
        methods=["POST"],
        endpoint="attendance_monitor_scheduler",
    )
    @csrf.exempt
    def attendance_monitor_scheduler():

        expected_token = (
            app.config.get("ATTENDANCE_SCHEDULER_TOKEN")
            or os.environ.get("ATTENDANCE_SCHEDULER_TOKEN")
            or ""
        )

        provided_token = request.headers.get(
            "X-Attendance-Scheduler-Token",
            "",
        )

        # --------------------------------------------------------
        # AUTHENTICATE SCHEDULER
        # --------------------------------------------------------

        if (
            not expected_token
            or not provided_token
            or not hmac.compare_digest(
                provided_token,
                expected_token,
            )
        ):
            return jsonify({
                "success": False,
                "message": "Unauthorized scheduler request.",
            }), 401

        # --------------------------------------------------------
        # PROCESS ATTENDANCE
        # --------------------------------------------------------

        try:

            results = process_attendance_monitoring()

            if results.get("errors", 0) > 0:

                app.logger.error(
                    "Attendance scheduler completed with errors: %s",
                    results,
                )

                return jsonify({
                    "success": False,
                    "message": "Attendance monitoring completed with errors.",
                    "results": results,
                }), 500

            app.logger.info(
                "External attendance scheduler completed: %s",
                results,
            )

            return jsonify({
                "success": True,
                "message": "Attendance monitoring completed.",
                "results": results,
            }), 200

        except Exception:

            db.session.rollback()

            app.logger.exception(
                "External attendance scheduler failed."
            )

            return jsonify({
                "success": False,
                "message": "Attendance monitoring failed.",
            }), 500

    # ============================================================
    # OFFLINE PAGE
    # ============================================================

    @app.route("/offline")
    def offline():

        return render_template(
            "offline.html"
        )

    # ============================================================
    # SERVICE WORKER
    # ============================================================

    @app.route("/service-worker.js")
    def service_worker():

        response = send_from_directory(
            app.static_folder,
            "service-worker.js",
            mimetype="application/javascript"
        )

        # Allow the worker to control the entire application.
        response.headers[
            "Service-Worker-Allowed"
        ] = "/"

        # Always allow the browser to check for a new worker.
        response.headers[
            "Cache-Control"
        ] = "no-cache, no-store, must-revalidate"

        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"

        return response

    # ============================================================
    # MAINTENANCE PAGE
    # ============================================================

    @app.route("/maintenance")
    def maintenance():

        settings = SystemSetting.query.first()

        message = (
            settings.maintenance_message
            if settings
            and settings.maintenance_message
            else (
                "The system is currently undergoing maintenance. "
                "Please try again later."
            )
        )

        return render_template(
            "system/maintenance.html",
            maintenance_message=message
        )

    # ============================================================
    # CREATE SYSTEM ADMIN CLI
    # ============================================================

    @app.cli.command("create-system-admin")
    def create_system_admin():
        """
        Create the first BizTrace IMS System Administrator.
        """

        from getpass import getpass

        existing_admin = User.query.filter_by(
            role="System Administrator"
        ).first()

        if existing_admin:

            click.echo(
                "A System Administrator already exists."
            )

            return

        click.echo("")

        click.echo(
            "=== BizTrace IMS System Administrator Setup ==="
        )

        click.echo("")

        username = click.prompt(
            "Username",
            type=str
        ).strip()

        email = click.prompt(
            "Email",
            type=str
        ).strip().lower()

        password = getpass(
            "Password: "
        )

        confirm_password = getpass(
            "Confirm password: "
        )

        # --------------------------------------------------------
        # VALIDATE USERNAME
        # --------------------------------------------------------

        if not username:

            click.echo(
                "Username cannot be empty."
            )

            return

        # --------------------------------------------------------
        # VALIDATE EMAIL
        # --------------------------------------------------------

        if not email:

            click.echo(
                "Email cannot be empty."
            )

            return

        # --------------------------------------------------------
        # VALIDATE PASSWORD
        # --------------------------------------------------------

        if not password:

            click.echo(
                "Password cannot be empty."
            )

            return

        if password != confirm_password:

            click.echo(
                "Passwords do not match."
            )

            return

        # --------------------------------------------------------
        # CHECK EXISTING EMAIL
        # --------------------------------------------------------

        existing_email = User.query.filter_by(
            email=email
        ).first()

        if existing_email:

            click.echo(
                "A user with this email already exists."
            )

            return

        # --------------------------------------------------------
        # CREATE SYSTEM ADMIN
        # --------------------------------------------------------

        admin = User(
            company_id=None,
            username=username,
            email=email,
            role="System Administrator",
            is_active=True
        )

        admin.set_password(password)

        db.session.add(admin)

        db.session.commit()

        click.echo("")

        click.echo(
            "System Administrator created successfully."
        )

        click.echo(
            f"Username: {username}"
        )

        click.echo(
            f"Email: {email}"
        )

        click.echo("")

    # ============================================================
    # RBAC SYNCHRONIZATION CLI
    # ============================================================

    @app.cli.command("rbac-sync")
    def rbac_sync_command():
        """
        Seed and synchronize BizTrace IMS RBAC permissions and roles.
        """

        from .rbac import seed_all_rbac

        click.echo("")

        click.echo(
            "=============================================="
        )

        click.echo(
            "      BizTrace IMS RBAC Synchronization"
        )

        click.echo(
            "=============================================="
        )

        click.echo("")

        try:

            result = seed_all_rbac()

            click.echo("")

            click.echo(
                "RBAC synchronization completed successfully."
            )

            click.echo("")

            if isinstance(result, dict):

                for key, value in result.items():

                    click.echo(
                        f"{key}: {value}"
                    )

            click.echo("")

            click.echo(
                "=============================================="
            )

            click.echo(
                "              RBAC COMPLETE"
            )

            click.echo(
                "=============================================="
            )

            click.echo("")

        except Exception as e:

            click.echo("")

            click.echo(
                "=============================================="
            )

            click.echo(
                "          RBAC SYNCHRONIZATION FAILED"
            )

            click.echo(
                "=============================================="
            )

            click.echo("")

            click.echo(
                f"Error: {e}"
            )

            click.echo("")

            db.session.rollback()

            raise

    # ============================================================
    # ATTENDANCE MONITORING CLI
    # ============================================================

    @click.group(name="attendance")
    def attendance_cli():
        """BizTrace IMS attendance monitoring commands."""
        pass

    @attendance_cli.command("process")
    def attendance_process_command():
        """
        Process attendance records and identify attendance exceptions.
        """

        from .attendance.tasks import (
            process_attendance_monitoring,
        )

        click.echo("")
        click.echo("=== BizTrace IMS Attendance Monitoring ===")
        click.echo("")

        try:
            results = process_attendance_monitoring()

            click.echo("Attendance monitoring completed.")
            click.echo("")

            for key, value in results.items():
                click.echo(f"{key.replace('_', ' ').title()}: {value}")

            click.echo("")

        except Exception as exc:
            db.session.rollback()

            app.logger.exception(
                "Attendance monitoring command failed."
            )

            raise click.ClickException(str(exc))

    app.cli.add_command(attendance_cli)


    # ============================================================
    # GLOBAL REQUEST ACCESS CONTROL
    # ============================================================

    @app.before_request
    def enforce_company_access():

        # ========================================================
        # SECURE INTERNAL ATTENDANCE SCHEDULER
        # ========================================================

        if request.endpoint == "attendance_monitor_scheduler":
            return None

        # ========================================================
        # PUBLIC / SPECIAL ROUTES
        # ========================================================

        if request.path == "/service-worker.js":
            return None

        if request.endpoint == "offline":
            return None

        if request.endpoint == "maintenance":
            return None

        # ========================================================
        # PUBLIC STOREFRONT ROUTES
        # ========================================================

        if (
                request.endpoint
                and request.endpoint.startswith("storefront.")
        ):
            return None

        # ========================================================
        # AUTOMATIC SUBSCRIPTION LIFECYCLE CHECK
        # ========================================================

        now_timestamp = time.time()

        last_run = app.config.get(
            "SUBSCRIPTION_LIFECYCLE_LAST_RUN",
            0.0,
        )

        lifecycle_interval = app.config.get(
            "SUBSCRIPTION_LIFECYCLE_INTERVAL",
            600,
        )

        if (
                now_timestamp - last_run
                >= lifecycle_interval
        ):

            try:

                from app.subscription.routes import (
                    run_subscription_lifecycle
                )

                results = run_subscription_lifecycle()

                app.config[
                    "SUBSCRIPTION_LIFECYCLE_LAST_RUN"
                ] = now_timestamp

                app.logger.info(
                    "Automatic subscription lifecycle check "
                    "completed. Checked=%s, Activated=%s, "
                    "Deactivated=%s, Maintenance=%s, "
                    "TakedownDue=%s, Errors=%s",
                    results.get("checked", 0),
                    results.get("activated", 0),
                    results.get("deactivated", 0),
                    results.get("maintenance", 0),
                    results.get("takedown_due", 0),
                    results.get("errors", 0),
                )

            except Exception:

                db.session.rollback()

                app.logger.exception(
                    "Automatic subscription lifecycle check failed."
                )

        # ========================================================
        # SUBSCRIPTION / PAYMENT ROUTES
        # ========================================================

        if (
                request.endpoint
                and request.endpoint.startswith("subscription.")
        ):
            return None

        # ========================================================
        # PUBLIC AUTHENTICATION ROUTES
        # ========================================================

        public_endpoints = {
            "auth.login",
            "auth.register",
            "auth.logout",
            "auth.verify_email",
            "auth.resend_verification",
            "auth.forgot_password",
            "auth.reset_password",
            "auth.terms",
            "auth.privacy",
        }

        if request.endpoint in public_endpoints:
            return None

        # ========================================================
        # NOT AUTHENTICATED
        # ========================================================

        if not current_user.is_authenticated:
            return None

        # ========================================================
        # USER ACTIVE CHECK
        # ========================================================

        if not current_user.is_active:
            logout_user()

            session.pop("active_company_id", None)
            session.pop("active_branch_id", None)

            flash(
                "Your account has been deactivated.",
                "danger",
            )

            return redirect(
                url_for("auth.login")
            )

        # ========================================================
        # SYSTEM ADMINISTRATOR
        # ========================================================

        if current_user.is_system_admin:
            g.current_company = None
            g.current_branch = None

            return None

        # ========================================================
        # COMPANY SELECTION ROUTE
        # ========================================================
        #
        # A logged-in user must be able to access the company
        # selector before an active company has been selected.
        #
        # The selector route itself must validate the user's
        # CompanyMembership before accepting a company selection.
        # ========================================================

        if request.endpoint == "auth.select_company":
            g.current_company = None
            g.current_branch = None

            return None

        # ========================================================
        # LOAD COMPANY MEMBERSHIP MODEL
        # ========================================================

        from .models import CompanyMembership

        # ========================================================
        # FIND ACTIVE COMPANY MEMBERSHIPS
        # ========================================================

        memberships = (
            CompanyMembership.query
            .filter_by(
                user_id=current_user.id,
                status="active",
            )
            .order_by(
                CompanyMembership.id.asc()
            )
            .all()
        )

        # ========================================================
        # NO ACTIVE COMPANY MEMBERSHIP
        # ========================================================

        if not memberships:
            logout_user()

            session.pop("active_company_id", None)
            session.pop("active_branch_id", None)

            flash(
                "Your account does not have an active company "
                "membership. Please contact your company "
                "administrator.",
                "danger",
            )

            return redirect(
                url_for("auth.login")
            )

        # ========================================================
        # RESOLVE SELECTED COMPANY
        # ========================================================

        active_company_id = session.get(
            "active_company_id"
        )

        selected_membership = None

        # --------------------------------------------------------
        # 1. USE COMPANY SELECTED IN SESSION
        # --------------------------------------------------------

        if active_company_id is not None:

            try:

                active_company_id = int(
                    active_company_id
                )

            except (TypeError, ValueError):

                active_company_id = None

                session.pop(
                    "active_company_id",
                    None,
                )

                session.pop(
                    "active_branch_id",
                    None,
                )

            if active_company_id is not None:

                selected_membership = next(
                    (
                        membership
                        for membership in memberships
                        if membership.company_id == active_company_id
                    ),
                    None,
                )

                # The membership may have been suspended or removed.
                if selected_membership is None:
                    session.pop(
                        "active_company_id",
                        None,
                    )

                    session.pop(
                        "active_branch_id",
                        None,
                    )

        # --------------------------------------------------------
        # 2. BACKWARD COMPATIBILITY WITH LEGACY COMPANY_ID
        # --------------------------------------------------------

        if selected_membership is None:

            legacy_company_id = current_user.company_id

            if legacy_company_id is not None:
                selected_membership = next(
                    (
                        membership
                        for membership in memberships
                        if membership.company_id == legacy_company_id
                    ),
                    None,
                )

        # --------------------------------------------------------
        # 3. AUTOMATIC SELECTION FOR ONE MEMBERSHIP
        # --------------------------------------------------------

        if (
                selected_membership is None
                and len(memberships) == 1
        ):
            selected_membership = memberships[0]

        # --------------------------------------------------------
        # 4. REQUIRE EXPLICIT COMPANY SELECTION
        # --------------------------------------------------------

        if selected_membership is None:
            # Do not silently choose the first company.
            return redirect(
                url_for("auth.select_company")
            )

        # ========================================================
        # LOAD SELECTED COMPANY
        # ========================================================

        company = db.session.get(
            Company,
            selected_membership.company_id,
        )

        if company is None:
            session.pop(
                "active_company_id",
                None,
            )

            session.pop(
                "active_branch_id",
                None,
            )

            flash(
                "The selected company could not be found. "
                "Please select another company.",
                "warning",
            )

            return redirect(
                url_for("auth.select_company")
            )

        # ========================================================
        # COMPANY ACTIVE CHECK
        # ========================================================

        if not company.is_active:
            logout_user()

            session.pop("active_company_id", None)
            session.pop("active_branch_id", None)

            flash(
                "Your company account has been deactivated. "
                "Please contact the system administrator.",
                "danger",
            )

            return redirect(
                url_for("auth.login")
            )

        # ========================================================
        # SAVE SELECTED COMPANY CONTEXT
        # ========================================================

        previous_company_id = session.get(
            "active_company_id"
        )

        if str(previous_company_id) != str(company.id):
            # Never carry a branch from another company.
            session.pop(
                "active_branch_id",
                None,
            )

        session["active_company_id"] = company.id

        g.current_company = company

        # ========================================================
        # RESOLVE OPERATING VIEW
        # ========================================================

        from .models import BranchMembership

        # Company-wide access is controlled by this permission.
        can_view_company_wide = current_user.has_permission(
            "view_company",
            company=company,
        )

        active_view = session.get("active_view")

        # --------------------------------------------------------
        # 1. SET DEFAULT OPERATING VIEW
        # --------------------------------------------------------

        if active_view not in ("company", "branch"):

            if can_view_company_wide:
                active_view = "company"
            else:
                active_view = "branch"

        # --------------------------------------------------------
        # 2. PREVENT UNAUTHORIZED COMPANY-WIDE ACCESS
        # --------------------------------------------------------

        if active_view == "company" and not can_view_company_wide:
            active_view = "branch"

        session["active_view"] = active_view

        # --------------------------------------------------------
        # 3. COMPANY-WIDE VIEW
        # --------------------------------------------------------

        if active_view == "company":

            # None intentionally represents all company branches.
            g.current_branch = None

        # --------------------------------------------------------
        # 4. BRANCH VIEW
        # --------------------------------------------------------

        else:

            branch = None

            active_branch_id = session.get(
                "active_branch_id"
            )

            # Load the previously selected branch.
            if active_branch_id is not None:

                try:
                    active_branch_id = int(active_branch_id)

                except (TypeError, ValueError):
                    active_branch_id = None

                    session.pop(
                        "active_branch_id",
                        None,
                    )

                if active_branch_id is not None:

                    branch_query = Branch.query.filter_by(
                        id=active_branch_id,
                        company_id=company.id,
                        is_active=True,
                    )

                    # Employees without company-wide permission
                    # must have active membership in this branch.
                    if not can_view_company_wide:
                        branch_query = (
                            branch_query
                            .join(
                                BranchMembership,
                                BranchMembership.branch_id == Branch.id,
                            )
                            .filter(
                                BranchMembership.user_id == current_user.id,
                                BranchMembership.status == "active",
                            )
                        )

                    branch = branch_query.first()

                    if branch is None:
                        session.pop(
                            "active_branch_id",
                            None,
                        )

            # ----------------------------------------------------
            # 5. FALLBACK TO AN ACCESSIBLE DEFAULT BRANCH
            # ----------------------------------------------------

            if branch is None:

                branch_query = Branch.query.filter_by(
                    company_id=company.id,
                    is_active=True,
                )

                if not can_view_company_wide:
                    branch_query = (
                        branch_query
                        .join(
                            BranchMembership,
                            BranchMembership.branch_id == Branch.id,
                        )
                        .filter(
                            BranchMembership.user_id == current_user.id,
                            BranchMembership.status == "active",
                        )
                    )

                branch = (
                    branch_query
                    .order_by(
                        Branch.is_default.desc(),
                        Branch.name.asc(),
                    )
                    .first()
                )

            # ----------------------------------------------------
            # 6. SAVE BRANCH CONTEXT
            # ----------------------------------------------------

            if branch is not None:

                session["active_branch_id"] = branch.id

            else:

                session.pop(
                    "active_branch_id",
                    None,
                )

            g.current_branch = branch


        # ========================================================
        # MAINTENANCE MODE
        # ========================================================

        settings = SystemSetting.query.first()

        if (
                settings
                and settings.maintenance_mode
        ):
            return redirect(
                url_for("maintenance")
            )

        return None

    # ============================================================
    # LOAD MODELS
    # ============================================================

    from . import models

    # ============================================================
    # RETURN APPLICATION
    # ============================================================

    return app
