from flask import (
    render_template,
    redirect,
    url_for,
    flash,
    request,
    abort,
    g,
    current_app,
)

from flask_login import (
    current_user
)

from sqlalchemy import or_, func

from app.extensions import db
from app.models import (
    User,
    Role,
    Permission,
    RolePermission,
    UserRole,
    CompanyMembership,
    Branch,
    BranchMembership,
)

from app.company_admin import company_admin_bp
from app.company_admin.decorators import company_permission_required
from sqlalchemy.exc import IntegrityError
from datetime import datetime, timezone

# ============================================================
# HELPERS
# ============================================================

def get_company_role(role_id):
    """
    Return a role belonging to the currently logged-in company.

    System Administrators are not handled here because this
    module is intended for company administration.
    """

    if current_user.company_id is None:
        abort(403)

    role = Role.query.filter(
        Role.id == role_id,
        Role.company_id == current_user.company_id
    ).first()

    if role is None:
        abort(404)

    return role


def get_company_user(user_id):
    """
    Return a user belonging to the currently logged-in company.
    """

    if current_user.company_id is None:
        abort(403)

    user = User.query.filter(
        User.id == user_id,
        User.company_id == current_user.company_id
    ).first()

    if user is None:
        abort(404)

    return user

# ============================================================
# BRANCH MANAGEMENT HELPERS
# ============================================================

def get_active_company():
    """
    Return the company selected for the current session.
    """

    company = getattr(g, "current_company", None)

    if company is None or not company.is_active:
        abort(403)

    return company


def get_company_branch(branch_id):
    """
    Return an active or inactive branch belonging to
    the currently selected company.
    """

    company = get_active_company()

    branch = Branch.query.filter_by(
        id=branch_id,
        company_id=company.id,
    ).first()

    if branch is None:
        abort(404)

    return branch


def get_company_employee(user_id):
    """
    Return a user with an active membership in the
    currently selected company.

    This supports users who belong to multiple companies
    and does not depend on User.company_id.
    """

    company = get_active_company()

    employee = (
        User.query
        .join(
            CompanyMembership,
            CompanyMembership.user_id == User.id,
        )
        .filter(
            User.id == user_id,
            CompanyMembership.company_id == company.id,
            CompanyMembership.status == "active",
        )
        .first()
    )

    if employee is None:
        abort(404)

    return employee


def get_branch_membership(branch_id, user_id):
    """
    Return an employee's membership in a company branch.
    """

    membership = (
        BranchMembership.query
        .join(
            Branch,
            Branch.id == BranchMembership.branch_id,
        )
        .filter(
            BranchMembership.branch_id == branch_id,
            BranchMembership.user_id == user_id,
            Branch.company_id == get_active_company().id,
        )
        .first()
    )

    return membership


def branch_code_exists(company_id, branch_code, exclude_id=None):
    """
    Check whether a branch code already exists in a company.
    """

    query = Branch.query.filter(
        Branch.company_id == company_id,
        func.lower(Branch.branch_code) == branch_code.lower(),
    )

    if exclude_id is not None:
        query = query.filter(
            Branch.id != exclude_id
        )

    return query.first() is not None


def branch_name_exists(company_id, branch_name, exclude_id=None):
    """
    Check whether a branch name already exists in a company.
    """

    query = Branch.query.filter(
        Branch.company_id == company_id,
        func.lower(Branch.name) == branch_name.lower(),
    )

    if exclude_id is not None:
        query = query.filter(
            Branch.id != exclude_id
        )

    return query.first() is not None

# ============================================================
# ROLES
# ============================================================

@company_admin_bp.route("/roles")
@company_permission_required("view_users")
def roles():

    company_id = current_user.company_id

    search = request.args.get(
        "search",
        "",
        type=str
    ).strip()

    status = request.args.get(
        "status",
        "all",
        type=str
    )

    query = Role.query.filter(
        Role.company_id == company_id
    )

    if search:

        query = query.filter(
            or_(
                Role.name.ilike(
                    f"%{search}%"
                ),
                Role.description.ilike(
                    f"%{search}%"
                )
            )
        )

    if status == "active":

        query = query.filter(
            Role.is_active.is_(True)
        )

    elif status == "inactive":

        query = query.filter(
            Role.is_active.is_(False)
        )

    roles_list = query.order_by(
        Role.is_system_role.desc(),
        Role.name.asc()
    ).all()

    return render_template(
        "company_admin/roles.html",
        roles=roles_list,
        search=search,
        status=status
    )


# ============================================================
# VIEW ROLE
# ============================================================

@company_admin_bp.route("/roles/<int:role_id>")
@company_permission_required("view_users")
def role_view(role_id):

    role = get_company_role(role_id)

    permissions = (
        Permission.query
        .join(
            RolePermission,
            RolePermission.permission_id == Permission.id
        )
        .filter(
            RolePermission.role_id == role.id
        )
        .order_by(
            Permission.permission_group.asc(),
            Permission.name.asc()
        )
        .all()
    )

    assigned_users = (
        User.query
        .join(
            UserRole,
            UserRole.user_id == User.id
        )
        .filter(
            UserRole.role_id == role.id,
            User.company_id == current_user.company_id
        )
        .order_by(
            User.username.asc()
        )
        .all()
    )

    return render_template(
        "company_admin/role_view.html",
        role=role,
        permissions=permissions,
        assigned_users=assigned_users
    )


# ============================================================
# CREATE ROLE
# ============================================================

