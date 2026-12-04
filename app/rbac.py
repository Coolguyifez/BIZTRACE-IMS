
from .extensions import db

from .models import (
    Company,
    User,
    Permission,
    Role,
    RolePermission,
    UserRole,
    CompanyMembership,
)


# ============================================================
# PERMISSIONS
# ============================================================

PERMISSIONS = [

    # DASHBOARD
    {
        "name": "view_dashboard",
        "description": "View the company dashboard.",
        "group": "Dashboard",
    },

    # PRODUCTS
    {
        "name": "view_products",
        "description": "View products.",
        "group": "Products",
    },
    {
        "name": "manage_products",
        "description": "Create, edit, and delete products.",
        "group": "Products",
    },

    # CATEGORIES
    {
        "name": "view_categories",
        "description": "View product categories.",
        "group": "Categories",
    },
    {
        "name": "manage_categories",
        "description": "Create, edit, and delete product categories.",
        "group": "Categories",
    },

    # INVENTORY
    {
        "name": "view_inventory",
        "description": "View inventory information.",
        "group": "Inventory",
    },
    {
        "name": "manage_inventory",
        "description": "Manage inventory and stock transactions.",
        "group": "Inventory",
    },

    # SALES
    {
        "name": "view_sales",
        "description": "View & create sales records. Also view services",
        "group": "Sales",
    },
    {
        "name": "manage_sales",
        "description": "Edit and manage sales. Also manage services, & view sales report.",
        "group": "Sales",
    },

    # PURCHASES
    {
        "name": "view_purchases",
        "description": "View purchase records.",
        "group": "Purchases",
    },
    {
        "name": "manage_purchases",
        "description": "Create, edit, and manage purchases.",
        "group": "Purchases",
    },

    # CUSTOMERS
    {
        "name": "view_customers",
        "description": "View customers.",
        "group": "Customers",
    },
    {
        "name": "manage_customers",
        "description": "Create, edit, and delete customers.",
        "group": "Customers",
    },

    # SUPPLIERS
    {
        "name": "view_suppliers",
        "description": "View suppliers.",
        "group": "Suppliers",
    },
    {
        "name": "manage_suppliers",
        "description": "Create, edit, and delete suppliers.",
        "group": "Suppliers",
    },

    # EXPENSES
    {
        "name": "view_expenses",
        "description": "View business expenses.",
        "group": "Expenses",
    },
    {
        "name": "manage_expenses",
        "description": "Create, edit, and manage expenses.",
        "group": "Expenses",
    },

    # PAYMENTS
    {
        "name": "view_payments",
        "description": "View payments.",
        "group": "Payments",
    },
    {
        "name": "manage_payments",
        "description": "Create and manage payments.",
        "group": "Payments",
    },

    # RECEIVABLES
    {
        "name": "view_receivables",
        "description": "View receivables.",
        "group": "Receivables",
    },
    {
        "name": "manage_receivables",
        "description": "Manage receivables.",
        "group": "Receivables",
    },

    # CASH DEPOSITS
    {
        "name": "view_cash_deposits",
        "description": "View cash deposit records.",
        "group": "Cash Deposits",
    },
    {
        "name": "manage_cash_deposits",
        "description": "Create and manage cash deposits.",
        "group": "Cash Deposits",
    },

    # PAYABLES
    {
        "name": "view_payables",
        "description": "View payables.",
        "group": "Payables",
    },
    {
        "name": "manage_payables",
        "description": "Manage payables.",
        "group": "Payables",
    },

    # PRODUCTION
    {
        "name": "view_production",
        "description": "View production information.",
        "group": "Production",
    },
    {
        "name": "manage_production",
        "description": "Manage production operations.",
        "group": "Production",
    },

    # REPORTS
    {
        "name": "view_reports",
        "description": "View business reports.",
        "group": "Reports",
    },

    # USERS
    {
        "name": "view_users",
        "description": "View company users.",
        "group": "Users",
    },
    {
        "name": "manage_users",
        "description": "Create, edit, deactivate, and manage company users.",
        "group": "Users",
    },

    # COMPANY
    {
        "name": "view_company",
        "description": "View company information.",
        "group": "Company",
    },
    {
        "name": "manage_company",
        "description": "Manage company information and settings.",
        "group": "Company",
    },

    # STOREFRONT
    {
        "name": "view_storefront_orders",
        "description": "View online storefront orders.",
        "group": "Storefront",
    },
    {
        "name": "manage_storefront_orders",
        "description": "Confirm, process, update, and cancel storefront orders.",
        "group": "Storefront",
    },
    {
        "name": "manage_storefront_delivery",
        "description": "Quote delivery fees, manage dispatch, and update delivery status.",
        "group": "Storefront",
    },
    {
        "name": "record_storefront_payments",
        "description": "Record and manage storefront order payments.",
        "group": "Storefront",
    },
    {
        "name": "manage_storefront_settings",
        "description": "Manage public storefront settings and configuration.",
        "group": "Storefront",
    },

    # ATTENDANCE
    {
        "name": "view_attendance",
        "description": "View staff attendance records and reports.",
        "group": "Attendance",
    },
    {
        "name": "manage_attendance",
        "description": "Manage attendance settings, staff enrollment, shifts, and corrections.",
        "group": "Attendance",
    },

]


