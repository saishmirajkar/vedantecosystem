"""Retire the helpdesk and vendor roles (Vedant edition).

The facility manager triages requests and assigns vendors directly; vendors have no login. Active grants of the two
roles are revoked (kept as history), the roles lose their permissions, and a role nobody was ever granted is
removed. Roles still referenced by past grants stay as "(retired)" custom roles so the history keeps its meaning.

Revision ID: 0003
Revises: 0002
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

RETIRED = "('helpdesk', 'vendor')"


def upgrade() -> None:
    op.execute(f"""
        UPDATE user_role_assignments SET is_active = false, ends_at = COALESCE(ends_at, now())
        WHERE is_active AND role_id IN (SELECT id FROM roles WHERE key IN {RETIRED} AND is_system)
    """)
    op.execute(f"DELETE FROM role_permissions WHERE role_id IN (SELECT id FROM roles WHERE key IN {RETIRED} AND is_system)")
    op.execute(f"""
        DELETE FROM roles r WHERE r.key IN {RETIRED} AND r.is_system
          AND NOT EXISTS (SELECT 1 FROM user_role_assignments a WHERE a.role_id = r.id)
    """)
    op.execute(f"""
        UPDATE roles SET name = name || ' (retired)', is_system = false
        WHERE key IN {RETIRED} AND is_system
    """)
    # Breach escalation is two levels in this edition (managers, then the owner); stored settings keep any
    # client-specific steps, so only the old default is rewritten.
    op.execute("""
        UPDATE projects SET settings = jsonb_set(settings, '{property,escalation_minutes}', '[0, 1440]'::jsonb)
        WHERE settings #> '{property,escalation_minutes}' = '[0, 240, 1440]'::jsonb
    """)


def downgrade() -> None:
    # Grants are not restored: re-grant roles deliberately if this edition is rolled back.
    pass