@company_admin_bp.route(
    "/roles/new",
    methods=["GET", "POST"]
)
@company_permission_required("manage_users")
def role_create():

    permissions = (
        Permission.query
        .order_by(
            Permission.permission_group.asc(),
            Permission.name.asc()
        )
        .all()
    )

    permission_groups = {}

    for permission in permissions:

        group = (
            permission.permission_group
            or "Other"
        )

        permission_groups.setdefault(
            group,
            []
        ).append(permission)

    if request.method == "POST":

        name = request.form.get(
            "name",
            ""
        ).strip()

        description = request.form.get(
            "description",
            ""
        ).strip()

        selected_permissions = request.form.getlist(
            "permissions"
        )

        if not name:

            flash(
                "Role name is required.",
                "danger"
            )

            return render_template(
                "company_admin/role_form.html",
                role=None,
                permissions=permissions,
                permission_groups=permission_groups,
                selected_permissions=selected_permissions
            )

        if len(name) > 100:

            flash(
                "Role name cannot exceed 100 characters.",
                "danger"
            )

            return render_template(
                "company_admin/role_form.html",
                role=None,
                permissions=permissions,
                permission_groups=permission_groups,
                selected_permissions=selected_permissions
            )

        existing_role = Role.query.filter(
            Role.company_id == current_user.company_id,
            func.lower(Role.name) == name.lower()
        ).first()

        if existing_role:

            flash(
                "A role with this name already exists.",
                "danger"
            )

            return render_template(
                "company_admin/role_form.html",
                role=None,
                permissions=permissions,
                permission_groups=permission_groups,
                selected_permissions=selected_permissions
            )

        role = Role(
            company_id=current_user.company_id,
            name=name,
            description=description or None,
            is_system_role=False,
            is_active=True
        )

        db.session.add(role)

        try:

            db.session.flush()

            valid_permission_ids = {
                str(permission.id)
                for permission in permissions
            }

            for permission_id in selected_permissions:

                if permission_id not in valid_permission_ids:
                    continue

                role_permission = RolePermission(
                    role_id=role.id,
                    permission_id=int(permission_id)
                )

                db.session.add(
                    role_permission
                )

            db.session.commit()

        except Exception:

            db.session.rollback()

            flash(
                "The role could not be created. Please try again.",
                "danger"
            )

            return render_template(
                "company_admin/role_form.html",
                role=None,
                permissions=permissions,
                permission_groups=permission_groups,
                selected_permissions=selected_permissions
            )

        flash(
            f'Role "{role.name}" was created successfully.',
            "success"
        )

        return redirect(
            url_for(
                "company_admin.role_view",
                role_id=role.id
            )
        )

    return render_template(
        "company_admin/role_form.html",
        role=None,
        permissions=permissions,
        permission_groups=permission_groups,
        selected_permissions=[]
    )


# ============================================================
# EDIT ROLE
# ============================================================

@company_admin_bp.route(
    "/roles/<int:role_id>/edit",
    methods=["GET", "POST"]
)
@company_permission_required("manage_users")
def role_edit(role_id):

    role = get_company_role(role_id)

    # System roles are managed by the platform.
    # Company Administrators should not modify them.
    if role.is_system_role:

        flash(
            "System roles cannot be modified.",
            "warning"
        )

        return redirect(
            url_for(
                "company_admin.role_view",
                role_id=role.id
            )
        )

    permissions = (
        Permission.query
        .order_by(
            Permission.permission_group.asc(),
            Permission.name.asc()
        )
        .all()
    )

    permission_groups = {}

    for permission in permissions:

        group = (
            permission.permission_group
            or "Other"
        )

        permission_groups.setdefault(
            group,
            []
        ).append(permission)

    current_permission_ids = {
        str(rp.permission_id)
        for rp in role.role_permissions
    }

    if request.method == "POST":

        name = request.form.get(
            "name",
            ""
        ).strip()

        description = request.form.get(
            "description",
            ""
        ).strip()

        selected_permissions = request.form.getlist(
            "permissions"
        )

        if not name:

            flash(
                "Role name is required.",
                "danger"
            )

            return render_template(
                "company_admin/role_form.html",
                role=role,
                permissions=permissions,
                permission_groups=permission_groups,
                selected_permissions=selected_permissions
            )

        existing_role = Role.query.filter(
            Role.company_id == current_user.company_id,
            func.lower(Role.name) == name.lower(),
            Role.id != role.id
        ).first()

        if existing_role:

            flash(
                "Another role with this name already exists.",
                "danger"
            )

            return render_template(
                "company_admin/role_form.html",
                role=role,
                permissions=permissions,
                permission_groups=permission_groups,
                selected_permissions=selected_permissions
            )

        role.name = name

        role.description = (
            description
            or None
        )

        valid_permission_ids = {
            str(permission.id)
            for permission in permissions
        }

        selected_permission_ids = {
            int(permission_id)
            for permission_id in selected_permissions
            if permission_id in valid_permission_ids
        }

        # Remove permissions no longer selected.
        for role_permission in list(
            role.role_permissions
        ):

            if (
                role_permission.permission_id
                not in selected_permission_ids
            ):

                db.session.delete(
                    role_permission
                )

        # Add newly selected permissions.
        existing_permission_ids = {
            role_permission.permission_id
            for role_permission in role.role_permissions
        }

        for permission_id in selected_permission_ids:

            if permission_id not in existing_permission_ids:

                db.session.add(
                    RolePermission(
                        role_id=role.id,
                        permission_id=permission_id
                    )
                )

        try:

            db.session.commit()

        except Exception:

            db.session.rollback()

            flash(
                "The role could not be updated. Please try again.",
                "danger"
            )

            return render_template(
                "company_admin/role_form.html",
                role=role,
                permissions=permissions,
                permission_groups=permission_groups,
                selected_permissions=selected_permissions
            )

        flash(
            f'Role "{role.name}" was updated successfully.',
            "success"
        )

        return redirect(
            url_for(
                "company_admin.role_view",
                role_id=role.id
            )
        )

    return render_template(
        "company_admin/role_form.html",
        role=role,
        permissions=permissions,
        permission_groups=permission_groups,
        selected_permissions=current_permission_ids
    )