# ============================================================
# DEFAULT ROLES
# ============================================================

DEFAULT_ROLES = {

    "Company Administrator": {
        "description": (
            "Full access to all company operations and administration."
        ),
        "permissions": [
            permission["name"]
            for permission in PERMISSIONS
        ],
    },

    "Sales Manager": {
        "description": (
            "Manage sales operations and customer records."
        ),
        "permissions": [
            "view_dashboard",
            "view_products",
            "view_inventory",
            "view_sales",
            "manage_sales",
            "view_customers",
            "manage_customers",
            "view_reports",
            "view_storefront_orders",
            "manage_storefront_orders",
            "manage_storefront_delivery",
            "record_storefront_payments",
            "view_attendance",

        ],
    },

    "Sales Staff": {
        "description": (
            "Handle day-to-day sales operations."
        ),
        "permissions": [
            "view_dashboard",
            "view_products",
            "view_sales",
            "view_customers",
            "manage_customers",
            "view_storefront_orders",
            "manage_storefront_orders",
            "view_attendance",
        ],
    },

    "Inventory Manager": {
        "description": (
            "Manage products, categories, and inventory."
        ),
        "permissions": [
            "view_dashboard",
            "view_products",
            "manage_products",
            "view_categories",
            "manage_categories",
            "view_inventory",
            "manage_inventory",
            "view_purchases",
            "view_suppliers",
            "view_reports",
            "view_attendance",
        ],
    },

    "Inventory Staff": {
        "description": (
            "Handle inventory operations."
        ),
        "permissions": [
            "view_dashboard",
            "view_products",
            "view_categories",
            "view_inventory",
            "manage_inventory",
            "view_attendance",
        ],
    },

    "Purchase Manager": {
        "description": (
            "Manage purchases and supplier operations."
        ),
        "permissions": [
            "view_dashboard",
            "view_products",
            "view_inventory",
            "view_purchases",
            "manage_purchases",
            "view_suppliers",
            "manage_suppliers",
            "view_reports",
            "view_attendance",
        ],
    },

    "Purchase Staff": {
        "description": (
            "Handle day-to-day purchasing operations."
        ),
        "permissions": [
            "view_dashboard",
            "view_products",
            "view_inventory",
            "view_purchases",
            "manage_purchases",
            "view_suppliers",
            "view_attendance",
        ],
    },

    "Accountant": {
        "description": (
            "Manage financial records and financial operations."
        ),
        "permissions": [
            "view_dashboard",
            "view_sales",
            "view_purchases",
            "view_expenses",
            "manage_expenses",
            "view_payments",
            "manage_payments",
            "view_cash_deposits",
            "manage_cash_deposits",
            "view_receivables",
            "manage_receivables",
            "view_payables",
            "manage_payables",
            "view_reports",
            "view_storefront_orders",
            "record_storefront_payments",
            "view_attendance",
        ],
    },

    "Production Manager": {
        "description": (
            "Manage production operations."
        ),
        "permissions": [
            "view_dashboard",
            "view_products",
            "view_inventory",
            "view_production",
            "manage_production",
            "view_reports",
            "view_attendance",
        ],
    },

    "Production Staff": {
        "description": (
            "Handle production operations."
        ),
        "permissions": [
            "view_dashboard",
            "view_products",
            "view_inventory",
            "view_production",
            "manage_production",
            "view_attendance",
        ],
    },

    "Viewer": {
        "description": "Visitor.",
        "permissions": [
            "view_dashboard",
            "view_users",
            "view_production",
            "view_reports",
        ],
    },
}


