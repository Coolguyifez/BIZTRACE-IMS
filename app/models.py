from datetime import datetime, timezone
from uuid import uuid4
from decimal import Decimal

from flask_login import UserMixin
from flask import g, has_request_context
from werkzeug.security import generate_password_hash, check_password_hash

from .extensions import db


# =========================================================
# COMPANY
# =========================================================

class Company(db.Model):
    __tablename__ = "companies"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    qr_code = db.Column(
        db.String(32),
        unique=True,
        nullable=False,
        default=lambda: uuid4().hex
    )

    name = db.Column(
        db.String(150),
        nullable=False
    )

    is_active = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )


    email = db.Column(
        db.String(150),
        nullable=True
    )

    phone = db.Column(
        db.String(50),
        nullable=True
    )

    address = db.Column(
        db.String(250),
        nullable=True
    )

    production_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=db.false()
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc)
    )

    memberships = db.relationship(
        "CompanyMembership",
        back_populates="company",
        lazy=True,
        cascade="all, delete-orphan"
    )



    branches = db.relationship(
        "Branch",
        back_populates="company",
        lazy=True,
        cascade="all, delete-orphan"
    )

    categories = db.relationship(
        "Category",
        backref="company",
        lazy=True,
        cascade="all, delete-orphan"
    )

    products = db.relationship(
        "Product",
        backref="company",
        lazy=True,
        cascade="all, delete-orphan"
    )

    customers = db.relationship(
        "Customer",
        backref="company",
        lazy=True,
        cascade="all, delete-orphan"
    )

    suppliers = db.relationship(
        "Supplier",
        backref="company",
        lazy=True,
        cascade="all, delete-orphan"
    )

    inventory_transactions = db.relationship(
        "InventoryTransaction",
        backref="company",
        lazy=True,
        cascade="all, delete-orphan"
    )

    roles = db.relationship(
        "Role",
        back_populates="company",
        lazy=True,
        cascade="all, delete-orphan"
    )

    def __repr__(self):
        return f"<Company {self.name}>"



# ============================================================
# RBAC — PERMISSIONS
# ============================================================

class Permission(db.Model):
    __tablename__ = "permissions"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    name = db.Column(
        db.String(100),
        unique=True,
        nullable=False
    )

    description = db.Column(
        db.String(255),
        nullable=True
    )

    permission_group = db.Column(
        db.String(50),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc)
    )

    role_permissions = db.relationship(
        "RolePermission",
        back_populates="permission",
        cascade="all, delete-orphan"
    )

    def __repr__(self):
        return f"<Permission {self.name}>"



# ============================================================
# RBAC — ROLES
# ============================================================

class Role(db.Model):
    __tablename__ = "roles"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=True
    )

    name = db.Column(
        db.String(100),
        nullable=False
    )

    description = db.Column(
        db.String(255),
        nullable=True
    )

    is_system_role = db.Column(
        db.Boolean,
        default=False,
        nullable=False
    )

    is_active = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc)
    )

    company = db.relationship(
        "Company",
        back_populates="roles"
    )

    role_permissions = db.relationship(
        "RolePermission",
        back_populates="role",
        cascade="all, delete-orphan"
    )

    user_roles = db.relationship(
        "UserRole",
        back_populates="role",
        cascade="all, delete-orphan"
    )

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "name",
            name="uq_company_role_name"
        ),
    )

    def __repr__(self):
        return f"<Role {self.name}>"


# ============================================================
# RBAC — ROLE PERMISSIONS
# ============================================================

class RolePermission(db.Model):
    __tablename__ = "role_permissions"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    role_id = db.Column(
        db.Integer,
        db.ForeignKey("roles.id"),
        nullable=False
    )

    permission_id = db.Column(
        db.Integer,
        db.ForeignKey("permissions.id"),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc)
    )

    role = db.relationship(
        "Role",
        back_populates="role_permissions"
    )

    permission = db.relationship(
        "Permission",
        back_populates="role_permissions"
    )

    __table_args__ = (
        db.UniqueConstraint(
            "role_id",
            "permission_id",
            name="uq_role_permission"
        ),
    )

# ============================================================
# RBAC — USER ROLES
# ============================================================

class UserRole(db.Model):
    __tablename__ = "user_roles"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )

    role_id = db.Column(
        db.Integer,
        db.ForeignKey("roles.id"),
        nullable=False
    )

    assigned_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc)
    )

    assigned_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    user = db.relationship(
        "User",
        foreign_keys=[user_id],
        back_populates="user_roles"
    )

    role = db.relationship(
        "Role",
        back_populates="user_roles"
    )

    assigned_by_user = db.relationship(
        "User",
        foreign_keys=[assigned_by]
    )

    __table_args__ = (
        db.UniqueConstraint(
            "user_id",
            "role_id",
            name="uq_user_role"
        ),
    )

    def __repr__(self):
        return f"<UserRole user={self.user_id} role={self.role_id}>"


# =========================================================
# USER
# =========================================================

class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=True
    )

    username = db.Column(
        db.String(80),
        nullable=False
    )

    email = db.Column(
        db.String(150),
        unique=True,
        nullable=False
    )

    email_verified = db.Column(
        db.Boolean,
        default=False,
        nullable=False
    )

    email_verified_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )


    password_hash = db.Column(
        db.String(255),
        nullable=False
    )

    role = db.Column(
        db.String(50),
        default="Staff",
        nullable=False
    )

    is_active = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )

    theme = db.Column(
        db.String(20),
        default="system",
        nullable=False
    )

    notification_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    browser_notification_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    email_notification_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    sound_notification_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    success_sound_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    system_sound_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )


    error_sound_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    low_stock_sound_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    gross_loss_sound_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    net_loss_sound_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc)
    )

    user_roles = db.relationship(
        "UserRole",
        foreign_keys="UserRole.user_id",
        back_populates="user",
        cascade="all, delete-orphan",
        lazy=True
    )

    company = db.relationship(
        "Company",
        foreign_keys=[company_id],
        backref=db.backref(
            "legacy_users",
            lazy=True
        )
    )


    company_memberships = db.relationship(
        "CompanyMembership",
        back_populates="user",
        lazy=True,
        cascade="all, delete-orphan"
    )

    branch_memberships = db.relationship(
        "BranchMembership",
        foreign_keys="BranchMembership.user_id",
        back_populates="user",
        lazy=True,
        cascade="all, delete-orphan"
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(
            self.password_hash,
            password
        )

    @property
    def is_system_admin(self):
        return (
                self.role == "System Administrator"
                and self.company_id is None
        )

    @property
    def is_company_admin(self):
        return (
                self.role == "Company Administrator"
                and self.company_id is not None
        )

    def has_permission(self, permission_name, company=None):
        """
        Check whether the user has a permission within a specific company.

        Active System Administrators have unrestricted access.
        Other users require active membership in the selected company.
        """

        # Inactive users must never receive permission.
        if not self.is_active:
            return False

        # Active System Administrators have global access.
        if self.is_system_admin:
            return True

        # Resolve the selected company.
        if company is None and has_request_context():
            company = getattr(g, "current_company", None)

        # Temporary backward compatibility.
        if company is None:
            company = self.company_id

        company_id = getattr(company, "id", company)

        if company_id is None:
            return False

        # Verify that the company exists and is active.
        company_record = db.session.get(
            Company,
            company_id
        )

        if company_record is None or not company_record.is_active:
            return False

        # Verify active company membership.
        membership_exists = (
            CompanyMembership.query
            .filter_by(
                user_id=self.id,
                company_id=company_id,
                status="active"
            )
            .first()
        )

        if membership_exists is None:
            return False

        # Check permissions through roles belonging to this company.
        permission_exists = (
            db.session.query(Permission.id)
            .join(
                RolePermission,
                RolePermission.permission_id == Permission.id
            )
            .join(
                Role,
                Role.id == RolePermission.role_id
            )
            .join(
                UserRole,
                UserRole.role_id == Role.id
            )
            .filter(
                UserRole.user_id == self.id,
                Permission.name == permission_name,
                Role.is_active.is_(True),
                Role.company_id == company_id
            )
            .first()
        )

        return permission_exists is not None

    def has_any_permission(self, *permission_names, company=None):
        """
        Return True if the user has at least one supplied permission.
        """

        if not self.is_active:
            return False

        return any(
            self.has_permission(
                permission,
                company=company
            )
            for permission in permission_names
        )

    def has_all_permissions(self, *permission_names, company=None):
        """
        Return True only if the user has every supplied permission.
        """

        if not self.is_active:
            return False

        return all(
            self.has_permission(
                permission,
                company=company
            )
            for permission in permission_names
        )

    def __repr__(self):
        return f"<User {self.username}>"



# =========================================================
# COMPANY MEMBERSHIP
# One user can belong to multiple companies.
# =========================================================

class CompanyMembership(db.Model):
    __tablename__ = "company_memberships"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
        index=True
    )

    # Owner of the company account.
    is_owner = db.Column(
        db.Boolean,
        default=False,
        nullable=False
    )

    # active, suspended, pending
    status = db.Column(
        db.String(20),
        default="active",
        nullable=False,
        index=True
    )

    joined_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    company = db.relationship(
        "Company",
        back_populates="memberships"
    )

    user = db.relationship(
        "User",
        back_populates="company_memberships"
    )

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "user_id",
            name="uq_company_membership_user"
        ),
    )

    @property
    def is_active(self):
        return self.status == "active"

    def __repr__(self):
        return (
            f"<CompanyMembership "
            f"user={self.user_id} "
            f"company={self.company_id}>"
        )


# =========================================================
# BRANCH
# Each company can have multiple branches.
# =========================================================

class Branch(db.Model):
    __tablename__ = "branches"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    name = db.Column(
        db.String(150),
        nullable=False
    )

    branch_code = db.Column(
        db.String(50),
        nullable=False
    )

    email = db.Column(
        db.String(150),
        nullable=True
    )

    phone = db.Column(
        db.String(50),
        nullable=True
    )

    address = db.Column(
        db.String(250),
        nullable=True
    )

    city = db.Column(
        db.String(100),
        nullable=True
    )

    state = db.Column(
        db.String(100),
        nullable=True
    )

    country = db.Column(
        db.String(100),
        nullable=True
    )

    # Each company should have one default branch.
    is_default = db.Column(
        db.Boolean,
        default=False,
        nullable=False
    )

    is_active = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    company = db.relationship(
        "Company",
        back_populates="branches"
    )

    memberships = db.relationship(
        "BranchMembership",
        back_populates="branch",
        lazy=True,
        cascade="all, delete-orphan"
    )

    stocks = db.relationship(
        "BranchStock",
        back_populates="branch",
        lazy=True,
        cascade="all, delete-orphan"
    )

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "branch_code",
            name="uq_branch_company_code"
        ),
        db.UniqueConstraint(
            "company_id",
            "name",
            name="uq_branch_company_name"
        ),
    )

    def __repr__(self):
        return f"<Branch {self.name}>"


