"""Retire the technician role; jobs go to the in-house maintenance team (Vedant edition).

Field staff have no login in this edition. Each job is assigned to the in-house maintenance team or a vendor firm
(both kept in `vendors`, the team flagged `is_in_house`), and the facility manager records the work.

* `vendors.is_in_house` is added.
* On an installed system the in-house team record is created if missing.
* Active work orders and preventive-maintenance schedules assigned to technicians move to that team.
* Technician grants are switched off and the role retired, as migration 0003 did for helpdesk and vendor.

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

ACTIVE = "('pending_approval', 'open', 'assigned', 'in_progress', 'paused')"
TECH_USERS = """
    SELECT a.user_id FROM user_role_assignments a JOIN roles r ON r.id = a.role_id
    WHERE r.key = 'technician' AND r.is_system
"""


def upgrade() -> None:
    op.add_column("vendors", sa.Column("is_in_house", sa.Boolean(), nullable=False, server_default=sa.false()))
    bind = op.get_bind()
    installed = bind.execute(sa.text("SELECT EXISTS (SELECT 1 FROM companies)")).scalar()
    if installed:
        team = bind.execute(sa.text("SELECT id FROM vendors WHERE is_in_house ORDER BY created_at LIMIT 1")).scalar()
        if team is None:
            team = bind.execute(sa.text("""
                INSERT INTO vendors (id, name, services, contract_status, kyc_status, is_active, is_in_house)
                VALUES (gen_random_uuid(), 'In-house maintenance team',
                        ARRAY['plumbing', 'electrical', 'carpentry', 'civil', 'painting', 'housekeeping'],
                        'active', 'verified', true, true)
                RETURNING id
            """)).scalar()
        bind.execute(sa.text(f"""
            UPDATE work_orders SET vendor_id = :team, assignee_user_id = NULL, updated_at = now()
            WHERE status IN {ACTIVE} AND assignee_user_id IN ({TECH_USERS})
        """), {"team": team})
        bind.execute(sa.text(f"""
            UPDATE pm_schedules SET default_vendor_id = :team, default_assignee_id = NULL, updated_at = now()
            WHERE default_assignee_id IN ({TECH_USERS})
        """), {"team": team})
    op.execute("""
        UPDATE user_role_assignments SET is_active = false, ends_at = COALESCE(ends_at, now())
        WHERE is_active AND role_id IN (SELECT id FROM roles WHERE key = 'technician' AND is_system)
    """)
    op.execute("DELETE FROM role_permissions WHERE role_id IN (SELECT id FROM roles WHERE key = 'technician' AND is_system)")
    op.execute("""
        DELETE FROM roles r WHERE r.key = 'technician' AND r.is_system
          AND NOT EXISTS (SELECT 1 FROM user_role_assignments a WHERE a.role_id = r.id)
    """)
    op.execute("UPDATE roles SET name = name || ' (retired)', is_system = false WHERE key = 'technician' AND is_system")
    # The AI catalogue row for the renamed tool (the tools themselves are defined in code).
    op.execute("""
        UPDATE agent_tools SET name = 'get_team_workload',
          description = 'The in-house maintenance team and vendor firms with services and open job counts '
                        '(use to pick who a job goes to).'
        WHERE name = 'get_technician_workload'
    """)


def downgrade() -> None:
    # Grants and assignments are not restored: re-grant roles deliberately if this edition is rolled back.
    op.drop_column("vendors", "is_in_house")