# ============================================================
# TOGGLE ROLE
# ============================================================

@company_admin_bp.route(
    "/roles/<int:role_id>/toggle",
    methods=["POST"]
)
@company_permission_required("manage_users")
def role_toggle(role_id):

    role = get_company_role(role_id)

    if role.is_system_role:

        flash(
            "System roles cannot be deactivated.",
            "warning"
        )

        return redirect(
            url_for(
                "company_admin.role_view",
                role_id=role.id
            )
        )

    role.is_active = not role.is_active

    try:

        db.session.commit()

    except Exception:

        db.session.rollback()

        flash(
            "The role status could not be changed.",
            "danger"
        )

        return redirect(
            url_for(
                "company_admin.role_view",
                role_id=role.id
            )
        )

    if role.is_active:

        flash(
            f'Role "{role.name}" has been activated.',
            "success"
        )

    else:

        flash(
            f'Role "{role.name}" has been deactivated.',
            "warning"
        )

    return redirect(
        url_for(
            "company_admin.role_view",
            role_id=role.id
        )
    )


# ============================================================
# USERS
# ============================================================

@company_admin_bp.route("/users")
@company_permission_required("view_users")
def users():

    company_id = current_user.company_id

    search = request.args.get(
        "search",
        "",
        type=str
    ).strip()

    status = request.args.get(
        "status",
        "all",
        type=str
    )

    query = User.query.filter(
        User.company_id == company_id
    )

    if search:

        query = query.filter(
            or_(
                User.username.ilike(
                    f"%{search}%"
                ),
                User.email.ilike(
                    f"%{search}%"
                )
            )
        )

    if status == "active":

        query = query.filter(
            User.is_active.is_(True)
        )

    elif status == "inactive":

        query = query.filter(
            User.is_active.is_(False)
        )

    users_list = query.order_by(
        User.username.asc()
    ).all()

    return render_template(
        "company_admin/users.html",
        users=users_list,
        search=search,
        status=status
    )


# ============================================================
# CREATE USER
# ============================================================

@company_admin_bp.route(
    "/users/new",
    methods=["GET", "POST"]
)
@company_permission_required("manage_users")
def user_create():

    # Only active roles belonging to this company
    # can be assigned to a new user.
    roles = Role.query.filter(
        Role.company_id == current_user.company_id,
        Role.is_active.is_(True)
    ).order_by(
        Role.is_system_role.desc(),
        Role.name.asc()
    ).all()

    if request.method == "POST":

        username = request.form.get(
            "username",
            ""
        ).strip()

        email = request.form.get(
            "email",
            ""
        ).strip().lower()

        password = request.form.get(
            "password",
            ""
        )

        confirm_password = request.form.get(
            "confirm_password",
            ""
        )

        selected_role_ids = request.form.getlist(
            "roles"
        )

        errors = []

        # ----------------------------------------------------
        # USERNAME VALIDATION
        # ----------------------------------------------------

        if not username:
            errors.append(
                "Username is required."
            )

        elif len(username) > 80:
            errors.append(
                "Username cannot exceed 80 characters."
            )

        # ----------------------------------------------------
        # EMAIL VALIDATION
        # ----------------------------------------------------

        if not email:
            errors.append(
                "Email address is required."
            )

        elif len(email) > 150:
            errors.append(
                "Email address cannot exceed 150 characters."
            )

        else:

            existing_email = User.query.filter(
                func.lower(User.email) == email
            ).first()

            if existing_email:
                errors.append(
                    "An account with this email address already exists."
                )

        # ----------------------------------------------------
        # PASSWORD VALIDATION
        # ----------------------------------------------------

        if not password:
            errors.append(
                "Password is required."
            )

        elif len(password) < 8:
            errors.append(
                "Password must be at least 8 characters."
            )

        if password != confirm_password:
            errors.append(
                "Passwords do not match."
            )

        # ----------------------------------------------------
        # ROLE VALIDATION
        # ----------------------------------------------------

        if not selected_role_ids:
            errors.append(
                "Please select at least one role."
            )

        role_ids = set()

        for role_id in selected_role_ids:

            try:
                role_ids.add(
                    int(role_id)
                )

            except (TypeError, ValueError):
                continue

        selected_roles = Role.query.filter(
            Role.id.in_(role_ids),
            Role.company_id == current_user.company_id,
            Role.is_active.is_(True)
        ).all()

        valid_role_ids = {
            role.id
            for role in selected_roles
        }

        if role_ids != valid_role_ids:
            errors.append(
                "One or more selected roles are invalid."
            )

        # ----------------------------------------------------
        # RETURN FORM WITH VALIDATION ERRORS
        # ----------------------------------------------------

        if errors:

            for error in errors:
                flash(
                    error,
                    "danger"
                )

            return render_template(
                "company_admin/user_form.html",
                user=None,
                roles=roles,
                selected_role_ids={
                    str(role_id)
                    for role_id in role_ids
                }
            )

        # ----------------------------------------------------
        # CREATE USER
        # ----------------------------------------------------

        company_id = current_user.company_id

        user = User(
            company_id=company_id,
            username=username,
            email=email,
            role="Staff",
            is_active=True
        )

        user.set_password(password)

        db.session.add(user)

        try:

            # Generate the user ID first.
            db.session.flush()

            # ------------------------------------------------
            # CREATE COMPANY MEMBERSHIP
            # ------------------------------------------------

            company_membership = CompanyMembership(
                user_id=user.id,
                company_id=company_id,
                is_owner=False,
                status="active"
            )

            db.session.add(
                company_membership
            )

            # ------------------------------------------------
            # ASSIGN SELECTED ROLES
            # ------------------------------------------------

            for role in selected_roles:

                db.session.add(
                    UserRole(
                        user_id=user.id,
                        role_id=role.id,
                        assigned_by=current_user.id
                    )
                )

            # Save everything in one transaction.
            db.session.commit()

        except Exception:

            db.session.rollback()

            current_app.logger.exception(
                "Error creating company user."
            )

            flash(
                "The user could not be created. "
                "Please try again.",
                "danger"
            )

            return render_template(
                "company_admin/user_form.html",
                user=None,
                roles=roles,
                selected_role_ids={
                    str(role_id)
                    for role_id in role_ids
                }
            )

        # ----------------------------------------------------
        # SUCCESS
        # ----------------------------------------------------

        flash(
            f'User "{user.username}" was created successfully.',
            "success"
        )

        return redirect(
            url_for(
                "company_admin.user_view",
                user_id=user.id
            )
        )

    # --------------------------------------------------------
    # GET REQUEST: DISPLAY EMPTY USER CREATION FORM
    # --------------------------------------------------------

    return render_template(
        "company_admin/user_form.html",
        user=None,
        roles=roles,
        selected_role_ids=set()
    )


