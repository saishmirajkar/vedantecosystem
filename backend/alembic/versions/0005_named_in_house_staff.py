"""Named in-house staff without logins (Vedant edition).

The facility manager adds the people of the in-house maintenance team by name (Team & vendors page) and assigns jobs
to them; nobody from the team signs in. They are `vendors` rows with `is_in_house` and the new `is_individual` flag.

On an installed system each former technician becomes such a named member (name, phone and skills kept), and the
technician's active work orders and preventive-maintenance schedules move to that member.

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

ACTIVE = "('pending_approval', 'open', 'assigned', 'in_progress', 'paused')"


def upgrade() -> None:
    op.add_column("vendors", sa.Column("is_individual", sa.Boolean(), nullable=False, server_default=sa.false()))
    bind = op.get_bind()
    techs = bind.execute(sa.text("""
        SELECT u.id, u.full_name, u.phone,
               COALESCE((SELECT array_agg(DISTINCT s ORDER BY s) FROM staff_profiles sp, unnest(sp.skills) s
                         WHERE sp.user_id = u.id), ARRAY[]::varchar[]) AS skills
        FROM users u
        WHERE u.id IN (SELECT a.user_id FROM user_role_assignments a JOIN roles r ON r.id = a.role_id
                       WHERE r.key = 'technician')
        ORDER BY u.full_name
    """)).all()
    for user_id, name, phone, skills in techs:
        member = bind.execute(sa.text("SELECT id FROM vendors WHERE is_individual AND name = :n"), {"n": name}).scalar()
        if member is None:
            member = bind.execute(sa.text("""
                INSERT INTO vendors (id, name, phone, services, contract_status, kyc_status, is_active, is_in_house,
                                     is_individual)
                VALUES (gen_random_uuid(), :n, :p, CAST(:s AS varchar(64)[]), 'active', 'verified', true, true, true)
                RETURNING id
            """), {"n": name, "p": phone, "s": list(skills)}).scalar()
        bind.execute(sa.text(f"""
            UPDATE work_orders SET vendor_id = :m, assignee_user_id = NULL, updated_at = now()
            WHERE assignee_user_id = :u AND status IN {ACTIVE}
        """), {"m": member, "u": user_id})
        bind.execute(sa.text("""
            UPDATE pm_schedules SET default_vendor_id = :m, default_assignee_id = NULL, updated_at = now()
            WHERE default_assignee_id = :u
        """), {"m": member, "u": user_id})


def downgrade() -> None:
    op.drop_column("vendors", "is_individual")