# ============================================================
# CONSTANTS
# ============================================================

COMPANY_ADMIN_ROLE_NAME = "Company Administrator"


# ============================================================
# COMPANY MEMBERSHIP HELPERS
# ============================================================

def get_company_membership(user, company):
    """
    Get an active membership for a user in a company.
    """

    if user is None or company is None:
        return None

    if not user.is_active:
        return None

    if not company.is_active:
        return None

    return CompanyMembership.query.filter_by(
        user_id=user.id,
        company_id=company.id,
        status="active",
    ).first()


# ============================================================
# ENSURE COMPANY MEMBERSHIP
# ============================================================

def ensure_company_membership(
    user,
    company,
    is_owner=False,
):
    """
    Ensure that a user has an active company membership.

    Ownership is only granted when explicitly requested.
    Existing inactive memberships are not automatically reactivated.

    Does not commit.
    """

    if user is None or company is None:
        raise ValueError(
            "User and company are required."
        )

    if not user.is_active:
        raise ValueError(
            "Inactive users cannot be added to a company."
        )

    if not company.is_active:
        raise ValueError(
            "Cannot create membership in an inactive company."
        )

    membership = CompanyMembership.query.filter_by(
        user_id=user.id,
        company_id=company.id,
    ).first()

    if membership is None:

        membership = CompanyMembership(
            user_id=user.id,
            company_id=company.id,
            is_owner=bool(is_owner),
            status="active",
        )

        db.session.add(membership)

    else:

        if membership.status != "active":
            raise ValueError(
                "This user's membership in the company is not active."
            )

        # Only explicitly grant ownership.
        # Never automatically revoke existing ownership.
        if is_owner:
            membership.is_owner = True

    db.session.flush()

    return membership


# ============================================================
# SEED GLOBAL PERMISSIONS
# ============================================================

def seed_permissions():
    """
    Create and synchronize all global permissions.

    Existing permissions are not duplicated.
    Does not commit.
    """

    created = 0
    updated = 0

    for data in PERMISSIONS:

        permission = Permission.query.filter_by(
            name=data["name"]
        ).first()

        # ----------------------------------------------------
        # CREATE
        # ----------------------------------------------------

        if permission is None:

            permission = Permission(
                name=data["name"],
                description=data["description"],
                permission_group=data["group"],
            )

            db.session.add(permission)

            created += 1

            continue

        # ----------------------------------------------------
        # UPDATE
        # ----------------------------------------------------

        changed = False

        if permission.description != data["description"]:
            permission.description = data["description"]
            changed = True

        if permission.permission_group != data["group"]:
            permission.permission_group = data["group"]
            changed = True

        if changed:
            updated += 1

    db.session.flush()

    return {
        "created": created,
        "updated": updated,
    }


# ============================================================
# GET PERMISSION MAP
# ============================================================

def get_permission_map():
    """
    Return all permissions indexed by permission name.
    """

    permissions = Permission.query.all()

    return {
        permission.name: permission
        for permission in permissions
    }