# =========================================================
# BRANCH MEMBERSHIP
# Controls the branches an employee can access.
# =========================================================

class BranchMembership(db.Model):
    __tablename__ = "branch_memberships"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=False,
        index=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
        index=True
    )

    status = db.Column(
        db.String(20),
        nullable=False,
        default="active"
    )

    assigned_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )

    assigned_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    # BRANCH RELATIONSHIP
    branch = db.relationship(
        "Branch",
        back_populates="memberships"
    )

    # EMPLOYEE RELATIONSHIP
    user = db.relationship(
        "User",
        foreign_keys=[user_id],
        back_populates="branch_memberships"
    )

    # USER WHO ASSIGNED THE EMPLOYEE
    assigned_by_user = db.relationship(
        "User",
        foreign_keys=[assigned_by]
    )

    __table_args__ = (
        db.UniqueConstraint(
            "branch_id",
            "user_id",
            name="uq_branch_membership"
        ),
    )

    @property
    def is_active(self):
        return self.status == "active"

# =========================================================
# BRANCH STOCK
# Physical inventory is maintained separately per branch.
# =========================================================

class BranchStock(db.Model):
    __tablename__ = "branch_stocks"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=False,
        index=True
    )

    product_id = db.Column(
        db.Integer,
        db.ForeignKey("products.id"),
        nullable=False,
        index=True
    )
    # Branch-specific product identifiers
    branch_sku = db.Column(
        db.String(80),
        nullable=True,
        index=True
    )

    branch_barcode = db.Column(
        db.String(100),
        nullable=True,
        index=True
    )

    # Branch-specific product prices
    branch_purchase_price = db.Column(
        db.Numeric(12, 2),
        nullable=True
    )

    branch_selling_price = db.Column(
        db.Numeric(12, 2),
        nullable=True
    )

    quantity = db.Column(
        db.Numeric(14, 3),
        default=0,
        nullable=False
    )

    reserved_quantity = db.Column(
        db.Numeric(14, 3),
        default=0,
        nullable=False
    )

    # Branch-specific low-stock threshold.
    minimum_stock = db.Column(
        db.Numeric(14, 3),
        default=0,
        nullable=False
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    branch = db.relationship(
        "Branch",
        back_populates="stocks"
    )

    product = db.relationship(
        "Product",
        backref=db.backref(
            "branch_stocks",
            lazy=True
        )
    )

    __table_args__ = (
        db.UniqueConstraint(
            "branch_id",
            "product_id",
            name="uq_branch_stock_product"
        ),

        db.UniqueConstraint(
            "branch_id",
            "branch_sku",
            name="uq_branch_stock_branch_sku"
        ),

        db.UniqueConstraint(
            "branch_id",
            "branch_barcode",
            name="uq_branch_stock_branch_barcode"
        ),
    )

    @property
    def available_quantity(self):
        quantity = self.quantity or Decimal("0")
        reserved = self.reserved_quantity or Decimal("0")

        return max(
            quantity - reserved,
            Decimal("0")
        )

    @property
    def is_low_stock(self):
        return self.quantity <= self.minimum_stock

    def __repr__(self):
        return (
            f"<BranchStock "
            f"branch={self.branch_id} "
            f"product={self.product_id} "
            f"quantity={self.quantity}>"
        )


# =========================================================
# STOCK TRANSFER
# Records movement of stock between branches.
# =========================================================

class StockTransfer(db.Model):
    __tablename__ = "stock_transfers"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    transfer_number = db.Column(
        db.String(80),
        nullable=False
    )

    source_branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=False,
        index=True
    )

    destination_branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=False,
        index=True
    )

    # draft, requested, approved, in_transit,
    # received, rejected, cancelled
    status = db.Column(
        db.String(30),
        default="draft",
        nullable=False,
        index=True
    )

    notes = db.Column(
        db.Text,
        nullable=True
    )

    created_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    approved_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    received_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    approved_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    received_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    source_branch = db.relationship(
        "Branch",
        foreign_keys=[source_branch_id]
    )

    destination_branch = db.relationship(
        "Branch",
        foreign_keys=[destination_branch_id]
    )

    creator = db.relationship(
        "User",
        foreign_keys=[created_by]
    )

    approver = db.relationship(
        "User",
        foreign_keys=[approved_by]
    )

    receiver = db.relationship(
        "User",
        foreign_keys=[received_by]
    )

    items = db.relationship(
        "StockTransferItem",
        back_populates="transfer",
        lazy=True,
        cascade="all, delete-orphan"
    )

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "transfer_number",
            name="uq_stock_transfer_company_number"
        ),
    )

    def __repr__(self):
        return f"<StockTransfer {self.transfer_number}>"


# =========================================================
# STOCK TRANSFER ITEM
# Products and quantities in a stock transfer.
# =========================================================

class StockTransferItem(db.Model):
    __tablename__ = "stock_transfer_items"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    transfer_id = db.Column(
        db.Integer,
        db.ForeignKey("stock_transfers.id"),
        nullable=False,
        index=True
    )

    product_id = db.Column(
        db.Integer,
        db.ForeignKey("products.id"),
        nullable=False,
        index=True
    )

    quantity = db.Column(
        db.Numeric(14, 3),
        nullable=False
    )

    received_quantity = db.Column(
        db.Numeric(14, 3),
        default=0,
        nullable=False
    )

    notes = db.Column(
        db.Text,
        nullable=True
    )

    transfer = db.relationship(
        "StockTransfer",
        back_populates="items"
    )

    product = db.relationship(
        "Product",
        backref=db.backref(
            "stock_transfer_items",
            lazy=True
        )
    )

    __table_args__ = (
        db.UniqueConstraint(
            "transfer_id",
            "product_id",
            name="uq_stock_transfer_product"
        ),
    )

    def __repr__(self):
        return (
            f"<StockTransferItem "
            f"transfer={self.transfer_id} "
            f"product={self.product_id}>"
        )



# =========================================================
# EMAIL VERIFICATION CODE
# =========================================================

class EmailVerificationCode(db.Model):
    __tablename__ = "email_verification_codes"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )

    code_hash = db.Column(
        db.String(128),
        nullable=False
    )

    expires_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False
    )

    attempts = db.Column(
        db.Integer,
        default=0,
        nullable=False
    )

    used = db.Column(
        db.Boolean,
        default=False,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    user = db.relationship(
        "User",
        backref=db.backref(
            "email_verification_codes",
            lazy=True,
            cascade="all, delete-orphan"
        )
    )

    def __repr__(self):
        return (
            f"<EmailVerificationCode "
            f"user_id={self.user_id}>"
        )

class PendingCompanyRegistration(db.Model):
    __tablename__ = "pending_company_registrations"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    # Company information
    company_name = db.Column(
        db.String(150),
        nullable=False
    )

    company_email = db.Column(
        db.String(150),
        nullable=True
    )

    company_phone = db.Column(
        db.String(50),
        nullable=True
    )

    company_address = db.Column(
        db.Text,
        nullable=True
    )

    # Company Administrator information
    username = db.Column(
        db.String(80),
        nullable=False
    )

    email = db.Column(
        db.String(150),
        nullable=False,
        index=True
    )

    # Already hashed. Never store the plaintext password.
    password_hash = db.Column(
        db.String(255),
        nullable=False
    )

    # Verification
    code_hash = db.Column(
        db.String(128),
        nullable=False
    )

    attempts = db.Column(
        db.Integer,
        nullable=False,
        default=0
    )

    expires_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False
    )

    code_created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )


# =========================================================
# CATEGORY
# =========================================================

class Category(db.Model):
    __tablename__ = "categories"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False
    )

    name = db.Column(
        db.String(100),
        nullable=False
    )

    description = db.Column(
        db.String(250),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc)
    )

    products = db.relationship(
        "Product",
        backref="category",
        lazy=True
    )

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "name",
            name="uq_category_company_name"
        ),
    )

    def __repr__(self):
        return f"<Category {self.name}>"


# =========================================================
# PRODUCT
# =========================================================

class Product(db.Model):
    __tablename__ = "products"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False
    )

    category_id = db.Column(
        db.Integer,
        db.ForeignKey("categories.id"),
        nullable=True
    )

    name = db.Column(
        db.String(150),
        nullable=False
    )

    sku = db.Column(
        db.String(80),
        nullable=False
    )

    barcode = db.Column(
        db.String(100),
        nullable=True
    )

    storefront_discount_percentage = db.Column(
        db.Numeric(5, 2),
        default=Decimal("0.00"),
        server_default="0.00",
        nullable=False
    )

    description = db.Column(
        db.Text,
        nullable=True
    )

    classification = db.Column(
        db.String(30),
        nullable=False,
        default="standard",
        server_default="standard",
        index=True
    )

    unit = db.Column(
        db.String(30),
        default="piece",
        nullable=False
    )

    purchase_price = db.Column(
        db.Numeric(12, 2),
        default=0,
        nullable=False
    )

    selling_price = db.Column(
        db.Numeric(12, 2),
        default=0,
        nullable=False
    )

    # =====================================================
    # PHYSICAL STOCK
    # =====================================================

    quantity = db.Column(
        db.Numeric(14, 3),
        default=0,
        nullable=False
    )

    # =====================================================
    # RESERVED STOCK
    #
    # This remains independent of Booking.
    # It can be used by another reservation/order system.
    # =====================================================

    reserved_quantity = db.Column(
        db.Numeric(14, 3),
        default=0,
        nullable=False
    )

    # =====================================================
    # MINIMUM STOCK
    # =====================================================

    minimum_stock = db.Column(
        db.Numeric(14, 3),
        default=0,
        nullable=False
    )

    is_active = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )

    show_in_storefront = db.Column(
        db.Boolean,
        default=False,
        server_default=db.false(),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc)
    )

    # =====================================================
    # INVENTORY TRANSACTIONS
    # =====================================================

    inventory_transactions = db.relationship(
        "InventoryTransaction",
        backref="product",
        lazy=True
    )


    # =====================================================
    # LOW STOCK
    # =====================================================

    @property
    def is_low_stock(self):
        return self.quantity <= self.minimum_stock

    # =====================================================
    # AVAILABLE STOCK
    #
    # Physical quantity minus reserved quantity.
    # =====================================================

    @property
    def available_quantity(self):
        quantity = self.quantity or Decimal("0")
        reserved = self.reserved_quantity or Decimal("0")

        available = quantity - reserved

        return max(
            available,
            Decimal("0")
        )

    def __repr__(self):
        return f"<Product {self.name}>"


