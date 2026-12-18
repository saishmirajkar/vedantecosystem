"""Several-day visitor passes with daily hours (Vedant edition).

A resident can pre-approve a guest for a range of days (up to 30), letting them in any number of times within the
same hours each day, e.g. 20-23 December, 10:00-22:00. The gate checks the code at every visit; outside those hours
the pass is refused and the guard asks the resident at the gate as for any walk-in.

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("visitor_passes", sa.Column("daily_start", sa.Time(), nullable=True))
    op.add_column("visitor_passes", sa.Column("daily_end", sa.Time(), nullable=True))
    op.create_check_constraint("ck_visitor_pass_daily_hours", "visitor_passes",
                               "(daily_start IS NULL AND daily_end IS NULL) OR "
                               "(daily_start IS NOT NULL AND daily_end IS NOT NULL AND daily_end > daily_start)")


def downgrade() -> None:
    op.drop_constraint("ck_visitor_pass_daily_hours", "visitor_passes", type_="check")
    op.drop_column("visitor_passes", "daily_end")
    op.drop_column("visitor_passes", "daily_start")