# ============================================================
# CREATE / SYNCHRONIZE COMPANY ROLE
# ============================================================

def create_company_role(
    company,
    role_name,
    description,
    permission_names,
    permission_map=None,
):
    """
    Create or synchronize a company role.

    - Creates missing roles.
    - Updates descriptions of active roles.
    - Preserves inactive roles.
    - Adds missing default permissions.
    - Preserves existing custom permissions.
    - Never commits independently.
    """

    if company is None:
        raise ValueError("Company is required.")

    if not company.is_active:
        raise ValueError(
            "Cannot synchronize roles for an inactive company."
        )

    if not role_name:
        raise ValueError("Role name is required.")

    if permission_map is None:
        permission_map = get_permission_map()

    role = Role.query.filter_by(
        company_id=company.id,
        name=role_name,
    ).first()

    # --------------------------------------------------------
    # CREATE ROLE
    # --------------------------------------------------------

    if role is None:

        role = Role(
            company_id=company.id,
            name=role_name,
            description=description,
            is_system_role=False,
            is_active=True,
        )

        db.session.add(role)
        db.session.flush()

    else:

        # Never automatically reactivate a disabled role.
        if not role.is_active:
            return role

        if role.description != description:
            role.description = description

    # --------------------------------------------------------
    # ATTACH MISSING DEFAULT PERMISSIONS
    # --------------------------------------------------------

    for permission_name in permission_names:

        permission = permission_map.get(permission_name)

        if permission is None:
            raise ValueError(
                f"Permission '{permission_name}' "
                f"does not exist in the permission catalogue."
            )

        existing = RolePermission.query.filter_by(
            role_id=role.id,
            permission_id=permission.id,
        ).first()

        if existing:
            continue

        db.session.add(
            RolePermission(
                role_id=role.id,
                permission_id=permission.id,
            )
        )

    return role


# ============================================================
# SEED COMPANY ROLES
# ============================================================

def seed_company_roles(
    company,
    seed_global_permissions=True,
):
    """
    Create or synchronize all default roles for one company.

    Ensures:
        1. Company is valid and active.
        2. Global permissions exist when requested.
        3. Company-specific roles exist.
        4. Default role permissions are attached.

    Does not commit.
    """

    if company is None:
        raise ValueError("Company is required.")

    if not company.is_active:
        raise ValueError(
            "Cannot seed roles for an inactive company."
        )

    # --------------------------------------------------------
    # ENSURE GLOBAL PERMISSIONS
    # --------------------------------------------------------

    if seed_global_permissions:
        seed_permissions()

    permission_map = get_permission_map()

    # --------------------------------------------------------
    # CREATE / SYNCHRONIZE COMPANY ROLES
    # --------------------------------------------------------

    roles = {}

    for role_name, role_data in DEFAULT_ROLES.items():

        role = create_company_role(
            company=company,
            role_name=role_name,
            description=role_data["description"],
            permission_names=role_data["permissions"],
            permission_map=permission_map,
        )

        if role is None:
            raise RuntimeError(
                f"Failed to create company role: {role_name}"
            )

        if role.company_id != company.id:
            raise RuntimeError(
                f"Role {role_name} belongs to another company."
            )

        roles[role_name] = role

    db.session.flush()

    return roles


# ============================================================
# ASSIGN ROLE TO USER
# ============================================================