# =========================================================
# SERVICE
# =========================================================

class Service(db.Model):
    __tablename__ = "services"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    name = db.Column(
        db.String(150),
        nullable=False
    )

    service_code = db.Column(
        db.String(80),
        nullable=False
    )

    description = db.Column(
        db.Text,
        nullable=True
    )

    price = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    is_active = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )

    show_in_storefront = db.Column(
        db.Boolean,
        default=False,
        server_default=db.false(),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    # =====================================================
    # CONSTRAINTS
    # =====================================================

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "service_code",
            name="uq_service_company_code"
        ),
    )

    def __repr__(self):
        return f"<Service {self.name}>"


# =========================================================
# CUSTOMER
# =========================================================

class Customer(db.Model):
    __tablename__ = "customers"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False
    )

    name = db.Column(
        db.String(150),
        nullable=False
    )

    email = db.Column(
        db.String(150),
        nullable=True
    )

    phone = db.Column(
        db.String(50),
        nullable=True
    )

    address = db.Column(
        db.String(250),
        nullable=True
    )

    opening_balance = db.Column(
        db.Numeric(12, 2),
        default=0,
        nullable=False
    )

    credit_limit = db.Column(
        db.Numeric(12, 2),
        default=0,
        nullable=False
    )

    notes = db.Column(
        db.Text,
        nullable=True
    )

    is_active = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc)
    )

    def __repr__(self):
        return f"<Customer {self.name}>"


# =========================================================
# SUPPLIER
# =========================================================

class Supplier(db.Model):
    __tablename__ = "suppliers"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False
    )

    name = db.Column(
        db.String(150),
        nullable=False
    )

    email = db.Column(
        db.String(150),
        nullable=True
    )

    phone = db.Column(
        db.String(50),
        nullable=True
    )

    address = db.Column(
        db.String(250),
        nullable=True
    )

    opening_balance = db.Column(
        db.Numeric(12, 2),
        default=0,
        nullable=False
    )

    notes = db.Column(
        db.Text,
        nullable=True
    )

    is_active = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc)
    )

    def __repr__(self):
        return f"<Supplier {self.name}>"


# =========================================================
# INVENTORY TRANSACTION
# =========================================================

class InventoryTransaction(db.Model):
    __tablename__ = "inventory_transactions"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=True,
        index=True
    )

    branch = db.relationship(
        "Branch",
        backref=db.backref(
            "inventory_transactions",
            lazy=True
        )
    )

    product_id = db.Column(
        db.Integer,
        db.ForeignKey("products.id"),
        nullable=False
    )

    transaction_type = db.Column(
        db.String(50),
        nullable=False
    )

    quantity = db.Column(
        db.Numeric(14, 3),
        nullable=False
    )

    reference_type = db.Column(
        db.String(50),
        nullable=True
    )

    reference_id = db.Column(
        db.Integer,
        nullable=True
    )

    notes = db.Column(
        db.Text,
        nullable=True
    )

    created_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc)
    )

    user = db.relationship(
        "User",
        foreign_keys=[created_by]
    )

    def __repr__(self):
        return (
            f"<InventoryTransaction "
            f"{self.transaction_type} "
            f"{self.quantity}>"
        )


# =========================================================
# UNIT CONVERSIONS
# =========================================================

class UnitConversion(db.Model):
    __tablename__ = "unit_conversions"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    from_unit = db.Column(
        db.String(30),
        nullable=False
    )

    to_unit = db.Column(
        db.String(30),
        nullable=False
    )

    conversion_factor = db.Column(
        db.Numeric(18, 6),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "from_unit",
            "to_unit",
            name="uq_company_unit_conversion"
        ),
        db.CheckConstraint(
            "conversion_factor > 0",
            name="ck_unit_conversion_positive"
        ),
    )


# =========================================================
# PRODUCT RECIPES
# =========================================================

class ProductRecipe(db.Model):
    __tablename__ = "product_recipes"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=False,
        index=True
    )

    finished_product_id = db.Column(
        db.Integer,
        db.ForeignKey("products.id"),
        nullable=False,
        index=True
    )

    name = db.Column(
        db.String(150),
        nullable=False
    )

    # Quantity of finished product produced by this recipe.
    output_quantity = db.Column(
        db.Numeric(14, 3),
        nullable=False,
        default=1
    )

    instructions = db.Column(
        db.Text,
        nullable=True
    )

    is_active = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    created_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    company = db.relationship("Company")
    branch = db.relationship("Branch")

    finished_product = db.relationship(
        "Product",
        foreign_keys=[finished_product_id]
    )

    creator = db.relationship(
        "User",
        foreign_keys=[created_by]
    )

    items = db.relationship(
        "RecipeItem",
        back_populates="recipe",
        cascade="all, delete-orphan",
        lazy=True
    )

    __table_args__ = (
        db.UniqueConstraint(
            "branch_id",
            "finished_product_id",
            name="uq_branch_finished_product_recipe"
        ),
        db.CheckConstraint(
            "output_quantity > 0",
            name="ck_recipe_output_positive"
        ),
    )


# =========================================================
# RECIPE INGREDIENTS
# =========================================================

class RecipeItem(db.Model):
    __tablename__ = "recipe_items"

    id = db.Column(db.Integer, primary_key=True)

    recipe_id = db.Column(
        db.Integer,
        db.ForeignKey("product_recipes.id"),
        nullable=False,
        index=True
    )

    material_product_id = db.Column(
        db.Integer,
        db.ForeignKey("products.id"),
        nullable=False,
        index=True
    )

    # Quantity required per recipe output quantity.
    # Always stored in the material's base stock unit.
    quantity = db.Column(
        db.Numeric(14, 3),
        nullable=False
    )

    notes = db.Column(
        db.String(250),
        nullable=True
    )

    recipe = db.relationship(
        "ProductRecipe",
        back_populates="items"
    )

    material_product = db.relationship(
        "Product",
        foreign_keys=[material_product_id]
    )

    __table_args__ = (
        db.UniqueConstraint(
            "recipe_id",
            "material_product_id",
            name="uq_recipe_material"
        ),
        db.CheckConstraint(
            "quantity > 0",
            name="ck_recipe_item_quantity_positive"
        ),
    )


# =========================================================
# PRODUCTION BATCHES
# =========================================================

class ProductionBatch(db.Model):
    __tablename__ = "production_batches"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=False,
        index=True
    )

    recipe_id = db.Column(
        db.Integer,
        db.ForeignKey("product_recipes.id"),
        nullable=True,
        index=True
    )

    finished_product_id = db.Column(
        db.Integer,
        db.ForeignKey("products.id"),
        nullable=False,
        index=True
    )

    batch_number = db.Column(
        db.String(80),
        nullable=False
    )

    planned_output_quantity = db.Column(
        db.Numeric(14, 3),
        nullable=False
    )

    production_date = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )

    output_quantity = db.Column(
        db.Numeric(14, 3),
        nullable=False
    )

    total_material_cost = db.Column(
        db.Numeric(16, 2),
        nullable=False,
        default=0
    )

    unit_production_cost = db.Column(
        db.Numeric(16, 4),
        nullable=False,
        default=0
    )

    status = db.Column(
        db.String(30),
        nullable=False,
        default="draft",
        index=True
    )

    notes = db.Column(
        db.Text,
        nullable=True
    )

    created_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    confirmed_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    confirmed_at = db.Column(
        db.DateTime,
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    company = db.relationship("Company")
    branch = db.relationship("Branch")

    recipe = db.relationship(
        "ProductRecipe",
        foreign_keys=[recipe_id]
    )

    finished_product = db.relationship(
        "Product",
        foreign_keys=[finished_product_id]
    )

    creator = db.relationship(
        "User",
        foreign_keys=[created_by]
    )

    confirmer = db.relationship(
        "User",
        foreign_keys=[confirmed_by]
    )

    items = db.relationship(
        "ProductionBatchItem",
        back_populates="batch",
        cascade="all, delete-orphan",
        lazy=True
    )

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "batch_number",
            name="uq_company_production_batch_number"
        ),
        db.CheckConstraint(
            "output_quantity > 0",
            name="ck_production_output_positive"
        ),
        db.CheckConstraint(
            "total_material_cost >= 0",
            name="ck_production_cost_nonnegative"
        ),
    )


# =========================================================
# ACTUAL MATERIALS CONSUMED IN A PRODUCTION BATCH
# =========================================================

class ProductionBatchItem(db.Model):
    __tablename__ = "production_batch_items"

    id = db.Column(db.Integer, primary_key=True)

    batch_id = db.Column(
        db.Integer,
        db.ForeignKey("production_batches.id"),
        nullable=False,
        index=True
    )

    material_product_id = db.Column(
        db.Integer,
        db.ForeignKey("products.id"),
        nullable=False,
        index=True
    )

    # Original recipe quantity saved when the batch is created.
    planned_quantity = db.Column(
        db.Numeric(14, 3),
        nullable=False
    )

    # Actual quantity consumed in the batch.
    quantity_consumed = db.Column(
        db.Numeric(14, 3),
        nullable=False
    )

    # Historical snapshots, independent of future price changes.
    material_name = db.Column(
        db.String(150),
        nullable=False
    )

    material_unit = db.Column(
        db.String(30),
        nullable=False
    )

    unit_cost = db.Column(
        db.Numeric(16, 4),
        nullable=False
    )

    total_cost = db.Column(
        db.Numeric(16, 2),
        nullable=False
    )

    batch = db.relationship(
        "ProductionBatch",
        back_populates="items"
    )

    material_product = db.relationship(
        "Product",
        foreign_keys=[material_product_id]
    )

    __table_args__ = (
        db.CheckConstraint(
            "planned_quantity > 0",
            name="ck_batch_item_planned_quantity_positive"
        ),
        db.CheckConstraint(
            "quantity_consumed > 0",
            name="ck_batch_item_quantity_positive"
        ),
        db.CheckConstraint(
            "unit_cost >= 0",
            name="ck_batch_item_unit_cost_nonnegative"
        ),
        db.CheckConstraint(
            "total_cost >= 0",
            name="ck_batch_item_total_cost_nonnegative"
        ),
    )

