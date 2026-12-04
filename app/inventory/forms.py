
from flask_wtf import FlaskForm

from wtforms import (
    SelectField,
    DecimalField,
    TextAreaField,
    SubmitField,
    Form,
    FieldList,
    FormField,
    IntegerField,
)

from wtforms.validators import (
    DataRequired,
    NumberRange,
    Optional,
)


# =========================================================
# INVENTORY ADJUSTMENT FORM
# =========================================================

class InventoryAdjustmentForm(FlaskForm):

    product_id = SelectField(
        "Product",
        coerce=int,
        validators=[
            DataRequired()
        ]
    )

    adjustment_type = SelectField(
        "Adjustment Type",
        choices=[
            ("increase", "Increase Stock"),
            ("decrease", "Decrease Stock"),
            ("set", "Set Stock Level"),
        ],
        validators=[
            DataRequired()
        ]
    )

    quantity = DecimalField(
        "Quantity",
        places=3,
        validators=[
            DataRequired(),
            NumberRange(
                min=0,
                message="Quantity must be greater than zero."
            )
        ]
    )

    notes = TextAreaField(
        "Reason / Notes",
        validators=[
            Optional()
        ]
    )

    submit = SubmitField(
        "Save Adjustment"
    )


# =========================================================
# INVENTORY RESERVATION FORM
# =========================================================

class InventoryReservationForm(FlaskForm):

    product_id = SelectField(
        "Product",
        coerce=int,
        validators=[
            DataRequired()
        ]
    )

    action = SelectField(
        "Action",
        choices=[
            ("reserve", "Reserve Stock"),
            ("release", "Release Reservation"),
        ],
        validators=[
            DataRequired()
        ]
    )

    quantity = DecimalField(
        "Quantity",
        places=3,
        validators=[
            DataRequired(),
            NumberRange(
                min=0.001,
                message="Quantity must be greater than zero."
            )
        ]
    )

    notes = TextAreaField(
        "Reason / Notes",
        validators=[
            Optional()
        ]
    )

    submit = SubmitField(
        "Save Reservation"
    )


# =========================================================
# STOCK TRANSFER ITEM FORM
# =========================================================

class StockTransferItemForm(Form):

    product_id = SelectField(
        "Product",
        coerce=int,
        validators=[
            DataRequired()
        ]
    )

    quantity = DecimalField(
        "Quantity",
        places=3,
        validators=[
            DataRequired(),
            NumberRange(
                min=0.001,
                message="Transfer quantity must be greater than zero."
            )
        ]
    )


# =========================================================
# CREATE STOCK TRANSFER FORM
# =========================================================

class StockTransferForm(FlaskForm):

    destination_branch_id = SelectField(
        "Destination Branch",
        coerce=int,
        validators=[
            DataRequired()
        ]
    )

    items = FieldList(
        FormField(StockTransferItemForm),
        min_entries=1,
        max_entries=100,
    )

    notes = TextAreaField(
        "Transfer Notes",
        validators=[
            Optional()
        ]
    )

    submit = SubmitField(
        "Create Stock Transfer"
    )


# =========================================================
# STOCK TRANSFER RECEIVING ITEM FORM
# =========================================================

class StockTransferReceiveItemForm(Form):

    item_id = IntegerField(
        validators=[
            DataRequired()
        ]
    )

    quantity = DecimalField(
        "Received Quantity",
        places=3,
        validators=[
            Optional(),
            NumberRange(
                min=0,
                message="Received quantity cannot be negative."
            )
        ]
    )


# =========================================================
# RECEIVE STOCK TRANSFER FORM
# =========================================================

class StockTransferReceiveForm(FlaskForm):

    items = FieldList(
        FormField(StockTransferReceiveItemForm),
        min_entries=1,
        max_entries=100,
    )

    notes = TextAreaField(
        "Receiving Notes",
        validators=[
            Optional()
        ]
    )

    submit = SubmitField(
        "Confirm Received Stock"
    )