def assign_role_to_user(
    user,
    role,
    assigned_by=None,
):
    """
    Assign a company-specific role to a user.

    Requires an active CompanyMembership.
    The assigning user, when supplied, must also have
    active membership in the same company.

    Does not commit.
    """

    if user is None:
        raise ValueError("User is required.")

    if role is None:
        raise ValueError("Role is required.")

    if not user.is_active:
        raise ValueError(
            "Cannot assign a role to an inactive user."
        )

    if role.company_id is None:
        raise ValueError(
            "A company-specific role is required."
        )

    if not role.is_active:
        raise ValueError(
            "Cannot assign an inactive role."
        )

    # --------------------------------------------------------
    # LOAD ROLE'S COMPANY
    # --------------------------------------------------------

    company = db.session.get(
        Company,
        role.company_id,
    )

    if company is None:
        raise ValueError(
            "The company associated with this role does not exist."
        )

    if not company.is_active:
        raise ValueError(
            "Cannot assign roles in an inactive company."
        )

    # --------------------------------------------------------
    # VERIFY USER COMPANY MEMBERSHIP
    # --------------------------------------------------------

    membership = get_company_membership(
        user,
        company,
    )

    if membership is None:
        raise ValueError(
            "The user must have an active membership in this company "
            "before a role can be assigned."
        )

    # --------------------------------------------------------
    # VERIFY ASSIGNING USER
    # --------------------------------------------------------

    if assigned_by is not None:

        if not assigned_by.is_active:
            raise ValueError(
                "The assigning user is inactive."
            )

        assigned_by_membership = get_company_membership(
            assigned_by,
            company,
        )

        if assigned_by_membership is None:
            raise ValueError(
                "The assigning user must have active membership "
                "in the same company."
            )

    # --------------------------------------------------------
    # CHECK EXISTING ROLE ASSIGNMENT
    # --------------------------------------------------------

    existing = UserRole.query.filter_by(
        user_id=user.id,
        role_id=role.id,
    ).first()

    if existing:
        return existing

    # --------------------------------------------------------
    # CREATE ROLE ASSIGNMENT
    # --------------------------------------------------------

    user_role = UserRole(
        user_id=user.id,
        role_id=role.id,
        assigned_by=(
            assigned_by.id
            if assigned_by is not None
            else None
        ),
    )

    db.session.add(user_role)

    db.session.flush()

    return user_role


# ============================================================
# DETECT COMPANY ADMINISTRATOR
# ============================================================

def is_company_administrator(
    user,
    company=None,
):
    """
    Determine whether a user is a Company Administrator
    in a specific company.
    """

    if user is None or not user.is_active:
        return False

    # --------------------------------------------------------
    # BACKWARD COMPATIBILITY
    # --------------------------------------------------------

    # New multi-company code should always supply company.
    if company is None:

        if not user.company_id:
            return False

        company = db.session.get(
            Company,
            user.company_id,
        )

    if company is None or not company.is_active:
        return False

    # --------------------------------------------------------
    # VERIFY ACTIVE COMPANY MEMBERSHIP
    # --------------------------------------------------------

    membership = get_company_membership(
        user,
        company,
    )

    if membership is None:
        return False

    # --------------------------------------------------------
    # VERIFY COMPANY-SPECIFIC ADMIN ROLE
    # --------------------------------------------------------

    assignment = (
        UserRole.query
        .join(
            Role,
            UserRole.role_id == Role.id,
        )
        .filter(
            UserRole.user_id == user.id,
            Role.company_id == company.id,
            Role.name == COMPANY_ADMIN_ROLE_NAME,
            Role.is_active.is_(True),
        )
        .first()
    )

    return assignment is not None


# ============================================================
# GET COMPANY ADMINISTRATORS
# ============================================================