# =========================================================
# SALE
# =========================================================

class Sale(db.Model):
    __tablename__ = "sales"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=True,
        index=True
    )

    branch = db.relationship(
        "Branch",
        backref=db.backref(
            "sales",
            lazy=True
        )
    )

    customer_id = db.Column(
        db.Integer,
        db.ForeignKey("customers.id"),
        nullable=True
    )

    invoice_number = db.Column(
        db.String(80),
        nullable=False
    )

    sale_date = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    subtotal = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    discount = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    tax = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    # VAT is stored separately from legacy tax.
    vat_amount = db.Column(
        db.Numeric(14, 2),
        default=Decimal("0.00"),
        nullable=False
    )

    total = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    paid_amount = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    balance = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    status = db.Column(
        db.String(30),
        default="Completed",
        nullable=False
    )

    payment_status = db.Column(
        db.String(30),
        default="Unpaid",
        nullable=False
    )

    notes = db.Column(
        db.Text,
        nullable=True
    )

    created_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    # =====================================================
    # SALE ITEMS
    # =====================================================

    items = db.relationship(
        "SaleItem",
        backref="sale",
        lazy=True,
        cascade="all, delete-orphan"
    )

    # =====================================================
    # PAYMENTS
    # =====================================================

    payments = db.relationship(
        "Payment",
        backref="sale",
        lazy=True,
        cascade="all, delete-orphan"
    )

    # =====================================================
    # CUSTOMER
    # =====================================================

    customer = db.relationship(
        "Customer",
        backref="sales"
    )

    # =====================================================
    # CREATED BY
    # =====================================================

    created_by_user = db.relationship(
        "User",
        foreign_keys=[created_by]
    )

    # =====================================================
    # CONSTRAINTS
    # =====================================================

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "invoice_number",
            name="uq_sale_company_invoice"
        ),
    )

    def __repr__(self):
        return f"<Sale {self.invoice_number}>"


# =========================================================
# SALE ITEM
# =========================================================

class SaleItem(db.Model):
    __tablename__ = "sale_items"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    sale_id = db.Column(
        db.Integer,
        db.ForeignKey("sales.id"),
        nullable=False
    )

    # =====================================================
    # ITEM TYPE
    #
    # product = physical/inventory product
    # service = non-inventory service
    # =====================================================

    item_type = db.Column(
        db.String(20),
        nullable=False,
        default="product"
    )

    # =====================================================
    # PRODUCT
    # =====================================================

    product_id = db.Column(
        db.Integer,
        db.ForeignKey("products.id"),
        nullable=True
    )

    # =====================================================
    # SERVICE
    # =====================================================

    service_id = db.Column(
        db.Integer,
        db.ForeignKey("services.id"),
        nullable=True
    )

    # =====================================================
    # TRANSACTION SNAPSHOT
    #
    # Keep the original name/code used when the sale occurred.
    # This protects historical invoices if the product/service
    # is later renamed, edited or deactivated.
    # =====================================================

    item_name = db.Column(
        db.String(150),
        nullable=False
    )

    item_code = db.Column(
        db.String(100),
        nullable=True
    )

    quantity = db.Column(
        db.Numeric(14, 3),
        nullable=False
    )

    unit_price = db.Column(
        db.Numeric(14, 2),
        nullable=False
    )

    unit_cost = db.Column(
        db.Numeric(16, 4),
        nullable=True
    )

    discount = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    tax = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    total = db.Column(
        db.Numeric(14, 2),
        nullable=False
    )

    # =====================================================
    # RELATIONSHIPS
    # =====================================================

    product = db.relationship(
        "Product",
        backref="sale_items"
    )

    service = db.relationship(
        "Service",
        backref="sale_items"
    )

    # =====================================================
    # HELPERS
    # =====================================================

    @property
    def is_product(self):
        return self.item_type == "product"

    @property
    def is_service(self):
        return self.item_type == "service"

    @property
    def display_name(self):
        return self.item_name

    def __repr__(self):
        return f"<SaleItem {self.id} {self.item_type}>"
# =========================================================
# PAYMENT
# =========================================================

class Payment(db.Model):
    __tablename__ = "payments"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=True,
        index=True
    )

    branch = db.relationship(
        "Branch",
        backref=db.backref(
            "payments",
            lazy=True
        )
    )

    sale_id = db.Column(
        db.Integer,
        db.ForeignKey("sales.id"),
        nullable=True
    )

    purchase_id = db.Column(
        db.Integer,
        db.ForeignKey("purchases.id"),
        nullable=True
    )

    amount = db.Column(
        db.Numeric(14, 2),
        nullable=False
    )

    method = db.Column(
        db.String(30),
        nullable=False
    )

    bank_name = db.Column(
        db.String(100),
        nullable=True
    )

    account_name = db.Column(
        db.String(150),
        nullable=True
    )

    account_number = db.Column(
        db.String(50),
        nullable=True
    )

    reference = db.Column(
        db.String(100),
        nullable=True
    )

    payment_date = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    notes = db.Column(
        db.Text,
        nullable=True
    )

    created_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    user = db.relationship(
        "User",
        foreign_keys=[created_by]
    )

    def __repr__(self):
        return f"<Payment {self.amount}>"


# ============================================================
# STOREFRONT
# ============================================================

class Storefront(db.Model):
    __tablename__ = "storefronts"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        unique=True,
        index=True
    )

    slug = db.Column(
        db.String(150),
        nullable=False,
        unique=True,
        index=True
    )

    name = db.Column(
        db.String(150),
        nullable=True
    )

    description = db.Column(
        db.Text,
        nullable=True
    )

    logo_path = db.Column(
        db.String(500),
        nullable=True
    )

    cover_image_path = db.Column(
        db.String(500),
        nullable=True
    )

    is_published = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=db.false()
    )

    allow_services = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=db.true()
    )

    allow_products = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=db.true()
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc)
    )

    company = db.relationship(
        "Company",
        backref=db.backref(
            "storefront",
            uselist=False
        )
    )

    def __repr__(self):
        return f"<Storefront {self.slug}>"


# ============================================================
# STOREFRONT PRODUCT IMAGES
# ============================================================

class ProductImage(db.Model):
    __tablename__ = "product_images"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    product_id = db.Column(
        db.Integer,
        db.ForeignKey("products.id"),
        nullable=False,
        index=True
    )

    image_path = db.Column(
        db.String(500),
        nullable=False
    )

    alt_text = db.Column(
        db.String(200),
        nullable=True
    )

    is_primary = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    display_order = db.Column(
        db.Integer,
        nullable=False,
        default=0
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )

    company = db.relationship("Company")

    product = db.relationship(
        "Product",
        backref=db.backref(
            "storefront_images",
            lazy=True,
            cascade="all, delete-orphan"
        )
    )


    def __repr__(self):
        return f"<ProductImage {self.product_id}>"



# ============================================================
# COMPANY STOREFRONT PAYSTACK CONFIGURATION
# ============================================================


class StorefrontPaymentConfig(db.Model):
    __tablename__ = "storefront_payment_configs"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        unique=True,
        index=True
    )

    # ========================================================
    # PAYSTACK
    # ========================================================

    provider = db.Column(
        db.String(30),
        nullable=False,
        default="Paystack"
    )

    public_key = db.Column(
        db.String(255),
        nullable=True
    )

    secret_key_encrypted = db.Column(
        db.Text,
        nullable=True
    )

    webhook_secret_encrypted = db.Column(
        db.Text,
        nullable=True
    )

    currency = db.Column(
        db.String(10),
        nullable=False,
        default="NGN"
    )

    is_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    is_test_mode = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    # ========================================================
    # BANK TRANSFER
    # ========================================================

    bank_transfer_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    bank_name = db.Column(
        db.String(150),
        nullable=True
    )

    bank_account_name = db.Column(
        db.String(150),
        nullable=True
    )

    bank_account_number = db.Column(
        db.String(50),
        nullable=True
    )

    bank_transfer_instructions = db.Column(
        db.Text,
        nullable=True
    )

    # ========================================================
    # PAYPAL - MANUAL PAYMENTS
    # ========================================================

    paypal_manual_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    paypal_email = db.Column(
        db.String(255),
        nullable=True
    )

    paypal_manual_instructions = db.Column(
        db.Text,
        nullable=True
    )

    # ========================================================
    # PAYPAL - AUTOMATIC CHECKOUT API
    # ========================================================

    paypal_api_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    paypal_client_id = db.Column(
        db.String(255),
        nullable=True
    )

    paypal_client_secret_encrypted = db.Column(
        db.Text,
        nullable=True
    )

    paypal_is_test_mode = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    # ========================================================
    # TIMESTAMPS
    # ========================================================

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc)
    )

    # ========================================================
    # RELATIONSHIPS
    # ========================================================

    company = db.relationship(
        "Company",
        backref=db.backref(
            "storefront_payment_config",
            uselist=False
        )
    )

    def __repr__(self):
        return f"<StorefrontPaymentConfig company={self.company_id}>"




# ============================================================
# ONLINE ORDERS
# ============================================================