# ============================================================
# EDIT USER
# ============================================================

@company_admin_bp.route(
    "/users/<int:user_id>/edit",
    methods=["GET", "POST"]
)
@company_permission_required("manage_users")
def user_edit(user_id):

    user = get_company_user(user_id)

    # --------------------------------------------------------
    # Load roles belonging to this company
    # --------------------------------------------------------

    roles = (
        Role.query
        .filter(
            Role.company_id == current_user.company_id,
            Role.is_active.is_(True)
        )
        .order_by(
            Role.is_system_role.desc(),
            Role.name.asc()
        )
        .all()
    )

    # --------------------------------------------------------
    # Get currently assigned role IDs
    # --------------------------------------------------------

    assigned_role_ids = {
        role.id
        for role in (
            Role.query
            .join(
                UserRole,
                UserRole.role_id == Role.id
            )
            .filter(
                UserRole.user_id == user.id,
                Role.company_id == current_user.company_id
            )
            .all()
        )
    }

    # --------------------------------------------------------
    # POST
    # --------------------------------------------------------

    if request.method == "POST":

        username = request.form.get(
            "username",
            ""
        ).strip()

        email = request.form.get(
            "email",
            ""
        ).strip().lower()

        password = request.form.get(
            "password",
            ""
        )

        confirm_password = request.form.get(
            "confirm_password",
            ""
        )

        errors = []

        # ----------------------------------------------------
        # USERNAME
        # ----------------------------------------------------

        if not username:

            errors.append(
                "Username is required."
            )

        elif len(username) > 80:

            errors.append(
                "Username cannot exceed 80 characters."
            )

        # ----------------------------------------------------
        # EMAIL
        # ----------------------------------------------------

        if not email:

            errors.append(
                "Email address is required."
            )

        elif len(email) > 150:

            errors.append(
                "Email address cannot exceed 150 characters."
            )

        elif (
            "@" not in email
            or "." not in email.split("@")[-1]
        ):

            errors.append(
                "Please enter a valid email address."
            )

        else:

            existing_user = User.query.filter(
                func.lower(User.email) == email,
                User.id != user.id
            ).first()

            if existing_user:

                errors.append(
                    "Another user is already using this email address."
                )

        # ----------------------------------------------------
        # OPTIONAL PASSWORD
        # ----------------------------------------------------

        if password:

            if len(password) < 8:

                errors.append(
                    "Password must be at least 8 characters."
                )

            if password != confirm_password:

                errors.append(
                    "Passwords do not match."
                )

        # ----------------------------------------------------
        # VALIDATION ERRORS
        # ----------------------------------------------------

        if errors:

            for error in errors:

                flash(
                    error,
                    "danger"
                )

            return render_template(
                "company_admin/user_form.html",
                user=user,
                roles=roles,
                selected_role_ids={
                    str(role_id)
                    for role_id in assigned_role_ids
                }
            )

        # ----------------------------------------------------
        # UPDATE USER
        # ----------------------------------------------------

        user.username = username
        user.email = email

        # Only change the password if one was supplied.
        if password:

            user.set_password(
                password
            )

        try:

            db.session.commit()

        except IntegrityError:

            db.session.rollback()

            flash(
                "The user could not be updated. "
                "The email address may already be in use.",
                "danger"
            )

            return redirect(
                url_for(
                    "company_admin.user_edit",
                    user_id=user.id
                )
            )

        except Exception:

            db.session.rollback()

            flash(
                "The user could not be updated. "
                "Please try again.",
                "danger"
            )

            return redirect(
                url_for(
                    "company_admin.user_edit",
                    user_id=user.id
                )
            )

        flash(
            f'User "{user.username}" was updated successfully.',
            "success"
        )

        return redirect(
            url_for(
                "company_admin.user_view",
                user_id=user.id
            )
        )

    # --------------------------------------------------------
    # GET
    # --------------------------------------------------------

    return render_template(
        "company_admin/user_form.html",
        user=user,
        roles=roles,
        selected_role_ids={
            str(role_id)
            for role_id in assigned_role_ids
        }
    )

# ============================================================
# TOGGLE USER STATUS
# ============================================================