def get_company_administrators(company):
    """
    Return active Company Administrators for a company.

    Supports:
        1. New company-specific UserRole assignments.
        2. Legacy User.role records during migration.

    Suspended memberships are excluded.
    """

    if company is None or not company.is_active:
        return []

    administrators = {}

    # --------------------------------------------------------
    # NEW COMPANY-SPECIFIC ROLE ASSIGNMENTS
    # --------------------------------------------------------

    assigned_users = (
        User.query
        .join(
            UserRole,
            UserRole.user_id == User.id,
        )
        .join(
            Role,
            Role.id == UserRole.role_id,
        )
        .join(
            CompanyMembership,
            (
                CompanyMembership.user_id == User.id
            ) & (
                CompanyMembership.company_id == company.id
            ),
        )
        .filter(
            User.is_active.is_(True),
            Role.company_id == company.id,
            Role.name == COMPANY_ADMIN_ROLE_NAME,
            Role.is_active.is_(True),
            CompanyMembership.status == "active",
        )
        .distinct()
        .all()
    )

    for user in assigned_users:
        administrators[user.id] = user

    # --------------------------------------------------------
    # LEGACY ADMINISTRATORS
    # --------------------------------------------------------

    legacy_users = User.query.filter_by(
        company_id=company.id,
        role=COMPANY_ADMIN_ROLE_NAME,
        is_active=True,
    ).all()

    for user in legacy_users:

        membership = CompanyMembership.query.filter_by(
            user_id=user.id,
            company_id=company.id,
        ).first()

        # Include legacy users who have no membership yet.
        if membership is None:
            administrators[user.id] = user

        elif membership.status == "active":
            administrators[user.id] = user

    return list(administrators.values())


# ============================================================
# ENSURE COMPANY ADMIN ROLE
# ============================================================

def ensure_company_admin_role(
    user,
    company,
    assigned_by=None,
):
    """
    Ensure a user has:
        1. Active company membership.
        2. Company Administrator role.
        3. Company Administrator permissions.
        4. UserRole assignment.

    Does not automatically grant company ownership.
    Does not commit.
    """

    if user is None:
        return None

    if company is None:
        return None

    if not user.is_active:
        raise RuntimeError(
            "Cannot assign administrator role to an inactive user."
        )

    if not company.is_active:
        raise RuntimeError(
            "Cannot assign administrator role to an inactive company."
        )

    # --------------------------------------------------------
    # ENSURE COMPANY MEMBERSHIP
    # --------------------------------------------------------

    membership = ensure_company_membership(
        user=user,
        company=company,
        is_owner=False,
    )

    if membership is None or not membership.is_active:
        raise RuntimeError(
            "An active company membership is required."
        )

    # --------------------------------------------------------
    # UPDATE LEGACY ROLE FIELD
    # --------------------------------------------------------

    if user.company_id == company.id:
        user.role = COMPANY_ADMIN_ROLE_NAME

    # --------------------------------------------------------
    # CREATE / SYNCHRONIZE COMPANY ROLES
    # --------------------------------------------------------

    roles = seed_company_roles(
        company=company,
        seed_global_permissions=True,
    )

    admin_role = roles.get(
        COMPANY_ADMIN_ROLE_NAME
    )

    if admin_role is None:
        raise RuntimeError(
            "Company Administrator role could not be created."
        )

    if admin_role.company_id != company.id:
        raise RuntimeError(
            "Company Administrator role belongs to another company."
        )

    if not admin_role.is_active:
        raise RuntimeError(
            "Company Administrator role is inactive."
        )

    # --------------------------------------------------------
    # ASSIGN ADMIN ROLE
    # --------------------------------------------------------

    user_role = assign_role_to_user(
        user=user,
        role=admin_role,
        assigned_by=assigned_by,
    )

    if user_role is None:
        raise RuntimeError(
            "Company Administrator role assignment failed."
        )

    db.session.flush()

    return user_role


# ============================================================
# INITIALIZE COMPANY RBAC
# ============================================================

def initialize_company_rbac(
    company,
    administrator=None,
    assigned_by=None,
):
    """
    Initialize all RBAC records for a company.

    Creates:
        1. Global permissions.
        2. Company-specific roles.
        3. RolePermissions.
        4. UserRole for the Company Administrator.

    Does not commit.
    """

    if company is None:
        raise ValueError(
            "Company is required."
        )

    if not company.is_active:
        raise ValueError(
            "Cannot initialize RBAC for an inactive company."
        )

    # --------------------------------------------------------
    # CREATE / SYNCHRONIZE COMPANY ROLES
    # --------------------------------------------------------

    roles = seed_company_roles(
        company=company,
        seed_global_permissions=True,
    )

    if not roles:
        raise RuntimeError(
            "Company roles could not be initialized."
        )

    # --------------------------------------------------------
    # ENSURE COMPANY ADMINISTRATOR ROLE
    # --------------------------------------------------------

    if administrator is not None:

        if not administrator.is_active:
            raise ValueError(
                "Cannot initialize RBAC for an inactive administrator."
            )

        user_role = ensure_company_admin_role(
            user=administrator,
            company=company,
            assigned_by=assigned_by,
        )

        if user_role is None:
            raise RuntimeError(
                "Company Administrator role assignment failed."
            )

    db.session.flush()

    return roles