class OnlineOrder(db.Model):
    __tablename__ = "online_orders"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=False,
        index=True
    )

    customer_id = db.Column(
        db.Integer,
        db.ForeignKey("customers.id"),
        nullable=True,
        index=True
    )

    sale_id = db.Column(
        db.Integer,
        db.ForeignKey("sales.id"),
        nullable=True,
        unique=True,
        index=True
    )

    order_number = db.Column(
        db.String(80),
        nullable=False
    )

    # ========================================================
    # CUSTOMER DETAILS
    # ========================================================

    customer_name = db.Column(
        db.String(150),
        nullable=False
    )

    customer_email = db.Column(
        db.String(150),
        nullable=True
    )

    customer_phone = db.Column(
        db.String(50),
        nullable=False
    )

    customer_access_token = db.Column(
        db.String(100),
        unique=True,
        nullable=True,
        index=True
    )

    delivery_address = db.Column(
        db.String(500),
        nullable=False
    )

    delivery_city = db.Column(
        db.String(100),
        nullable=True
    )

    delivery_state = db.Column(
        db.String(100),
        nullable=True
    )

    delivery_country = db.Column(
        db.String(100),
        nullable=True
    )

    delivery_instructions = db.Column(
        db.Text,
        nullable=True
    )

    # ========================================================
    # FINANCIAL DETAILS
    # ========================================================

    subtotal = db.Column(
        db.Numeric(14, 2),
        nullable=False,
        default=0
    )

    discount = db.Column(
        db.Numeric(14, 2),
        nullable=False,
        default=0
    )

    tax = db.Column(
        db.Numeric(14, 2),
        nullable=False,
        default=0
    )

    # Separate VAT amount.
    vat_amount = db.Column(
        db.Numeric(14, 2),
        default=Decimal("0.00"),
        nullable=False,
    )

    delivery_fee = db.Column(
        db.Numeric(14, 2),
        nullable=False,
        default=0
    )

    total = db.Column(
        db.Numeric(14, 2),
        nullable=False,
        default=0
    )

    currency = db.Column(
        db.String(10),
        nullable=False,
        default="NGN"
    )

    # ========================================================
    # DELIVERY FEE QUOTATION
    # ========================================================

    delivery_fee_status = db.Column(
        db.String(30),
        nullable=False,
        default="Pending Quote"
    )

    delivery_fee_quoted_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    delivery_fee_accepted_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    # ========================================================
    # PAYMENT DETAILS
    # ========================================================

    payment_method = db.Column(
        db.String(40),
        nullable=True
    )

    payment_option = db.Column(
        db.String(40),
        nullable=False,
        default="pay_on_delivery"
    )

    payment_status = db.Column(
        db.String(30),
        nullable=False,
        default="Pending"
    )

    amount_paid = db.Column(
        db.Numeric(14, 2),
        nullable=False,
        default=0
    )

    paid_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    # ========================================================
    # ORDER AND DELIVERY STATUS
    # ========================================================

    order_status = db.Column(
        db.String(40),
        nullable=False,
        default="Confirmed"
    )

    delivery_status = db.Column(
        db.String(40),
        nullable=False,
        default="Pending"
    )

    tracking_number = db.Column(
        db.String(100),
        nullable=True,
        index=True
    )

    dispatched_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    delivered_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    cancellation_reason = db.Column(
        db.Text,
        nullable=True
    )

    # ========================================================
    # TIMESTAMPS
    # ========================================================

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc)
    )

    # ========================================================
    # RELATIONSHIPS
    # ========================================================

    company = db.relationship("Company")

    branch = db.relationship(
        "Branch",
        backref=db.backref(
            "online_orders",
            lazy=True
        )
    )

    customer = db.relationship("Customer")

    sale = db.relationship(
        "Sale",
        backref=db.backref(
            "online_order",
            uselist=False
        )
    )

    items = db.relationship(
        "OnlineOrderItem",
        back_populates="order",
        lazy=True,
        cascade="all, delete-orphan"
    )

    status_history = db.relationship(
        "OnlineOrderStatusHistory",
        back_populates="order",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="OnlineOrderStatusHistory.created_at"
    )

    payments = db.relationship(
        "StorefrontPayment",
        back_populates="order",
        lazy=True,
        cascade="all, delete-orphan"
    )

    # ========================================================
    # TABLE CONSTRAINTS
    # ========================================================

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "order_number",
            name="uq_online_order_company_number"
        ),
    )

    def __repr__(self):
        return f"<OnlineOrder {self.order_number}>"

class StorefrontOrderVerification(db.Model):
    __tablename__ = "storefront_order_verifications"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    email = db.Column(
        db.String(150),
        nullable=False,
        index=True
    )

    code_hash = db.Column(
        db.String(64),
        nullable=False
    )

    expires_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False
    )

    attempts = db.Column(
        db.Integer,
        nullable=False,
        default=0
    )

    last_sent_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False
    )

    is_used = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    verified_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )

    company = db.relationship("Company")

    def __repr__(self):
        return (
            f"<StorefrontOrderVerification "
            f"{self.email}>"
        )

# ============================================================
# ONLINE ORDER ITEMS
# ============================================================

class OnlineOrderItem(db.Model):
    __tablename__ = "online_order_items"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    order_id = db.Column(
        db.Integer,
        db.ForeignKey("online_orders.id"),
        nullable=False,
        index=True
    )

    item_type = db.Column(
        db.String(20),
        nullable=False
    )

    product_id = db.Column(
        db.Integer,
        db.ForeignKey("products.id"),
        nullable=True
    )

    service_id = db.Column(
        db.Integer,
        db.ForeignKey("services.id"),
        nullable=True
    )

    item_name = db.Column(
        db.String(150),
        nullable=False
    )

    item_code = db.Column(
        db.String(100),
        nullable=True
    )

    quantity = db.Column(
        db.Numeric(14, 3),
        nullable=False
    )

    unit_price = db.Column(
        db.Numeric(14, 2),
        nullable=False
    )

    discount = db.Column(
        db.Numeric(14, 2),
        nullable=False,
        default=0
    )

    total = db.Column(
        db.Numeric(14, 2),
        nullable=False
    )

    order = db.relationship(
        "OnlineOrder",
        back_populates="items"
    )

    product = db.relationship("Product")

    service = db.relationship("Service")

    def __repr__(self):
        return f"<OnlineOrderItem {self.id}>"

# ============================================================
# STOREFRONT STOCK RESERVATIONS
# ============================================================

class StorefrontStockReservation(db.Model):
    __tablename__ = "storefront_stock_reservations"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=False,
        index=True
    )

    product_id = db.Column(
        db.Integer,
        db.ForeignKey("products.id"),
        nullable=False,
        index=True
    )

    order_id = db.Column(
        db.Integer,
        db.ForeignKey("online_orders.id"),
        nullable=False,
        index=True
    )

    quantity = db.Column(
        db.Numeric(14, 3),
        nullable=False
    )

    # Active, Consumed, Released
    status = db.Column(
        db.String(30),
        nullable=False,
        default="Active"
    )

    # Reservation expiry.
    expires_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False
    )

    # Explicit record of when reserved stock was consumed.
    consumed_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    released_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )

    # ========================================================
    # RELATIONSHIPS
    # ========================================================

    company = db.relationship("Company")
    branch = db.relationship("Branch")
    product = db.relationship("Product")
    order = db.relationship("OnlineOrder")

    def __repr__(self):
        return f"<StorefrontStockReservation {self.id}>"

# ============================================================
# STOREFRONT PAYMENT TRANSACTIONS
# ============================================================


class StorefrontPayment(db.Model):
    __tablename__ = "storefront_payments"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    order_id = db.Column(
        db.Integer,
        db.ForeignKey("online_orders.id"),
        nullable=False,
        index=True
    )

    provider = db.Column(
        db.String(30),
        nullable=False,
        default="Paystack"
    )

    payment_method = db.Column(
        db.String(30),
        nullable=True,
        index=True
    )

    payment_purpose = db.Column(
        db.String(30),
        nullable=False,
        default="order_balance",
        server_default="order_balance",
        index=True
    )

    recorded_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    recorded_by_user = db.relationship(
        "User",
        foreign_keys=[recorded_by]
    )

    reference = db.Column(
        db.String(150),
        nullable=False,
        unique=True,
        index=True
    )

    gateway_transaction_id = db.Column(
        db.String(100),
        nullable=True,
        unique=True,
        index=True
    )

    amount = db.Column(
        db.Numeric(14, 2),
        nullable=False
    )

    currency = db.Column(
        db.String(10),
        nullable=False,
        default="NGN"
    )

    status = db.Column(
        db.String(30),
        nullable=False,
        default="Pending"
    )

    gateway_response = db.Column(
        db.Text,
        nullable=True
    )

    # --------------------------------------------------------
    # CUSTOMER-SUBMITTED PAYMENT EVIDENCE
    # --------------------------------------------------------

    customer_reference = db.Column(
        db.String(150),
        nullable=True,
        index=True
    )

    evidence_storage_path = db.Column(
        db.Text,
        nullable=True
    )

    evidence_submitted_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    # --------------------------------------------------------
    # MANUAL PAYMENT VERIFICATION
    # --------------------------------------------------------

    review_status = db.Column(
        db.String(30),
        nullable=False,
        default="Not Required"
    )

    verified_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    verified_by_user = db.relationship(
        "User",
        foreign_keys=[verified_by]
    )

    verified_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    verification_notes = db.Column(
        db.Text,
        nullable=True
    )

    bank_name = db.Column(db.String(150), nullable=True)
    account_name = db.Column(db.String(150), nullable=True)
    account_number = db.Column(db.String(50), nullable=True)

    # --------------------------------------------------------
    # TIMESTAMPS
    # --------------------------------------------------------

    paid_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc)
    )

    company = db.relationship("Company")

    order = db.relationship(
        "OnlineOrder",
        back_populates="payments"
    )

    def __repr__(self):
        return f"<StorefrontPayment {self.reference}>"

# ============================================================
# ONLINE ORDER STATUS HISTORY
# ============================================================

class OnlineOrderStatusHistory(db.Model):
    __tablename__ = "online_order_status_history"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    order_id = db.Column(
        db.Integer,
        db.ForeignKey("online_orders.id"),
        nullable=False,
        index=True
    )

    status_type = db.Column(
        db.String(30),
        nullable=False
    )

    old_status = db.Column(
        db.String(50),
        nullable=True
    )

    new_status = db.Column(
        db.String(50),
        nullable=False
    )

    notes = db.Column(
        db.Text,
        nullable=True
    )

    updated_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )

    order = db.relationship(
        "OnlineOrder",
        back_populates="status_history"
    )

    user = db.relationship(
        "User",
        foreign_keys=[updated_by]
    )

    def __repr__(self):
        return f"<OnlineOrderStatusHistory {self.order_id}>"

# =========================================================
# CASH DEPOSIT
# =========================================================