@company_admin_bp.route(
    "/users/<int:user_id>/toggle",
    methods=["POST"]
)
@company_permission_required("manage_users")
def user_toggle(user_id):

    user = get_company_user(user_id)

    # --------------------------------------------------------
    # Prevent users from deactivating themselves
    # --------------------------------------------------------
    if user.id == current_user.id:

        flash(
            "You cannot deactivate your own account.",
            "danger"
        )

        return redirect(
            url_for(
                "company_admin.user_view",
                user_id=user.id
            )
        )

    # --------------------------------------------------------
    # If currently active, check whether this is the last
    # active Company Administrator
    # --------------------------------------------------------
    if user.is_active:

        is_company_admin = (
            UserRole.query
            .join(
                Role,
                Role.id == UserRole.role_id
            )
            .filter(
                UserRole.user_id == user.id,
                Role.company_id == current_user.company_id,
                Role.name == "Company Administrator"
            )
            .first()
        )

        if is_company_admin:

            active_admin_count = (
                User.query
                .join(
                    UserRole,
                    UserRole.user_id == User.id
                )
                .join(
                    Role,
                    Role.id == UserRole.role_id
                )
                .filter(
                    User.company_id == current_user.company_id,
                    User.is_active.is_(True),
                    Role.company_id == current_user.company_id,
                    Role.name == "Company Administrator"
                )
                .count()
            )

            if active_admin_count <= 1:

                flash(
                    "The last active Company Administrator "
                    "cannot be deactivated.",
                    "danger"
                )

                return redirect(
                    url_for(
                        "company_admin.user_view",
                        user_id=user.id
                    )
                )

    # --------------------------------------------------------
    # Toggle status
    # --------------------------------------------------------
    user.is_active = not user.is_active

    try:

        db.session.commit()

    except Exception:

        db.session.rollback()

        flash(
            "The user's account status could not be changed.",
            "danger"
        )

        return redirect(
            url_for(
                "company_admin.user_view",
                user_id=user.id
            )
        )

    # --------------------------------------------------------
    # Success message
    # --------------------------------------------------------
    if user.is_active:

        flash(
            f'User "{user.username}" has been activated.',
            "success"
        )

    else:

        flash(
            f'User "{user.username}" has been deactivated.',
            "warning"
        )

    return redirect(
        url_for(
            "company_admin.user_view",
            user_id=user.id
        )
    )



# ============================================================
# VIEW USER
# ============================================================

@company_admin_bp.route("/users/<int:user_id>")
@company_permission_required("view_users")
def user_view(user_id):

    user = get_company_user(user_id)

    assigned_roles = (
        Role.query
        .join(
            UserRole,
            UserRole.role_id == Role.id
        )
        .filter(
            UserRole.user_id == user.id,
            Role.company_id == current_user.company_id
        )
        .order_by(
            Role.name.asc()
        )
        .all()
    )

    return render_template(
        "company_admin/user_view.html",
        user=user,
        assigned_roles=assigned_roles
    )


# ============================================================
# ASSIGN ROLE TO USER
# ============================================================

@company_admin_bp.route(
    "/users/<int:user_id>/roles",
    methods=["POST"]
)
@company_permission_required("manage_users")
def assign_user_role(user_id):

    user = get_company_user(user_id)

    role_id = request.form.get(
        "role_id",
        type=int
    )

    if not role_id:

        flash(
            "Please select a role.",
            "danger"
        )

        return redirect(
            url_for(
                "company_admin.user_view",
                user_id=user.id
            )
        )

    role = get_company_role(role_id)

    if not role.is_active:

        flash(
            "An inactive role cannot be assigned.",
            "danger"
        )

        return redirect(
            url_for(
                "company_admin.user_view",
                user_id=user.id
            )
        )

    existing = UserRole.query.filter_by(
        user_id=user.id,
        role_id=role.id
    ).first()

    if existing:

        flash(
            "This user already has this role.",
            "info"
        )

        return redirect(
            url_for(
                "company_admin.user_view",
                user_id=user.id
            )
        )

    db.session.add(
        UserRole(
            user_id=user.id,
            role_id=role.id,
            assigned_by=current_user.id
        )
    )

    try:

        db.session.commit()

    except Exception:

        db.session.rollback()

        flash(
            "The role could not be assigned.",
            "danger"
        )

        return redirect(
            url_for(
                "company_admin.user_view",
                user_id=user.id
            )
        )

    flash(
        f'Role "{role.name}" assigned to {user.username}.',
        "success"
    )

    return redirect(
        url_for(
            "company_admin.user_view",
            user_id=user.id
        )
    )


# ============================================================
# REMOVE ROLE FROM USER
# ============================================================

@company_admin_bp.route(
    "/users/<int:user_id>/roles/<int:role_id>/remove",
    methods=["POST"]
)
@company_permission_required("manage_users")
def remove_user_role(
    user_id,
    role_id
):

    user = get_company_user(user_id)

    role = get_company_role(role_id)

    user_role = UserRole.query.filter_by(
        user_id=user.id,
        role_id=role.id
    ).first()

    if user_role is None:

        flash(
            "The selected role is not assigned to this user.",
            "warning"
        )

        return redirect(
            url_for(
                "company_admin.user_view",
                user_id=user.id
            )
        )

    # --------------------------------------------------------
    # Prevent removing the last active Company Administrator
    # --------------------------------------------------------

    if role.name == "Company Administrator":

        active_admin_count = (
            User.query
            .join(
                UserRole,
                UserRole.user_id == User.id
            )
            .filter(
                User.company_id == current_user.company_id,
                User.is_active.is_(True),
                UserRole.role_id == role.id
            )
            .count()
        )

        if active_admin_count <= 1:

            flash(
                "The last active Company Administrator role "
                "cannot be removed.",
                "danger"
            )

            return redirect(
                url_for(
                    "company_admin.user_view",
                    user_id=user.id
                )
            )

    db.session.delete(
        user_role
    )

    try:

        db.session.commit()

    except Exception:

        db.session.rollback()

        flash(
            "The role could not be removed.",
            "danger"
        )

        return redirect(
            url_for(
                "company_admin.user_view",
                user_id=user.id
            )
        )

    flash(
        f'Role "{role.name}" removed from {user.username}.',
        "success"
    )

    return redirect(
        url_for(
            "company_admin.user_view",
            user_id=user.id
        )
    )

