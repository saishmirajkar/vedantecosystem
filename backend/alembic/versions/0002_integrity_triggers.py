"""Integrity triggers: append-only ledger and audit log.

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION reject_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'table % is append-only (% rejected)', TG_TABLE_NAME, TG_OP
                USING ERRCODE = 'integrity_constraint_violation';
        END;
        $$ LANGUAGE plpgsql;
    """)
    for table in ("ledger_entries", "audit_logs"):
        op.execute(f"""
            CREATE TRIGGER {table}_append_only
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION reject_mutation();
        """)
    # A ledger entry is either a debit or a credit, never negative.
    op.execute("ALTER TABLE ledger_entries ADD CONSTRAINT ck_ledger_entries_one_side "
               "CHECK (debit >= 0 AND credit >= 0 AND (debit = 0 OR credit = 0))")
    op.execute("ALTER TABLE service_slots ADD CONSTRAINT ck_service_slots_capacity CHECK (booked >= 0 AND booked <= capacity)")
    op.execute("ALTER TABLE amenity_bookings ADD CONSTRAINT ck_amenity_bookings_range CHECK (ends_at > starts_at)")
    op.execute("ALTER TABLE visitor_passes ADD CONSTRAINT ck_visitor_passes_window CHECK (valid_until > valid_from)")


def downgrade() -> None:
    op.execute("ALTER TABLE visitor_passes DROP CONSTRAINT IF EXISTS ck_visitor_passes_window")
    op.execute("ALTER TABLE amenity_bookings DROP CONSTRAINT IF EXISTS ck_amenity_bookings_range")
    op.execute("ALTER TABLE service_slots DROP CONSTRAINT IF EXISTS ck_service_slots_capacity")
    op.execute("ALTER TABLE ledger_entries DROP CONSTRAINT IF EXISTS ck_ledger_entries_one_side")
    for table in ("ledger_entries", "audit_logs"):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table}")
    op.execute("DROP FUNCTION IF EXISTS reject_mutation()")