class CashDeposit(db.Model):
    __tablename__ = "cash_deposits"

    id = db.Column(
        db.Integer,
        primary_key=True
    )


    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=True,
        index=True
    )

    branch = db.relationship(
        "Branch",
        backref=db.backref(
            "cash_deposits",
            lazy=True
        )
    )

    amount = db.Column(
        db.Numeric(14, 2),
        nullable=False
    )

    bank_name = db.Column(
        db.String(100),
        nullable=False
    )

    deposit_date = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    reference = db.Column(
        db.String(100),
        nullable=True
    )

    notes = db.Column(
        db.Text,
        nullable=True
    )

    created_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    company = db.relationship(
        "Company",
        backref=db.backref(
            "cash_deposits",
            lazy=True,
            cascade="all, delete-orphan"
        )
    )

    created_by_user = db.relationship(
        "User",
        foreign_keys=[created_by]
    )

    def __repr__(self):
        return f"<CashDeposit {self.amount}>"


# =========================================================
# PURCHASE
# =========================================================

class Purchase(db.Model):
    __tablename__ = "purchases"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=True,
        index=True
    )

    branch = db.relationship(
        "Branch",
        backref=db.backref(
            "purchases",
            lazy=True
        )
    )

    supplier_id = db.Column(
        db.Integer,
        db.ForeignKey("suppliers.id"),
        nullable=True
    )

    purchase_number = db.Column(
        db.String(80),
        nullable=False
    )

    purchase_date = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    # =====================================================
    # EXPECTED DELIVERY
    # =====================================================

    expected_delivery_date = db.Column(
        db.Date,
        nullable=True
    )

    # =====================================================
    # SUPPLIER REFERENCE
    # =====================================================

    supplier_invoice_number = db.Column(
        db.String(100),
        nullable=True
    )

    # =====================================================
    # FINANCIAL
    # =====================================================

    subtotal = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    discount = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    tax = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    total = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    paid_amount = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    balance = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    # =====================================================
    # STATUS
    # =====================================================

    status = db.Column(
        db.String(30),
        default="Completed",
        nullable=False
    )

    payment_status = db.Column(
        db.String(30),
        default="Unpaid",
        nullable=False
    )

    # =====================================================
    # NOTES
    # =====================================================

    notes = db.Column(
        db.Text,
        nullable=True
    )

    # =====================================================
    # CREATED BY
    # =====================================================

    created_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    # =====================================================
    # PURCHASE ITEMS
    # =====================================================

    items = db.relationship(
        "PurchaseItem",
        backref="purchase",
        lazy=True,
        cascade="all, delete-orphan"
    )

    # =====================================================
    # PAYMENTS
    # =====================================================

    payments = db.relationship(
        "Payment",
        backref="purchase",
        lazy=True,
        cascade="all, delete-orphan"
    )

    # =====================================================
    # SUPPLIER
    # =====================================================

    supplier = db.relationship(
        "Supplier",
        backref="purchases"
    )

    # =====================================================
    # CREATED BY USER
    # =====================================================

    created_by_user = db.relationship(
        "User",
        foreign_keys=[created_by]
    )

    # =====================================================
    # CONSTRAINTS
    # =====================================================

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "purchase_number",
            name="uq_purchase_company_number"
        ),
    )

    def __repr__(self):
        return f"<Purchase {self.purchase_number}>"


# =========================================================
# PURCHASE ITEM
# =========================================================

class PurchaseItem(db.Model):
    __tablename__ = "purchase_items"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    purchase_id = db.Column(
        db.Integer,
        db.ForeignKey("purchases.id"),
        nullable=False
    )

    product_id = db.Column(
        db.Integer,
        db.ForeignKey("products.id"),
        nullable=False
    )

    quantity = db.Column(
        db.Numeric(14, 3),
        nullable=False
    )

    unit_cost = db.Column(
        db.Numeric(14, 2),
        nullable=False
    )

    manufacturing_date = db.Column(
        db.Date,
        nullable=True
    )

    expiry_date = db.Column(
        db.Date,
        nullable=True
    )

    discount = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    tax = db.Column(
        db.Numeric(14, 2),
        default=0,
        nullable=False
    )

    total = db.Column(
        db.Numeric(14, 2),
        nullable=False
    )

    product = db.relationship(
        "Product",
        backref="purchase_items"
    )

    def __repr__(self):
        return f"<PurchaseItem {self.id}>"


# =========================================================
# EXPENSE CATEGORY
# =========================================================

class ExpenseCategory(db.Model):
    __tablename__ = "expense_categories"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False
    )

    name = db.Column(
        db.String(100),
        nullable=False
    )

    description = db.Column(
        db.String(250),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc)
    )

    expenses = db.relationship(
        "Expense",
        backref="category",
        lazy=True
    )

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "name",
            name="uq_expense_category_company_name"
        ),
    )

    def __repr__(self):
        return f"<ExpenseCategory {self.name}>"


# =========================================================
# EXPENSE
# =========================================================

class Expense(db.Model):
    __tablename__ = "expenses"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False
    )

    category_id = db.Column(
        db.Integer,
        db.ForeignKey("expense_categories.id"),
        nullable=False
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=True,
        index=True
    )

    branch = db.relationship(
        "Branch",
        backref=db.backref(
            "expenses",
            lazy=True
        )
    )

    expense_number = db.Column(
        db.String(80),
        nullable=False
    )

    description = db.Column(
        db.String(250),
        nullable=False
    )

    amount = db.Column(
        db.Numeric(14, 2),
        nullable=False
    )

    payment_method = db.Column(
        db.String(30),
        nullable=False
    )

    expense_date = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    reference = db.Column(
        db.String(100),
        nullable=True,
        unique=True
    )

    notes = db.Column(
        db.Text,
        nullable=True
    )

    created_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    company = db.relationship(
        "Company",
        backref=db.backref(
            "expenses",
            lazy=True,
            cascade="all, delete-orphan"
        )
    )

    created_by_user = db.relationship(
        "User",
        foreign_keys=[created_by]
    )

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "expense_number",
            name="uq_expense_company_number"
        ),
    )

    def __repr__(self):
        return f"<Expense {self.expense_number}>"


# =========================================================
# NOTIFICATION
# =========================================================

class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=True,
        index=True
    )

    branch = db.relationship(
        "Branch",
        backref=db.backref(
            "notifications",
            lazy=True
        )
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    title = db.Column(
        db.String(200),
        nullable=False
    )

    message = db.Column(
        db.Text,
        nullable=False
    )

    category = db.Column(
        db.String(50),
        nullable=False,
        default="system"
    )

    priority = db.Column(
        db.String(20),
        nullable=False,
        default="normal"
    )

    sound = db.Column(
        db.String(50),
        nullable=True
    )

    reference_type = db.Column(
        db.String(50),
        nullable=True
    )

    reference_id = db.Column(
        db.Integer,
        nullable=True
    )

    link = db.Column(
        db.String(500),
        nullable=True
    )

    is_read = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    browser_sent = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    email_sent = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    dedupe_key = db.Column(
        db.String(255),
        nullable=True,
        unique=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    company = db.relationship(
        "Company",
        backref=db.backref(
            "notifications",
            lazy=True,
            cascade="all, delete-orphan"
        )
    )

    user = db.relationship(
        "User",
        backref=db.backref(
            "notifications",
            lazy=True
        )
    )

    __table_args__ = (
        db.Index(
            "ix_notification_company_user",
            "company_id",
            "user_id"
        ),

        db.Index(
            "ix_notification_created_at",
            "created_at"
        ),

        db.Index(
            "ix_notification_unread",
            "company_id",
            "user_id",
            "is_read"
        ),
    )

    def __repr__(self):
        return f"<Notification {self.title}>"


# =========================================================
# PUSH SUBSCRIPTION
# =========================================================

class PushSubscription(db.Model):
    __tablename__ = "push_subscriptions"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )

    endpoint = db.Column(
        db.Text,
        nullable=False,
        unique=True
    )

    p256dh = db.Column(
        db.Text,
        nullable=False
    )

    auth = db.Column(
        db.Text,
        nullable=False
    )

    user_agent = db.Column(
        db.Text,
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    company = db.relationship(
        "Company",
        backref=db.backref(
            "push_subscriptions",
            lazy=True,
            cascade="all, delete-orphan"
        )
    )

    user = db.relationship(
        "User",
        backref=db.backref(
            "push_subscriptions",
            lazy=True,
            cascade="all, delete-orphan"
        )
    )

    __table_args__ = (
        db.Index(
            "ix_push_subscription_user",
            "user_id"
        ),
    )

    def __repr__(self):
        return f"<PushSubscription {self.user_id}>"


class NotificationRecipient(db.Model):
    __tablename__ = "notification_recipients"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    notification_id = db.Column(
        db.Integer,
        db.ForeignKey("notifications.id"),
        nullable=False
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )

    is_read = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )

    read_at = db.Column(
        db.DateTime,
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    notification = db.relationship(
        "Notification",
        backref=db.backref(
            "recipients",
            lazy=True,
            cascade="all, delete-orphan"
        )
    )

    user = db.relationship(
        "User",
        backref="notification_recipients"
    )

    __table_args__ = (
        db.UniqueConstraint(
            "notification_id",
            "user_id",
            name="uq_notification_recipient"
        ),
    )

class CompanySetting(db.Model):
    __tablename__ = "company_settings"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        unique=True
    )
    # ============================================================
    # VAT SETTINGS
    # ============================================================

    vat_enabled = db.Column(
        db.Boolean,
        default=False,
        nullable=False
    )

    vat_percentage = db.Column(
        db.Numeric(5, 2),
        default=Decimal("0.00"),
        nullable=False
    )

    # ============================================================
    # CURRENCY
    # ============================================================

    currency_code = db.Column(
        db.String(10),
        default="NGN",
        nullable=False
    )

    currency_symbol = db.Column(
        db.String(10),
        default="₦",
        nullable=False
    )

    decimal_places = db.Column(
        db.Integer,
        default=2,
        nullable=False
    )

    currency_position = db.Column(
        db.String(10),
        default="before",
        nullable=False
    )

    # ============================================================
    # DATE & TIME
    # ============================================================

    timezone = db.Column(
        db.String(100),
        default="Africa/Lagos",
        nullable=False
    )

    date_format = db.Column(
        db.String(30),
        default="DD/MM/YYYY",
        nullable=False
    )

    time_format = db.Column(
        db.String(10),
        default="12h",
        nullable=False
    )

    week_starts = db.Column(
        db.String(10),
        default="Monday",
        nullable=False
    )

    # ============================================================
    # DOCUMENT NUMBERING
    # ============================================================

    invoice_prefix = db.Column(
        db.String(20),
        default="INV",
        nullable=False
    )

    purchase_prefix = db.Column(
        db.String(20),
        default="PUR",
        nullable=False
    )

    expense_prefix = db.Column(
        db.String(20),
        default="EXP",
        nullable=False
    )

    booking_prefix = db.Column(
        db.String(20),
        default="BOOK",
        nullable=False
    )

    number_length = db.Column(
        db.Integer,
        default=4,
        nullable=False
    )

    include_date = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )

    number_reset = db.Column(
        db.String(20),
        default="daily",
        nullable=False
    )

    # ============================================================
    # INVENTORY SETTINGS
    # ============================================================

    allow_negative_stock = db.Column(
        db.Boolean,
        default=False,
        nullable=False
    )

    reserve_stock = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )

    low_stock_notifications = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )

    stock_adjustment_requires_note = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )

    # ============================================================
    # RELATIONSHIP
    # ============================================================

    company = db.relationship(
        "Company",
        backref=db.backref(
            "settings",
            uselist=False,
            cascade="all, delete-orphan"
        )
    )

    def __repr__(self):
        return (
            f"<CompanySetting "
            f"company_id={self.company_id}>"
        )