# ============================================================
# SYNCHRONIZE ONE COMPANY
# ============================================================

def sync_company_roles(
    company,
    seed_global_permissions=True,
):
    """
    Synchronize RBAC records for one company.

    - Optionally seeds global permissions.
    - Ensures company-specific default roles exist.
    - Adds missing default role permissions.
    - Preserves custom permissions.
    - Does not reactivate inactive roles.
    - Ensures eligible Company Administrators have
      the correct company-specific role.
    - Does not commit.
    """

    if company is None:
        raise ValueError(
            "Company is required for RBAC synchronization."
        )

    if not company.is_active:
        raise ValueError(
            "Cannot synchronize RBAC for an inactive company."
        )

    # --------------------------------------------------------
    # SEED GLOBAL PERMISSIONS WHEN REQUESTED
    # --------------------------------------------------------

    permission_result = {
        "created": 0,
        "updated": 0,
    }

    if seed_global_permissions:
        permission_result = seed_permissions()

    permission_map = get_permission_map()

    # --------------------------------------------------------
    # COUNT MISSING DEFAULT ROLES
    # --------------------------------------------------------

    roles_created = 0

    for role_name in DEFAULT_ROLES:

        existing_role = Role.query.filter_by(
            company_id=company.id,
            name=role_name,
        ).first()

        if existing_role is None:
            roles_created += 1

    # --------------------------------------------------------
    # COUNT MISSING DEFAULT PERMISSIONS
    # --------------------------------------------------------

    added_permissions = 0

    for role_name, role_data in DEFAULT_ROLES.items():

        existing_role = Role.query.filter_by(
            company_id=company.id,
            name=role_name,
        ).first()

        # Do not modify or count permissions for inactive roles.
        if existing_role is not None and not existing_role.is_active:
            continue

        for permission_name in role_data["permissions"]:

            permission = permission_map.get(permission_name)

            if permission is None:
                raise ValueError(
                    f"Permission '{permission_name}' "
                    f"does not exist in the permission catalogue."
                )

            if existing_role is None:
                added_permissions += 1
                continue

            existing_permission = RolePermission.query.filter_by(
                role_id=existing_role.id,
                permission_id=permission.id,
            ).first()

            if existing_permission is None:
                added_permissions += 1

    # --------------------------------------------------------
    # CREATE / SYNCHRONIZE COMPANY ROLES
    # --------------------------------------------------------

    roles = seed_company_roles(
        company=company,
        seed_global_permissions=False,
    )

    # --------------------------------------------------------
    # VERIFY COMPANY ADMINISTRATOR ROLE
    # --------------------------------------------------------

    admin_role = roles.get(
        COMPANY_ADMIN_ROLE_NAME
    )

    if admin_role is None:
        raise RuntimeError(
            "Company Administrator role could not be created."
        )

    if admin_role.company_id != company.id:
        raise RuntimeError(
            "Company Administrator role belongs to another company."
        )

    if not admin_role.is_active:
        raise RuntimeError(
            "Company Administrator role is inactive. "
            "It must be reviewed and reactivated explicitly."
        )

    # --------------------------------------------------------
    # SYNCHRONIZE COMPANY ADMINISTRATORS
    # --------------------------------------------------------

    administrators = get_company_administrators(
        company
    )

    assigned_users = 0

    for administrator in administrators:

        if not administrator.is_active:
            continue

        membership = ensure_company_membership(
            user=administrator,
            company=company,
            is_owner=False,
        )

        if membership is None or not membership.is_active:
            raise RuntimeError(
                f"Could not establish active company membership "
                f"for administrator {administrator.id}."
            )

        existing_assignment = UserRole.query.filter_by(
            user_id=administrator.id,
            role_id=admin_role.id,
        ).first()

        assignment = assign_role_to_user(
            user=administrator,
            role=admin_role,
        )

        if assignment is None:
            raise RuntimeError(
                f"Could not assign Company Administrator role "
                f"to user {administrator.id}."
            )

        if existing_assignment is None:
            assigned_users += 1

    # --------------------------------------------------------
    # FLUSH CHANGES
    # --------------------------------------------------------

    db.session.flush()

    return {
        "company_id": company.id,

        "company_name": getattr(
            company,
            "name",
            f"Company {company.id}",
        ),

        "roles_created": roles_created,

        "permissions_created": permission_result["created"],

        "permissions_updated": permission_result["updated"],

        "added_permissions": added_permissions,

        "users_assigned": assigned_users,
    }