# ============================================================
# BRANCH MANAGEMENT
# ============================================================

@company_admin_bp.route("/branches")
@company_permission_required("view_company")
def branches():

    company = get_active_company()

    search = request.args.get(
        "search",
        "",
        type=str,
    ).strip()

    status = request.args.get(
        "status",
        "all",
        type=str,
    )

    query = Branch.query.filter(
        Branch.company_id == company.id,
    )

    if search:
        query = query.filter(
            or_(
                Branch.name.ilike(f"%{search}%"),
                Branch.branch_code.ilike(f"%{search}%"),
                Branch.city.ilike(f"%{search}%"),
            )
        )

    if status == "active":
        query = query.filter(
            Branch.is_active.is_(True)
        )

    elif status == "inactive":
        query = query.filter(
            Branch.is_active.is_(False)
        )

    branch_list = query.order_by(
        Branch.is_default.desc(),
        Branch.name.asc(),
    ).all()

    return render_template(
        "company_admin/branches.html",
        branches=branch_list,
        search=search,
        status=status,
        company=company,
    )


# ============================================================
# VIEW BRANCH
# ============================================================

@company_admin_bp.route("/branches/<int:branch_id>")
@company_permission_required("view_company")
def branch_view(branch_id):

    branch = get_company_branch(branch_id)

    memberships = (
        BranchMembership.query
        .filter_by(
            branch_id=branch.id,
            status="active",
        )
        .all()
    )

    employees = [
        membership.user
        for membership in memberships
        if membership.user is not None
    ]

    return render_template(
        "company_admin/branch_view.html",
        branch=branch,
        employees=employees,
        memberships=memberships,
    )


# ============================================================
# CREATE BRANCH
# ============================================================

@company_admin_bp.route(
    "/branches/new",
    methods=["GET", "POST"],
)
@company_permission_required("manage_company")
def branch_create():

    company = get_active_company()

    if request.method == "POST":

        name = request.form.get(
            "name",
            "",
        ).strip()

        branch_code = request.form.get(
            "branch_code",
            "",
        ).strip().upper()

        email = request.form.get(
            "email",
            "",
        ).strip().lower()

        phone = request.form.get(
            "phone",
            "",
        ).strip()

        address = request.form.get(
            "address",
            "",
        ).strip()

        city = request.form.get(
            "city",
            "",
        ).strip()

        state = request.form.get(
            "state",
            "",
        ).strip()

        country = request.form.get(
            "country",
            "",
        ).strip()

        errors = []

        if not name:
            errors.append("Branch name is required.")

        elif len(name) > 150:
            errors.append(
                "Branch name cannot exceed 150 characters."
            )

        if not branch_code:
            errors.append("Branch code is required.")

        elif len(branch_code) > 50:
            errors.append(
                "Branch code cannot exceed 50 characters."
            )

        if email and len(email) > 150:
            errors.append(
                "Email cannot exceed 150 characters."
            )

        if phone and len(phone) > 50:
            errors.append(
                "Phone number cannot exceed 50 characters."
            )

        if address and len(address) > 250:
            errors.append(
                "Address cannot exceed 250 characters."
            )

        if city and len(city) > 100:
            errors.append(
                "City cannot exceed 100 characters."
            )

        if state and len(state) > 100:
            errors.append(
                "State cannot exceed 100 characters."
            )

        if country and len(country) > 100:
            errors.append(
                "Country cannot exceed 100 characters."
            )

        if name and branch_name_exists(
            company.id,
            name,
        ):
            errors.append(
                "A branch with this name already exists."
            )

        if branch_code and branch_code_exists(
            company.id,
            branch_code,
        ):
            errors.append(
                "This branch code is already in use."
            )

        if errors:

            for error in errors:
                flash(error, "danger")

            return render_template(
                "company_admin/branch_form.html",
                branch=None,
            )

        branch = Branch(
            company_id=company.id,
            name=name,
            branch_code=branch_code,
            email=email or None,
            phone=phone or None,
            address=address or None,
            city=city or None,
            state=state or None,
            country=country or None,
            is_default=False,
            is_active=True,
        )

        db.session.add(branch)

        try:

            db.session.commit()

        except IntegrityError:

            db.session.rollback()

            flash(
                "The branch could not be created. "
                "The branch name or code may already exist.",
                "danger",
            )

            return render_template(
                "company_admin/branch_form.html",
                branch=None,
            )

        except Exception:

            db.session.rollback()

            flash(
                "An unexpected error occurred while creating the branch.",
                "danger",
            )

            return render_template(
                "company_admin/branch_form.html",
                branch=None,
            )

        flash(
            f'Branch "{branch.name}" was created successfully.',
            "success",
        )

        return redirect(
            url_for(
                "company_admin.branch_view",
                branch_id=branch.id,
            )
        )

    return render_template(
        "company_admin/branch_form.html",
        branch=None,
    )


# ============================================================
# EDIT BRANCH
# ============================================================