# =========================================================
# SUBSCRIPTION
# =========================================================

class Subscription(db.Model):
    __tablename__ = "subscriptions"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    # =====================================================
    # COMPANY
    # =====================================================

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    # =====================================================
    # PLAN
    # =====================================================

    plan = db.Column(
        db.String(20),
        nullable=False,
        index=True
    )

    # Possible values:
    #
    # trial
    # monthly
    # annual
    # manual

    amount = db.Column(
        db.Numeric(14, 2),
        nullable=False,
        default=0
    )

    currency = db.Column(
        db.String(10),
        nullable=False,
        default="NGN"
    )

    # =====================================================
    # SUBSCRIPTION STATUS
    # =====================================================

    status = db.Column(
        db.String(30),
        nullable=False,
        default="pending",
        index=True
    )

    # Possible values:
    #
    # pending
    # trial
    # active
    # expired
    # maintenance
    # failed
    # cancelled
    # manually_active
    # manually_deactivated

    # =====================================================
    # PAYMENT STATUS
    # =====================================================

    payment_status = db.Column(
        db.String(50),
        nullable=False,
        default="pending",
        index=True
    )

    # Possible values:
    #
    # pending
    # paid
    # failed
    # cancelled
    # refunded
    # not_required

    # =====================================================
    # INTERNAL TRANSACTION INFORMATION
    # =====================================================

    transaction_reference = db.Column(
        db.String(150),
        nullable=True,
        unique=True,
        index=True
    )

    order_id = db.Column(
        db.String(150),
        nullable=True,
        unique=True,
        index=True
    )

    # =====================================================
    # PAYSTACK TRANSACTION INFORMATION
    # =====================================================

    paystack_reference = db.Column(
        db.String(150),
        nullable=True,
        unique=True,
        index=True
    )

    paystack_transaction_id = db.Column(
        db.String(150),
        nullable=True,
        index=True
    )

    paystack_access_code = db.Column(
        db.String(150),
        nullable=True
    )

    # =====================================================
    # PAYMENT INFORMATION
    # =====================================================

    payment_method = db.Column(
        db.String(50),
        nullable=True
    )

    gateway_response = db.Column(
        db.Text,
        nullable=True
    )

    # =====================================================
    # SUBSCRIPTION PERIOD
    # =====================================================

    start_date = db.Column(
        db.DateTime(timezone=True),
        nullable=True,
        index=True
    )

    end_date = db.Column(
        db.DateTime(timezone=True),
        nullable=True,
        index=True
    )

    # =====================================================
    # TRIAL PERIOD
    # =====================================================

    trial_started_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    trial_expires_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    # =====================================================
    # PAYMENT DATES
    # =====================================================

    paid_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    verified_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    # =====================================================
    # ACTIVATION SOURCE
    # =====================================================

    activation_source = db.Column(
        db.String(30),
        nullable=True
    )

    # Possible values:
    #
    # trial
    # paystack
    # system_admin
    # manual

    # =====================================================
    # SYSTEM ADMIN MANUAL ACTIVATION
    # =====================================================

    manually_activated = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        index=True
    )

    manually_activated_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    manually_activated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    # =====================================================
    # SYSTEM ADMIN MANUAL DEACTIVATION
    # =====================================================

    manually_deactivated = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        index=True
    )

    manually_deactivated_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    manually_deactivated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True
    )

    # =====================================================
    # MAINTENANCE FEE
    # =====================================================

    maintenance_fee = db.Column(
        db.Numeric(14, 2),
        nullable=False,
        default=0
    )

    maintenance_days = db.Column(
        db.Integer,
        nullable=False,
        default=0
    )

    # =====================================================
    # TIMESTAMPS
    # =====================================================

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc)
    )

    # =====================================================
    # RELATIONSHIPS
    # =====================================================

    company = db.relationship(
        "Company",
        backref=db.backref(
            "subscriptions",
            lazy=True,
            cascade="all, delete-orphan"
        )
    )

    activated_by_user = db.relationship(
        "User",
        foreign_keys=[manually_activated_by]
    )

    deactivated_by_user = db.relationship(
        "User",
        foreign_keys=[manually_deactivated_by]
    )

    # =====================================================
    # CURRENTLY ACTIVE
    # =====================================================

    @property
    def is_currently_active(self):
        """
        Determines whether this subscription should currently
        be considered active.

        Manual deactivation always takes priority.

        Manual activation can bypass normal subscription expiry.

        Otherwise, the normal subscription/trial dates are used.
        """

        # -------------------------------------------------
        # MANUAL DEACTIVATION ALWAYS WINS
        # -------------------------------------------------

        if self.manually_deactivated:
            return False

        # -------------------------------------------------
        # MANUAL ACTIVATION BY SYSTEM ADMIN
        # -------------------------------------------------

        if self.manually_activated:
            return True

        # -------------------------------------------------
        # NORMAL SUBSCRIPTION
        # -------------------------------------------------

        if self.status not in (
            "active",
            "trial"
        ):
            return False

        if not self.end_date:
            return False

        now = datetime.now(timezone.utc)

        return self.end_date > now

    # =====================================================
    # EXPIRED
    # =====================================================

    @property
    def is_expired(self):
        """
        Returns True when the normal subscription period
        has passed.

        Manual activation prevents the subscription from being
        treated as expired for access purposes.

        Manual deactivation is not considered an expiry.
        """

        if self.manually_activated:
            return False

        if self.manually_deactivated:
            return False

        if not self.end_date:
            return False

        return self.end_date <= datetime.now(timezone.utc)

    # =====================================================
    # DAYS REMAINING
    # =====================================================

    @property
    def days_remaining(self):
        """
        Number of whole days remaining on the subscription.

        Manual activation has no expiry date from the normal
        subscription system, so None is returned.

        Manual deactivation also returns None.
        """

        if self.manually_activated:
            return None

        if self.manually_deactivated:
            return None

        if not self.end_date:
            return 0

        remaining = (
            self.end_date -
            datetime.now(timezone.utc)
        ).total_seconds()

        if remaining <= 0:
            return 0

        return int(
            remaining // 86400
        )

    # =====================================================
    # TRIAL CHECK
    # =====================================================

    @property
    def is_trial(self):
        return self.plan == "trial"

    # =====================================================
    # PAID SUBSCRIPTION CHECK
    # =====================================================

    @property
    def is_paid_subscription(self):
        return self.plan in (
            "monthly",
            "annual"
        )

    # =====================================================
    # PAYMENT COMPLETED
    # =====================================================

    @property
    def is_payment_completed(self):
        return self.payment_status == "paid"

    # =====================================================
    # DISPLAY PLAN
    # =====================================================

    @property
    def plan_name(self):

        names = {
            "trial": "7-Days Free Trial",
            "monthly": "Monthly",
            "annual": "Annual",
            "manual": "Manual Activation"
        }

        return names.get(
            self.plan,
            self.plan.title()
        )

    # =====================================================
    # DISPLAY STATUS
    # =====================================================

    @property
    def status_name(self):

        names = {
            "pending": "Payment Pending",
            "trial": "Trial",
            "active": "Active",
            "expired": "Expired",
            "maintenance": "Maintenance",
            "failed": "Payment Failed",
            "cancelled": "Cancelled",
            "manually_active": "Manually Activated",
            "manually_deactivated": "Manually Deactivated"
        }

        return names.get(
            self.status,
            self.status.title()
        )

    # =====================================================
    # ACTIVATE MANUALLY
    # =====================================================

    def activate_manually(self, admin_user):
        """
        System Administrator manually activates the
        subscription/company.
        """

        now = datetime.now(timezone.utc)

        self.manually_activated = True
        self.manually_activated_by = admin_user.id
        self.manually_activated_at = now

        # Clear manual deactivation
        self.manually_deactivated = False
        self.manually_deactivated_by = None
        self.manually_deactivated_at = None

        self.status = "manually_active"
        self.activation_source = "system_admin"

        if self.company:
            self.company.is_active = True

    # =====================================================
    # DEACTIVATE MANUALLY
    # =====================================================

    def deactivate_manually(self, admin_user):
        """
        System Administrator manually deactivates the
        subscription/company.
        """

        now = datetime.now(timezone.utc)

        self.manually_deactivated = True
        self.manually_deactivated_by = admin_user.id
        self.manually_deactivated_at = now

        # Clear manual activation
        self.manually_activated = False
        self.manually_activated_by = None
        self.manually_activated_at = None

        self.status = "manually_deactivated"

        if self.company:
            self.company.is_active = False

    # =====================================================
    # CLEAR MANUAL OVERRIDE
    # =====================================================

    def clear_manual_override(self):
        """
        Removes both System Administrator manual overrides.

        This returns the subscription to normal automatic
        subscription control.
        """

        self.manually_activated = False
        self.manually_activated_by = None
        self.manually_activated_at = None

        self.manually_deactivated = False
        self.manually_deactivated_by = None
        self.manually_deactivated_at = None

    # =====================================================
    # REPRESENTATION
    # =====================================================

    def __repr__(self):
        return (
            f"<Subscription "
            f"id={self.id} "
            f"company_id={self.company_id} "
            f"plan={self.plan} "
            f"status={self.status}>"
        )