# ============================================================
# SYNCHRONIZE ALL COMPANIES
# ============================================================

def sync_all_company_roles():
    """
    Synchronize RBAC for every active company.

    - Seeds global permissions exactly once.
    - Synchronizes every active company's default roles.
    - Adds missing default role permissions.
    - Assigns Company Administrator roles to eligible users.
    - Preserves custom permissions.
    - Does not reactivate inactive roles.
    - Commits once after all companies succeed.
    - Rolls back everything if synchronization fails.
    """

    try:

        # ----------------------------------------------------
        # SEED GLOBAL PERMISSIONS ONCE
        # ----------------------------------------------------

        permission_result = seed_permissions()

        # ----------------------------------------------------
        # GET ACTIVE COMPANIES
        # ----------------------------------------------------

        companies = Company.query.filter_by(
            is_active=True
        ).order_by(
            Company.id.asc()
        ).all()

        results = []

        total_roles_created = 0
        total_added_permissions = 0
        total_assigned_users = 0

        # ----------------------------------------------------
        # SYNCHRONIZE EACH COMPANY
        # ----------------------------------------------------

        for company in companies:

            result = sync_company_roles(
                company=company,
                seed_global_permissions=False,
            )

            results.append(result)

            total_roles_created += result["roles_created"]

            total_added_permissions += (
                result["added_permissions"]
            )

            total_assigned_users += (
                result["users_assigned"]
            )

        # ----------------------------------------------------
        # COMMIT ALL CHANGES
        # ----------------------------------------------------

        db.session.commit()

        return {
            "permissions_created": (
                permission_result["created"]
            ),

            "permissions_updated": (
                permission_result["updated"]
            ),

            "companies": len(companies),

            "roles_created": total_roles_created,

            "permissions_attached": total_added_permissions,

            "users_assigned": total_assigned_users,

            "company_results": results,
        }

    except Exception:

        db.session.rollback()

        raise


# ============================================================
# SEED ALL RBAC
# ============================================================

def seed_all_rbac():
    """
    Complete RBAC initialization.

    Safe to run repeatedly.

    Synchronizes:
        1. Global permissions.
        2. Company-specific roles.
        3. Role permissions.
        4. Company Administrator assignments.

    Only active companies and eligible users are processed.
    """

    try:

        result = sync_all_company_roles()

        return {
            "permissions_created": (
                result["permissions_created"]
            ),

            "permissions_updated": (
                result["permissions_updated"]
            ),

            "companies": result["companies"],

            "roles_created": result["roles_created"],

            "permissions_attached": (
                result["permissions_attached"]
            ),

            "users_assigned": (
                result["users_assigned"]
            ),

            "company_results": (
                result["company_results"]
            ),
        }

    except Exception:

        db.session.rollback()

        raise