@company_admin_bp.route(
    "/branches/<int:branch_id>/edit",
    methods=["GET", "POST"],
)
@company_permission_required("manage_company")
def branch_edit(branch_id):

    branch = get_company_branch(branch_id)

    if request.method == "POST":

        name = request.form.get(
            "name",
            "",
        ).strip()

        branch_code = request.form.get(
            "branch_code",
            "",
        ).strip().upper()

        email = request.form.get(
            "email",
            "",
        ).strip().lower()

        phone = request.form.get(
            "phone",
            "",
        ).strip()

        address = request.form.get(
            "address",
            "",
        ).strip()

        city = request.form.get(
            "city",
            "",
        ).strip()

        state = request.form.get(
            "state",
            "",
        ).strip()

        country = request.form.get(
            "country",
            "",
        ).strip()

        errors = []

        if not name:
            errors.append("Branch name is required.")

        elif len(name) > 150:
            errors.append(
                "Branch name cannot exceed 150 characters."
            )

        if not branch_code:
            errors.append("Branch code is required.")

        elif len(branch_code) > 50:
            errors.append(
                "Branch code cannot exceed 50 characters."
            )

        if email and len(email) > 150:
            errors.append(
                "Email cannot exceed 150 characters."
            )

        if phone and len(phone) > 50:
            errors.append(
                "Phone number cannot exceed 50 characters."
            )

        if address and len(address) > 250:
            errors.append(
                "Address cannot exceed 250 characters."
            )

        if city and len(city) > 100:
            errors.append(
                "City cannot exceed 100 characters."
            )

        if state and len(state) > 100:
            errors.append(
                "State cannot exceed 100 characters."
            )

        if country and len(country) > 100:
            errors.append(
                "Country cannot exceed 100 characters."
            )

        if name and branch_name_exists(
            branch.company_id,
            name,
            exclude_id=branch.id,
        ):
            errors.append(
                "Another branch already uses this name."
            )

        if branch_code and branch_code_exists(
            branch.company_id,
            branch_code,
            exclude_id=branch.id,
        ):
            errors.append(
                "Another branch already uses this code."
            )

        if errors:

            for error in errors:
                flash(error, "danger")

            return render_template(
                "company_admin/branch_form.html",
                branch=branch,
            )

        branch.name = name
        branch.branch_code = branch_code
        branch.email = email or None
        branch.phone = phone or None
        branch.address = address or None
        branch.city = city or None
        branch.state = state or None
        branch.country = country or None

        try:

            db.session.commit()

        except IntegrityError:

            db.session.rollback()

            flash(
                "The branch could not be updated. "
                "The name or code may already be in use.",
                "danger",
            )

            return redirect(
                url_for(
                    "company_admin.branch_edit",
                    branch_id=branch.id,
                )
            )

        except Exception:

            db.session.rollback()

            flash(
                "The branch could not be updated.",
                "danger",
            )

            return redirect(
                url_for(
                    "company_admin.branch_edit",
                    branch_id=branch.id,
                )
            )

        flash(
            f'Branch "{branch.name}" was updated successfully.',
            "success",
        )

        return redirect(
            url_for(
                "company_admin.branch_view",
                branch_id=branch.id,
            )
        )

    return render_template(
        "company_admin/branch_form.html",
        branch=branch,
    )


# ============================================================
# ACTIVATE / DEACTIVATE BRANCH
# ============================================================

@company_admin_bp.route(
    "/branches/<int:branch_id>/toggle",
    methods=["POST"],
)
@company_permission_required("manage_company")
def branch_toggle(branch_id):

    branch = get_company_branch(branch_id)

    company = get_active_company()

    if branch.is_active:

        active_branch_count = Branch.query.filter(
            Branch.company_id == company.id,
            Branch.is_active.is_(True),
        ).count()

        if active_branch_count <= 1:

            flash(
                "The company's last active branch cannot be deactivated.",
                "danger",
            )

            return redirect(
                url_for(
                    "company_admin.branch_view",
                    branch_id=branch.id,
                )
            )

        if branch.is_default:

            replacement = Branch.query.filter(
                Branch.company_id == company.id,
                Branch.id != branch.id,
                Branch.is_active.is_(True),
            ).order_by(
                Branch.created_at.asc(),
                Branch.id.asc(),
            ).first()

            if replacement is None:

                flash(
                    "Another active branch is required before "
                    "deactivating the default branch.",
                    "danger",
                )

                return redirect(
                    url_for(
                        "company_admin.branch_view",
                        branch_id=branch.id,
                    )
                )

            replacement.is_default = True

            branch.is_default = False

        branch.is_active = False

        success_message = (
            f'Branch "{branch.name}" has been deactivated.'
        )

        success_category = "warning"

    else:

        branch.is_active = True

        success_message = (
            f'Branch "{branch.name}" has been activated.'
        )

        success_category = "success"

    try:

        db.session.commit()

    except Exception:

        db.session.rollback()

        flash(
            "The branch status could not be changed.",
            "danger",
        )

        return redirect(
            url_for(
                "company_admin.branch_view",
                branch_id=branch.id,
            )
        )

    flash(
        success_message,
        success_category,
    )

    return redirect(
        url_for(
            "company_admin.branch_view",
            branch_id=branch.id,
        )
    )


# ============================================================
# SET DEFAULT BRANCH
# ============================================================

@company_admin_bp.route(
    "/branches/<int:branch_id>/set-default",
    methods=["POST"],
)
@company_permission_required("manage_company")
def branch_set_default(branch_id):

    branch = get_company_branch(branch_id)

    if not branch.is_active:

        flash(
            "An inactive branch cannot be set as the default branch.",
            "danger",
        )

        return redirect(
            url_for(
                "company_admin.branch_view",
                branch_id=branch.id,
            )
        )

    company = get_active_company()

    try:

        Branch.query.filter_by(
            company_id=company.id,
            is_default=True,
        ).update(
            {"is_default": False},
            synchronize_session=False,
        )

        branch.is_default = True

        db.session.commit()

    except Exception:

        db.session.rollback()

        flash(
            "The default branch could not be changed.",
            "danger",
        )

        return redirect(
            url_for(
                "company_admin.branch_view",
                branch_id=branch.id,
            )
        )

    flash(
        f'"{branch.name}" is now the default branch.',
        "success",
    )

    return redirect(
        url_for(
            "company_admin.branch_view",
            branch_id=branch.id,
        )
    )


# ============================================================
# VIEW BRANCH EMPLOYEES
# ============================================================