class NotificationAssignment(db.Model):
    __tablename__ = "notification_assignments"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
        index=True
    )

    notification_category = db.Column(
        db.String(50),
        nullable=False,
        index=True
    )

    enabled = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    company = db.relationship(
        "Company",
        backref=db.backref(
            "notification_assignments",
            cascade="all, delete-orphan"
        )
    )

    user = db.relationship(
        "User",
        backref=db.backref(
            "notification_assignments",
            cascade="all, delete-orphan"
        )
    )

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "user_id",
            "notification_category",
            name="uq_notification_assignment"
        ),
    )

class SystemSetting(db.Model):
    __tablename__ = "system_settings"

    id = db.Column(db.Integer, primary_key=True)

    maintenance_mode = db.Column(
        db.Boolean,
        default=False,
        nullable=False
    )

    maintenance_message = db.Column(
        db.Text,
        nullable=True
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False
    )

# ============================================================
# STAFF ATTENDANCE MODULE
# ============================================================

class AttendanceSettings(db.Model):
    __tablename__ = "attendance_settings"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        unique=True,
        index=True,
    )

    is_enabled = db.Column(db.Boolean, nullable=False, default=False)

    allow_face_verification = db.Column(
        db.Boolean, nullable=False, default=True
    )

    allow_fingerprint_verification = db.Column(
        db.Boolean, nullable=False, default=True
    )

    allow_cross_branch_clocking = db.Column(
        db.Boolean, nullable=False, default=True
    )

    require_biometric = db.Column(
        db.Boolean, nullable=False, default=True
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    company = db.relationship("Company")


class StaffAttendanceProfile(db.Model):
    __tablename__ = "staff_attendance_profiles"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True,
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
        index=True,
    )

    employee_number = db.Column(db.String(50), nullable=True)

    is_enabled = db.Column(
        db.Boolean, nullable=False, default=True
    )

    biometric_enrolled = db.Column(
        db.Boolean, nullable=False, default=False
    )

    enrolled_at = db.Column(
        db.DateTime(timezone=True), nullable=True
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    company = db.relationship("Company")
    user = db.relationship("User")

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "user_id",
            name="uq_attendance_profile_company_user",
        ),
        db.UniqueConstraint(
            "company_id",
            "employee_number",
            name="uq_attendance_employee_number",
        ),
    )

class AttendanceBiometric(db.Model):
    __tablename__ = "attendance_biometrics"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True,
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
        index=True,
    )

    biometric_type = db.Column(
        db.String(30),
        nullable=False,
    )  # webauthn / face

    credential_id = db.Column(
        db.String(512),
        nullable=True,
        unique=True,
    )

    public_key = db.Column(
        db.Text,
        nullable=True,
    )

    sign_count = db.Column(
        db.BigInteger,
        nullable=False,
        default=0,
    )

    provider_reference = db.Column(
        db.String(255),
        nullable=True,
    )

    encrypted_template = db.Column(
        db.LargeBinary,
        nullable=True,
    )

    is_active = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
    )

    enrolled_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    revoked_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True,
    )

    company = db.relationship("Company")
    user = db.relationship("User")

    __table_args__ = (
        db.Index(
            "ix_attendance_biometric_company_user",
            "company_id",
            "user_id",
        ),
    )

class AttendanceShift(db.Model):
    __tablename__ = "attendance_shifts"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True,
    )

    name = db.Column(db.String(100), nullable=False)

    start_time = db.Column(
        db.Time, nullable=False
    )

    end_time = db.Column(
        db.Time, nullable=False
    )

    grace_minutes = db.Column(
        db.Integer, nullable=False, default=0
    )

    # Monday = 0, Tuesday = 1 ... Sunday = 6.
    working_days = db.Column(
        db.JSON,
        nullable=False,
        default=list,
    )

    is_active = db.Column(
        db.Boolean, nullable=False, default=True
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    company = db.relationship("Company")
class StaffShiftAssignment(db.Model):
    __tablename__ = "staff_shift_assignments"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True,
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
        index=True,
    )

    shift_id = db.Column(
        db.Integer,
        db.ForeignKey("attendance_shifts.id"),
        nullable=False,
    )

    # Branch where this employee is expected to work.
    # Nullable temporarily to preserve existing assignments.
    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=True,
        index=True,
    )

    effective_from = db.Column(
        db.Date, nullable=False
    )

    effective_until = db.Column(
        db.Date, nullable=True
    )

    company = db.relationship("Company")
    user = db.relationship("User")
    shift = db.relationship("AttendanceShift")
    branch = db.relationship("Branch")


class AttendanceRecord(db.Model):
    __tablename__ = "attendance_records"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True,
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
        index=True,
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=False,
        index=True,
    )

    shift_id = db.Column(
        db.Integer,
        db.ForeignKey("attendance_shifts.id"),
        nullable=True,
    )

    attendance_date = db.Column(
        db.Date,
        nullable=False,
        index=True,
    )

    clock_in_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True,
    )

    clock_out_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True,
    )

    status = db.Column(
        db.String(30),
        nullable=False,
        default="present",
    )

    # Original arrival punctuality.
    arrival_status = db.Column(
        db.String(20),
        nullable=True,
    )

    verification_method = db.Column(
        db.String(30),
        nullable=True,
    )

    total_minutes = db.Column(
        db.Integer,
        nullable=True,
    )

    # Absence confirmation audit information.
    absence_reason = db.Column(
        db.Text,
        nullable=True,
    )

    absence_marked_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True,
    )

    absence_marked_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True,
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    company = db.relationship("Company")

    # Employee whose attendance is being recorded.
    user = db.relationship(
        "User",
        foreign_keys=[user_id],
    )

    # Attendance officer who confirmed the absence.
    absence_marker = db.relationship(
        "User",
        foreign_keys=[absence_marked_by],
    )

    branch = db.relationship("Branch")

    shift = db.relationship("AttendanceShift")

    events = db.relationship(
        "AttendanceEvent",
        back_populates="attendance",
        order_by="AttendanceEvent.created_at",
    )

    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "user_id",
            "attendance_date",
            name="uq_attendance_company_user_date",
        ),
    )


class AttendanceEvent(db.Model):
    __tablename__ = "attendance_events"

    id = db.Column(db.Integer, primary_key=True)

    attendance_id = db.Column(
        db.Integer,
        db.ForeignKey("attendance_records.id"),
        nullable=False,
        index=True,
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True,
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
        index=True,
    )

    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id"),
        nullable=False,
    )
    initiated_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True,
        index=True,
    )

    initiator = db.relationship(
        "User",
        foreign_keys=[initiated_by],
    )

    notes = db.Column(
        db.Text,
        nullable=True,
    )

    event_type = db.Column(
        db.String(30),
        nullable=False,
    )
    # clock_in
    # clock_out
    # correction
    # incomplete_marked
    # absence_marked
    # absence_reversed

    verification_method = db.Column(
        db.String(30), nullable=True
    )

    source = db.Column(
        db.String(30),
        nullable=False,
        default="browser",
    )  # browser / mobile_browser

    ip_address = db.Column(
        db.String(45), nullable=True
    )

    user_agent = db.Column(
        db.String(500), nullable=True
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    attendance = db.relationship(
        "AttendanceRecord",
        back_populates="events",
    )

    company = db.relationship("Company")
    branch = db.relationship("Branch")

class AttendanceCorrection(db.Model):
    __tablename__ = "attendance_corrections"

    id = db.Column(db.Integer, primary_key=True)

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True,
    )

    attendance_id = db.Column(
        db.Integer,
        db.ForeignKey("attendance_records.id"),
        nullable=False,
        index=True,
    )

    requested_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
    )

    approved_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True,
    )

    reason = db.Column(
        db.Text, nullable=False
    )

    old_clock_in_at = db.Column(
        db.DateTime(timezone=True), nullable=True
    )

    new_clock_in_at = db.Column(
        db.DateTime(timezone=True), nullable=True
    )

    old_clock_out_at = db.Column(
        db.DateTime(timezone=True), nullable=True
    )

    new_clock_out_at = db.Column(
        db.DateTime(timezone=True), nullable=True
    )

    status = db.Column(
        db.String(20),
        nullable=False,
        default="pending",
    )  # pending / approved / rejected

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    reviewed_at = db.Column(
        db.DateTime(timezone=True), nullable=True
    )

    company = db.relationship("Company")
    attendance = db.relationship("AttendanceRecord")

    requester = db.relationship(
        "User",
        foreign_keys=[requested_by],
    )

    approver = db.relationship(
        "User",
        foreign_keys=[approved_by],
    )


class CustomerPushSubscription(db.Model):
    __tablename__ = "customer_push_subscriptions"

    id = db.Column(
        db.Integer,
        primary_key=True,
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True,
    )

    storefront_id = db.Column(
        db.Integer,
        db.ForeignKey("storefronts.id"),
        nullable=False,
        index=True,
    )

    # Secure anonymous browser identifier.
    browser_token_hash = db.Column(
        db.String(64),
        nullable=False,
        index=True,
    )

    endpoint = db.Column(
        db.Text,
        nullable=False,
    )

    p256dh = db.Column(
        db.Text,
        nullable=False,
    )

    auth = db.Column(
        db.Text,
        nullable=False,
    )

    user_agent = db.Column(
        db.Text,
        nullable=True,
    )

    is_active = db.Column(
        db.Boolean,
        default=True,
        nullable=False,
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    company = db.relationship("Company")

    storefront = db.relationship("Storefront")

    order_links = db.relationship(
        "CustomerPushSubscriptionOrder",
        back_populates="subscription",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        db.UniqueConstraint(
            "storefront_id",
            "endpoint",
            name="uq_customer_push_storefront_endpoint",
        ),
    )


class CustomerPushSubscriptionOrder(db.Model):
    __tablename__ = "customer_push_subscription_orders"

    id = db.Column(
        db.Integer,
        primary_key=True,
    )

    subscription_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "customer_push_subscriptions.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    order_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "online_orders.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    subscription = db.relationship(
        "CustomerPushSubscription",
        back_populates="order_links",
    )

    order = db.relationship("OnlineOrder")

    __table_args__ = (
        db.UniqueConstraint(
            "subscription_id",
            "order_id",
            name="uq_customer_push_subscription_order",
        ),
    )
