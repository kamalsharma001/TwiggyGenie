"""official dataset: spice 0-5, restaurant price band and opening hours

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_dishes_spice"), "dishes", type_="check")
    op.create_check_constraint(op.f("ck_dishes_spice"), "dishes", "spice_level BETWEEN 0 AND 5")
    op.add_column("restaurants", sa.Column("price_band", sa.SmallInteger(), nullable=True))
    op.add_column("restaurants", sa.Column("open_hours", sa.String(11), nullable=True))
    op.create_check_constraint(op.f("ck_restaurants_price_band"), "restaurants", "price_band BETWEEN 1 AND 4")


def downgrade() -> None:
    # Fails, changing nothing, while any dish has a spice level above 3. No data is rewritten.
    op.drop_constraint(op.f("ck_dishes_spice"), "dishes", type_="check")
    op.create_check_constraint(op.f("ck_dishes_spice"), "dishes", "spice_level BETWEEN 0 AND 3")
    op.drop_constraint(op.f("ck_restaurants_price_band"), "restaurants", type_="check")
    op.drop_column("restaurants", "open_hours")
    op.drop_column("restaurants", "price_band")