@company_admin_bp.route(
    "/branches/<int:branch_id>/employees",
)
@company_permission_required("view_users")
def branch_employees(branch_id):

    branch = get_company_branch(branch_id)
    company = get_active_company()

    memberships = (
        BranchMembership.query
        .filter_by(
            branch_id=branch.id,
        )
        .order_by(
            BranchMembership.assigned_at.desc(),
        )
        .all()
    )


    active_branch_employee_ids = (
        db.session.query(
            BranchMembership.user_id
        )
        .filter(
            BranchMembership.branch_id == branch.id,
            BranchMembership.status == "active",
        )
    )

    eligible_employees = (
        User.query
        .join(
            CompanyMembership,
            CompanyMembership.user_id == User.id,
        )
        .filter(
            CompanyMembership.company_id == company.id,
            CompanyMembership.status == "active",
            User.is_active.is_(True),
            ~User.id.in_(active_branch_employee_ids),
        )
        .order_by(
            User.username.asc(),
        )
        .all()
    )
    return render_template(
        "company_admin/branch_employees.html",
        branch=branch,
        memberships=memberships,
        eligible_employees=eligible_employees,
    )


# ============================================================
# ASSIGN EMPLOYEE TO BRANCH
# ============================================================

@company_admin_bp.route(
    "/branches/<int:branch_id>/employees/assign",
    methods=["POST"],
)
@company_permission_required("manage_users")
def branch_employee_assign(branch_id):

    branch = get_company_branch(branch_id)

    if not branch.is_active:

        flash(
            "Employees cannot be assigned to an inactive branch.",
            "danger",
        )

        return redirect(
            url_for(
                "company_admin.branch_employees",
                branch_id=branch.id,
            )
        )

    user_id = request.form.get(
        "user_id",
        type=int,
    )

    if not user_id:

        flash(
            "Please select an employee.",
            "danger",
        )

        return redirect(
            url_for(
                "company_admin.branch_employees",
                branch_id=branch.id,
            )
        )

    employee = get_company_employee(user_id)

    if not employee.is_active:

        flash(
            "An inactive employee cannot be assigned to a branch.",
            "danger",
        )

        return redirect(
            url_for(
                "company_admin.branch_employees",
                branch_id=branch.id,
            )
        )

    existing = get_branch_membership(
        branch.id,
        employee.id,
    )

    if existing is not None:

        if existing.status == "active":

            flash(
                "This employee is already assigned to this branch.",
                "info",
            )

            return redirect(
                url_for(
                    "company_admin.branch_employees",
                    branch_id=branch.id,
                )
            )

        existing.status = "active"
        existing.assigned_at = datetime.now(timezone.utc)
        existing.assigned_by = current_user.id

    else:

        membership = BranchMembership(
            branch_id=branch.id,
            user_id=employee.id,
            status="active",
            assigned_by=current_user.id,
        )

        db.session.add(membership)

    try:

        db.session.commit()

    except IntegrityError:

        db.session.rollback()

        flash(
            "The employee could not be assigned. "
            "The assignment may already exist.",
            "danger",
        )

        return redirect(
            url_for(
                "company_admin.branch_employees",
                branch_id=branch.id,
            )
        )

    except Exception:

        db.session.rollback()

        flash(
            "The employee could not be assigned to this branch.",
            "danger",
        )

        return redirect(
            url_for(
                "company_admin.branch_employees",
                branch_id=branch.id,
            )
        )

    flash(
        f'"{employee.username}" was assigned to "{branch.name}".',
        "success",
    )

    return redirect(
        url_for(
            "company_admin.branch_employees",
            branch_id=branch.id,
        )
    )


# ============================================================
# REMOVE / SUSPEND EMPLOYEE BRANCH ASSIGNMENT
# ============================================================

@company_admin_bp.route(
    "/branches/<int:branch_id>/employees/<int:user_id>/remove",
    methods=["POST"],
)
@company_permission_required("manage_users")
def branch_employee_remove(branch_id, user_id):

    branch = get_company_branch(branch_id)

    membership = get_branch_membership(
        branch.id,
        user_id,
    )

    if membership is None:

        flash(
            "This employee does not have an assignment in this branch.",
            "warning",
        )

        return redirect(
            url_for(
                "company_admin.branch_employees",
                branch_id=branch.id,
            )
        )

    if membership.status != "active":

        flash(
            "This employee's branch assignment is already inactive.",
            "info",
        )

        return redirect(
            url_for(
                "company_admin.branch_employees",
                branch_id=branch.id,
            )
        )

    membership.status = "suspended"

    try:

        db.session.commit()

    except Exception:

        db.session.rollback()

        flash(
            "The employee's branch assignment could not be updated.",
            "danger",
        )

        return redirect(
            url_for(
                "company_admin.branch_employees",
                branch_id=branch.id,
            )
        )

    flash(
        "The employee's branch assignment has been suspended.",
        "success",
    )

    return redirect(
        url_for(
            "company_admin.branch_employees",
            branch_id=branch.id,
        )
    )


# ============================================================
# COMPANY MODULE SETTINGS
# ============================================================

@company_admin_bp.route(
    "/modules",
    methods=["GET", "POST"],
)
@company_permission_required("manage_company")
def company_modules():

    company = get_active_company()

    if request.method == "POST":

        production_enabled = (
            request.form.get("production_enabled") == "1"
        )

        company.production_enabled = production_enabled

        try:

            db.session.commit()

        except Exception:

            db.session.rollback()

            flash(
                "The company module settings could not be updated.",
                "danger",
            )

            return redirect(
                url_for("company_admin.company_modules")
            )

        if production_enabled:

            flash(
                "Production & Recipes has been enabled for this company.",
                "success",
            )

        else:

            flash(
                "Production & Recipes has been disabled for this company. "
                "Existing recipes and production records have been retained.",
                "warning",
            )

        return redirect(
            url_for("company_admin.company_modules")
        )

    return render_template(
        "company_admin/modules.html",
        company=company,
    )
