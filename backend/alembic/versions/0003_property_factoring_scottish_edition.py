"""Property factoring (Scottish edition): title-deed shares and responsibilities, Written Statement of Services,
maintenance funds (append-only movements), budgets, quotations, contractor invoices and reviews, buildings insurance,
complaints, arrears steps and the AI decision log; contractor approval fields on vendors.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-27 18:53:15.342945
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('ai_decisions',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('agent_key', sa.String(length=40), nullable=False),
    sa.Column('decision_type', sa.String(length=40), nullable=False),
    sa.Column('subject_type', sa.String(length=40), nullable=False),
    sa.Column('subject_id', sa.UUID(), nullable=True),
    sa.Column('summary', sa.String(length=300), nullable=False),
    sa.Column('outcome', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('reasons', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('rules', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('confidence', sa.Numeric(precision=4, scale=3), nullable=True),
    sa.Column('source', sa.String(length=10), nullable=False),
    sa.Column('model', sa.String(length=80), nullable=True),
    sa.Column('amount', sa.Numeric(precision=14, scale=2), nullable=True),
    sa.Column('status', sa.String(length=18), nullable=False),
    sa.Column('compliance', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('approval_id', sa.UUID(), nullable=True),
    sa.Column('result', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('applied_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('overridden_by', sa.UUID(), nullable=True),
    sa.Column('override_note', sa.Text(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_ai_decisions_project_id_projects')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ai_decisions'))
    )
    op.create_index(op.f('ix_ai_decisions_decision_type'), 'ai_decisions', ['decision_type'], unique=False)
    op.create_index(op.f('ix_ai_decisions_project_id'), 'ai_decisions', ['project_id'], unique=False)
    op.create_index(op.f('ix_ai_decisions_status'), 'ai_decisions', ['status'], unique=False)
    op.create_index('ix_ai_decisions_subject', 'ai_decisions', ['subject_type', 'subject_id'], unique=False)
    op.create_table('budgets',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('label', sa.String(length=80), nullable=False),
    sa.Column('period_start', sa.Date(), nullable=False),
    sa.Column('period_end', sa.Date(), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('explanation', sa.Text(), nullable=True),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('approved_by', sa.UUID(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_budgets_project_id_projects')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_budgets'))
    )
    op.create_index(op.f('ix_budgets_project_id'), 'budgets', ['project_id'], unique=False)
    op.create_table('service_statements',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('effective_from', sa.Date(), nullable=False),
    sa.Column('services_text', sa.Text(), nullable=False),
    sa.Column('management_fee', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('fee_frequency', sa.String(length=12), nullable=False),
    sa.Column('delegated_authority_limit', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('emergency_spend_limit', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('quotes_required_above', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('quotes_required', sa.Integer(), nullable=False),
    sa.Column('consultation_required_above', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('emergency_response_hours', sa.Integer(), nullable=False),
    sa.Column('urgent_response_days', sa.Integer(), nullable=False),
    sa.Column('routine_response_days', sa.Integer(), nullable=False),
    sa.Column('complaint_ack_days', sa.Integer(), nullable=False),
    sa.Column('complaint_stage1_days', sa.Integer(), nullable=False),
    sa.Column('complaint_stage2_days', sa.Integer(), nullable=False),
    sa.Column('invoice_tolerance_percent', sa.Numeric(precision=5, scale=2), nullable=False),
    sa.Column('debt_steps', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('insurance_summary', sa.Text(), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_service_statements_project_id_projects')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_service_statements')),
    sa.UniqueConstraint('project_id', 'version', name=op.f('uq_service_statements_project_id_version'))
    )
    op.create_index(op.f('ix_service_statements_project_id'), 'service_statements', ['project_id'], unique=False)
    op.create_table('cost_groups',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('tower_id', sa.UUID(), nullable=True),
    sa.Column('code', sa.String(length=40), nullable=False),
    sa.Column('name', sa.String(length=160), nullable=False),
    sa.Column('deed_reference', sa.String(length=160), nullable=True),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_cost_groups_project_id_projects')),
    sa.ForeignKeyConstraint(['tower_id'], ['towers.id'], name=op.f('fk_cost_groups_tower_id_towers')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_cost_groups')),
    sa.UniqueConstraint('project_id', 'code', name=op.f('uq_cost_groups_project_id_code'))
    )
    op.create_index(op.f('ix_cost_groups_project_id'), 'cost_groups', ['project_id'], unique=False)
    op.create_index(op.f('ix_cost_groups_tower_id'), 'cost_groups', ['tower_id'], unique=False)
    op.create_table('arrears_actions',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('unit_id', sa.UUID(), nullable=False),
    sa.Column('step', sa.String(length=30), nullable=False),
    sa.Column('amount_overdue', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('oldest_due_date', sa.Date(), nullable=False),
    sa.Column('decision_id', sa.UUID(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_arrears_actions_project_id_projects')),
    sa.ForeignKeyConstraint(['unit_id'], ['units.id'], name=op.f('fk_arrears_actions_unit_id_units')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_arrears_actions')),
    sa.UniqueConstraint('unit_id', 'step', 'oldest_due_date', name=op.f('uq_arrears_actions_unit_id_step_oldest_due_date'))
    )
    op.create_index(op.f('ix_arrears_actions_project_id'), 'arrears_actions', ['project_id'], unique=False)
    op.create_index(op.f('ix_arrears_actions_unit_id'), 'arrears_actions', ['unit_id'], unique=False)
    op.create_table('budget_lines',
    sa.Column('budget_id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('category', sa.String(length=40), nullable=False),
    sa.Column('cost_group_id', sa.UUID(), nullable=True),
    sa.Column('amount', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('explanation', sa.Text(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['budget_id'], ['budgets.id'], name=op.f('fk_budget_lines_budget_id_budgets'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['cost_group_id'], ['cost_groups.id'], name=op.f('fk_budget_lines_cost_group_id_cost_groups')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_budget_lines_project_id_projects')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_budget_lines')),
    sa.UniqueConstraint('budget_id', 'category', 'cost_group_id', name=op.f('uq_budget_lines_budget_id_category_cost_group_id'))
    )
    op.create_index(op.f('ix_budget_lines_budget_id'), 'budget_lines', ['budget_id'], unique=False)
    op.create_index(op.f('ix_budget_lines_cost_group_id'), 'budget_lines', ['cost_group_id'], unique=False)
    op.create_index(op.f('ix_budget_lines_project_id'), 'budget_lines', ['project_id'], unique=False)
    op.create_table('complaints',
    sa.Column('number', sa.String(length=30), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('unit_id', sa.UUID(), nullable=True),
    sa.Column('raised_by', sa.UUID(), nullable=True),
    sa.Column('subject', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('category', sa.String(length=30), nullable=False),
    sa.Column('stage', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=14), nullable=False),
    sa.Column('received_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('ack_due', sa.Date(), nullable=True),
    sa.Column('response_due', sa.Date(), nullable=True),
    sa.Column('acknowledged_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('responded_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('response', sa.Text(), nullable=True),
    sa.Column('responded_by', sa.UUID(), nullable=True),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_complaints_project_id_projects')),
    sa.ForeignKeyConstraint(['unit_id'], ['units.id'], name=op.f('fk_complaints_unit_id_units')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_complaints')),
    sa.UniqueConstraint('number', name=op.f('uq_complaints_number'))
    )
    op.create_index(op.f('ix_complaints_project_id'), 'complaints', ['project_id'], unique=False)
    op.create_index(op.f('ix_complaints_unit_id'), 'complaints', ['unit_id'], unique=False)
    op.create_table('cost_shares',
    sa.Column('cost_group_id', sa.UUID(), nullable=False),
    sa.Column('unit_id', sa.UUID(), nullable=False),
    sa.Column('share', sa.Numeric(precision=9, scale=6), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('share > 0 AND share <= 1', name=op.f('ck_cost_shares_share_range')),
    sa.ForeignKeyConstraint(['cost_group_id'], ['cost_groups.id'], name=op.f('fk_cost_shares_cost_group_id_cost_groups'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['unit_id'], ['units.id'], name=op.f('fk_cost_shares_unit_id_units')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_cost_shares')),
    sa.UniqueConstraint('cost_group_id', 'unit_id', name=op.f('uq_cost_shares_cost_group_id_unit_id'))
    )
    op.create_index(op.f('ix_cost_shares_cost_group_id'), 'cost_shares', ['cost_group_id'], unique=False)
    op.create_index(op.f('ix_cost_shares_unit_id'), 'cost_shares', ['unit_id'], unique=False)
    op.create_table('deed_responsibilities',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('item', sa.String(length=160), nullable=False),
    sa.Column('keywords', postgresql.ARRAY(sa.String(length=60)), nullable=False),
    sa.Column('responsibility', sa.String(length=12), nullable=False),
    sa.Column('cost_group_id', sa.UUID(), nullable=True),
    sa.Column('deed_reference', sa.String(length=160), nullable=False),
    sa.Column('explanation', sa.Text(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.CheckConstraint("responsibility IN ('communal', 'homeowner')", name=op.f('ck_deed_responsibilities_responsibility_kind')),
    sa.ForeignKeyConstraint(['cost_group_id'], ['cost_groups.id'], name=op.f('fk_deed_responsibilities_cost_group_id_cost_groups')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_deed_responsibilities_project_id_projects')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_deed_responsibilities'))
    )
    op.create_index(op.f('ix_deed_responsibilities_cost_group_id'), 'deed_responsibilities', ['cost_group_id'], unique=False)
    op.create_index(op.f('ix_deed_responsibilities_project_id'), 'deed_responsibilities', ['project_id'], unique=False)
    op.create_table('insurance_policies',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('cost_group_id', sa.UUID(), nullable=True),
    sa.Column('insurer', sa.String(length=160), nullable=False),
    sa.Column('broker', sa.String(length=160), nullable=True),
    sa.Column('policy_number', sa.String(length=80), nullable=False),
    sa.Column('cover', sa.String(length=200), nullable=False),
    sa.Column('sum_insured', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('premium', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('excess', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('start_date', sa.Date(), nullable=False),
    sa.Column('end_date', sa.Date(), nullable=False),
    sa.Column('valuation_date', sa.Date(), nullable=True),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('renewal_notes', sa.Text(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.ForeignKeyConstraint(['cost_group_id'], ['cost_groups.id'], name=op.f('fk_insurance_policies_cost_group_id_cost_groups')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_insurance_policies_project_id_projects')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_insurance_policies'))
    )
    op.create_index(op.f('ix_insurance_policies_cost_group_id'), 'insurance_policies', ['cost_group_id'], unique=False)
    op.create_index(op.f('ix_insurance_policies_project_id'), 'insurance_policies', ['project_id'], unique=False)
    op.create_table('maintenance_funds',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('cost_group_id', sa.UUID(), nullable=True),
    sa.Column('name', sa.String(length=160), nullable=False),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('balance', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('target_balance', sa.Numeric(precision=14, scale=2), nullable=True),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.CheckConstraint("kind IN ('float', 'sinking', 'reserve')", name=op.f('ck_maintenance_funds_fund_kind')),
    sa.ForeignKeyConstraint(['cost_group_id'], ['cost_groups.id'], name=op.f('fk_maintenance_funds_cost_group_id_cost_groups')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_maintenance_funds_project_id_projects')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_maintenance_funds'))
    )
    op.create_index(op.f('ix_maintenance_funds_cost_group_id'), 'maintenance_funds', ['cost_group_id'], unique=False)
    op.create_index(op.f('ix_maintenance_funds_project_id'), 'maintenance_funds', ['project_id'], unique=False)
    op.create_table('complaint_events',
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('complaint_id', sa.UUID(), nullable=False),
    sa.Column('to_status', sa.String(length=14), nullable=False),
    sa.Column('stage', sa.Integer(), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('actor_id', sa.UUID(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['complaint_id'], ['complaints.id'], name=op.f('fk_complaint_events_complaint_id_complaints')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_complaint_events'))
    )
    op.create_index(op.f('ix_complaint_events_complaint_id'), 'complaint_events', ['complaint_id'], unique=False)
    op.create_table('fund_transactions',
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('fund_id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('direction', sa.String(length=3), nullable=False),
    sa.Column('amount', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('balance_after', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('reference_type', sa.String(length=40), nullable=True),
    sa.Column('reference_id', sa.UUID(), nullable=True),
    sa.Column('description', sa.String(length=300), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.CheckConstraint("direction IN ('in', 'out')", name=op.f('ck_fund_transactions_direction')),
    sa.CheckConstraint('amount > 0', name=op.f('ck_fund_transactions_amount_positive')),
    sa.ForeignKeyConstraint(['fund_id'], ['maintenance_funds.id'], name=op.f('fk_fund_transactions_fund_id_maintenance_funds')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_fund_transactions_project_id_projects')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_fund_transactions'))
    )
    op.create_index(op.f('ix_fund_transactions_fund_id'), 'fund_transactions', ['fund_id'], unique=False)
    op.create_index(op.f('ix_fund_transactions_project_id'), 'fund_transactions', ['project_id'], unique=False)
    op.create_table('insurance_claims',
    sa.Column('number', sa.String(length=30), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('policy_id', sa.UUID(), nullable=True),
    sa.Column('unit_id', sa.UUID(), nullable=True),
    sa.Column('service_request_id', sa.UUID(), nullable=True),
    sa.Column('raised_by', sa.UUID(), nullable=True),
    sa.Column('incident_date', sa.Date(), nullable=False),
    sa.Column('peril', sa.String(length=40), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('estimated_cost', sa.Numeric(precision=14, scale=2), nullable=True),
    sa.Column('excess', sa.Numeric(precision=14, scale=2), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('insurer_reference', sa.String(length=80), nullable=True),
    sa.Column('loss_adjuster', sa.String(length=160), nullable=True),
    sa.Column('settlement_amount', sa.Numeric(precision=14, scale=2), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.ForeignKeyConstraint(['policy_id'], ['insurance_policies.id'], name=op.f('fk_insurance_claims_policy_id_insurance_policies')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_insurance_claims_project_id_projects')),
    sa.ForeignKeyConstraint(['service_request_id'], ['service_requests.id'], name=op.f('fk_insurance_claims_service_request_id_service_requests')),
    sa.ForeignKeyConstraint(['unit_id'], ['units.id'], name=op.f('fk_insurance_claims_unit_id_units')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_insurance_claims')),
    sa.UniqueConstraint('number', name=op.f('uq_insurance_claims_number'))
    )
    op.create_index(op.f('ix_insurance_claims_policy_id'), 'insurance_claims', ['policy_id'], unique=False)
    op.create_index(op.f('ix_insurance_claims_project_id'), 'insurance_claims', ['project_id'], unique=False)
    op.create_index(op.f('ix_insurance_claims_service_request_id'), 'insurance_claims', ['service_request_id'], unique=False)
    op.create_index(op.f('ix_insurance_claims_unit_id'), 'insurance_claims', ['unit_id'], unique=False)
    op.create_table('claim_events',
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('claim_id', sa.UUID(), nullable=False),
    sa.Column('to_status', sa.String(length=16), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('actor_id', sa.UUID(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['claim_id'], ['insurance_claims.id'], name=op.f('fk_claim_events_claim_id_insurance_claims')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_claim_events'))
    )
    op.create_index(op.f('ix_claim_events_claim_id'), 'claim_events', ['claim_id'], unique=False)
    op.create_table('contractor_invoices',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('vendor_id', sa.UUID(), nullable=False),
    sa.Column('work_order_id', sa.UUID(), nullable=True),
    sa.Column('cost_group_id', sa.UUID(), nullable=True),
    sa.Column('fund_id', sa.UUID(), nullable=True),
    sa.Column('supplier_reference', sa.String(length=60), nullable=False),
    sa.Column('description', sa.String(length=300), nullable=False),
    sa.Column('amount', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('vat', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('total', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('received_on', sa.Date(), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('held_reason', sa.Text(), nullable=True),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('payment_reference', sa.String(length=80), nullable=True),
    sa.Column('recharged', sa.Boolean(), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.CheckConstraint('total > 0', name=op.f('ck_contractor_invoices_total_positive')),
    sa.ForeignKeyConstraint(['cost_group_id'], ['cost_groups.id'], name=op.f('fk_contractor_invoices_cost_group_id_cost_groups')),
    sa.ForeignKeyConstraint(['fund_id'], ['maintenance_funds.id'], name=op.f('fk_contractor_invoices_fund_id_maintenance_funds')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_contractor_invoices_project_id_projects')),
    sa.ForeignKeyConstraint(['vendor_id'], ['vendors.id'], name=op.f('fk_contractor_invoices_vendor_id_vendors')),
    sa.ForeignKeyConstraint(['work_order_id'], ['work_orders.id'], name=op.f('fk_contractor_invoices_work_order_id_work_orders')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_contractor_invoices')),
    sa.UniqueConstraint('vendor_id', 'supplier_reference', name=op.f('uq_contractor_invoices_vendor_id_supplier_reference'))
    )
    op.create_index(op.f('ix_contractor_invoices_cost_group_id'), 'contractor_invoices', ['cost_group_id'], unique=False)
    op.create_index(op.f('ix_contractor_invoices_fund_id'), 'contractor_invoices', ['fund_id'], unique=False)
    op.create_index(op.f('ix_contractor_invoices_project_id'), 'contractor_invoices', ['project_id'], unique=False)
    op.create_index(op.f('ix_contractor_invoices_vendor_id'), 'contractor_invoices', ['vendor_id'], unique=False)
    op.create_index(op.f('ix_contractor_invoices_work_order_id'), 'contractor_invoices', ['work_order_id'], unique=False)
    op.create_table('contractor_reviews',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('vendor_id', sa.UUID(), nullable=False),
    sa.Column('work_order_id', sa.UUID(), nullable=False),
    sa.Column('quality', sa.Integer(), nullable=False),
    sa.Column('timeliness', sa.Integer(), nullable=False),
    sa.Column('to_standard', sa.Boolean(), nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('source', sa.String(length=10), nullable=False),
    sa.Column('reviewed_by', sa.UUID(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('quality BETWEEN 1 AND 5', name=op.f('ck_contractor_reviews_quality_range')),
    sa.CheckConstraint('timeliness BETWEEN 1 AND 5', name=op.f('ck_contractor_reviews_timeliness_range')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_contractor_reviews_project_id_projects')),
    sa.ForeignKeyConstraint(['vendor_id'], ['vendors.id'], name=op.f('fk_contractor_reviews_vendor_id_vendors')),
    sa.ForeignKeyConstraint(['work_order_id'], ['work_orders.id'], name=op.f('fk_contractor_reviews_work_order_id_work_orders')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_contractor_reviews')),
    sa.UniqueConstraint('work_order_id', name=op.f('uq_contractor_reviews_work_order_id'))
    )
    op.create_index(op.f('ix_contractor_reviews_project_id'), 'contractor_reviews', ['project_id'], unique=False)
    op.create_index(op.f('ix_contractor_reviews_vendor_id'), 'contractor_reviews', ['vendor_id'], unique=False)
    op.create_index(op.f('ix_contractor_reviews_work_order_id'), 'contractor_reviews', ['work_order_id'], unique=False)
    op.create_table('quote_requests',
    sa.Column('number', sa.String(length=30), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('tower_id', sa.UUID(), nullable=True),
    sa.Column('service_request_id', sa.UUID(), nullable=True),
    sa.Column('cost_group_id', sa.UUID(), nullable=True),
    sa.Column('category', sa.String(length=40), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('scope', sa.Text(), nullable=False),
    sa.Column('estimated_cost', sa.Numeric(precision=14, scale=2), nullable=True),
    sa.Column('quotes_needed', sa.Integer(), nullable=False),
    sa.Column('invited_vendor_ids', postgresql.ARRAY(sa.UUID()), nullable=False),
    sa.Column('due_date', sa.Date(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('awarded_quote_id', sa.UUID(), nullable=True),
    sa.Column('work_order_id', sa.UUID(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.ForeignKeyConstraint(['cost_group_id'], ['cost_groups.id'], name=op.f('fk_quote_requests_cost_group_id_cost_groups')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_quote_requests_project_id_projects')),
    sa.ForeignKeyConstraint(['service_request_id'], ['service_requests.id'], name=op.f('fk_quote_requests_service_request_id_service_requests')),
    sa.ForeignKeyConstraint(['tower_id'], ['towers.id'], name=op.f('fk_quote_requests_tower_id_towers')),
    sa.ForeignKeyConstraint(['work_order_id'], ['work_orders.id'], name=op.f('fk_quote_requests_work_order_id_work_orders')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_quote_requests')),
    sa.UniqueConstraint('number', name=op.f('uq_quote_requests_number'))
    )
    op.create_index(op.f('ix_quote_requests_cost_group_id'), 'quote_requests', ['cost_group_id'], unique=False)
    op.create_index(op.f('ix_quote_requests_project_id'), 'quote_requests', ['project_id'], unique=False)
    op.create_index(op.f('ix_quote_requests_service_request_id'), 'quote_requests', ['service_request_id'], unique=False)
    op.create_index(op.f('ix_quote_requests_tower_id'), 'quote_requests', ['tower_id'], unique=False)
    op.create_index(op.f('ix_quote_requests_work_order_id'), 'quote_requests', ['work_order_id'], unique=False)
    op.create_table('quotes',
    sa.Column('quote_request_id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('vendor_id', sa.UUID(), nullable=False),
    sa.Column('amount', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('vat', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('timescale_days', sa.Integer(), nullable=True),
    sa.Column('valid_until', sa.Date(), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('submitted_by', sa.UUID(), nullable=True),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('amount > 0', name=op.f('ck_quotes_amount_positive')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_quotes_project_id_projects')),
    sa.ForeignKeyConstraint(['quote_request_id'], ['quote_requests.id'], name=op.f('fk_quotes_quote_request_id_quote_requests')),
    sa.ForeignKeyConstraint(['vendor_id'], ['vendors.id'], name=op.f('fk_quotes_vendor_id_vendors')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_quotes')),
    sa.UniqueConstraint('quote_request_id', 'vendor_id', name=op.f('uq_quotes_quote_request_id_vendor_id'))
    )
    op.create_index(op.f('ix_quotes_project_id'), 'quotes', ['project_id'], unique=False)
    op.create_index(op.f('ix_quotes_quote_request_id'), 'quotes', ['quote_request_id'], unique=False)
    op.create_index(op.f('ix_quotes_vendor_id'), 'quotes', ['vendor_id'], unique=False)
    op.add_column('vendors', sa.Column('is_approved', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('vendors', sa.Column('insurance_expiry', sa.Date(), nullable=True))
    op.execute("""
        CREATE TRIGGER fund_transactions_append_only
        BEFORE UPDATE OR DELETE ON fund_transactions
        FOR EACH ROW EXECUTE FUNCTION reject_mutation();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS fund_transactions_append_only ON fund_transactions")
    op.drop_column('vendors', 'insurance_expiry')
    op.drop_column('vendors', 'is_approved')
    op.drop_index(op.f('ix_quotes_vendor_id'), table_name='quotes')
    op.drop_index(op.f('ix_quotes_quote_request_id'), table_name='quotes')
    op.drop_index(op.f('ix_quotes_project_id'), table_name='quotes')
    op.drop_table('quotes')
    op.drop_index(op.f('ix_quote_requests_work_order_id'), table_name='quote_requests')
    op.drop_index(op.f('ix_quote_requests_tower_id'), table_name='quote_requests')
    op.drop_index(op.f('ix_quote_requests_service_request_id'), table_name='quote_requests')
    op.drop_index(op.f('ix_quote_requests_project_id'), table_name='quote_requests')
    op.drop_index(op.f('ix_quote_requests_cost_group_id'), table_name='quote_requests')
    op.drop_table('quote_requests')
    op.drop_index(op.f('ix_contractor_reviews_work_order_id'), table_name='contractor_reviews')
    op.drop_index(op.f('ix_contractor_reviews_vendor_id'), table_name='contractor_reviews')
    op.drop_index(op.f('ix_contractor_reviews_project_id'), table_name='contractor_reviews')
    op.drop_table('contractor_reviews')
    op.drop_index(op.f('ix_contractor_invoices_work_order_id'), table_name='contractor_invoices')
    op.drop_index(op.f('ix_contractor_invoices_vendor_id'), table_name='contractor_invoices')
    op.drop_index(op.f('ix_contractor_invoices_project_id'), table_name='contractor_invoices')
    op.drop_index(op.f('ix_contractor_invoices_fund_id'), table_name='contractor_invoices')
    op.drop_index(op.f('ix_contractor_invoices_cost_group_id'), table_name='contractor_invoices')
    op.drop_table('contractor_invoices')
    op.drop_index(op.f('ix_claim_events_claim_id'), table_name='claim_events')
    op.drop_table('claim_events')
    op.drop_index(op.f('ix_insurance_claims_unit_id'), table_name='insurance_claims')
    op.drop_index(op.f('ix_insurance_claims_service_request_id'), table_name='insurance_claims')
    op.drop_index(op.f('ix_insurance_claims_project_id'), table_name='insurance_claims')
    op.drop_index(op.f('ix_insurance_claims_policy_id'), table_name='insurance_claims')
    op.drop_table('insurance_claims')
    op.drop_index(op.f('ix_fund_transactions_project_id'), table_name='fund_transactions')
    op.drop_index(op.f('ix_fund_transactions_fund_id'), table_name='fund_transactions')
    op.drop_table('fund_transactions')
    op.drop_index(op.f('ix_complaint_events_complaint_id'), table_name='complaint_events')
    op.drop_table('complaint_events')
    op.drop_index(op.f('ix_maintenance_funds_project_id'), table_name='maintenance_funds')
    op.drop_index(op.f('ix_maintenance_funds_cost_group_id'), table_name='maintenance_funds')
    op.drop_table('maintenance_funds')
    op.drop_index(op.f('ix_insurance_policies_project_id'), table_name='insurance_policies')
    op.drop_index(op.f('ix_insurance_policies_cost_group_id'), table_name='insurance_policies')
    op.drop_table('insurance_policies')
    op.drop_index(op.f('ix_deed_responsibilities_project_id'), table_name='deed_responsibilities')
    op.drop_index(op.f('ix_deed_responsibilities_cost_group_id'), table_name='deed_responsibilities')
    op.drop_table('deed_responsibilities')
    op.drop_index(op.f('ix_cost_shares_unit_id'), table_name='cost_shares')
    op.drop_index(op.f('ix_cost_shares_cost_group_id'), table_name='cost_shares')
    op.drop_table('cost_shares')
    op.drop_index(op.f('ix_complaints_unit_id'), table_name='complaints')
    op.drop_index(op.f('ix_complaints_project_id'), table_name='complaints')
    op.drop_table('complaints')
    op.drop_index(op.f('ix_budget_lines_project_id'), table_name='budget_lines')
    op.drop_index(op.f('ix_budget_lines_cost_group_id'), table_name='budget_lines')
    op.drop_index(op.f('ix_budget_lines_budget_id'), table_name='budget_lines')
    op.drop_table('budget_lines')
    op.drop_index(op.f('ix_arrears_actions_unit_id'), table_name='arrears_actions')
    op.drop_index(op.f('ix_arrears_actions_project_id'), table_name='arrears_actions')
    op.drop_table('arrears_actions')
    op.drop_index(op.f('ix_cost_groups_tower_id'), table_name='cost_groups')
    op.drop_index(op.f('ix_cost_groups_project_id'), table_name='cost_groups')
    op.drop_table('cost_groups')
    op.drop_index(op.f('ix_service_statements_project_id'), table_name='service_statements')
    op.drop_table('service_statements')
    op.drop_index(op.f('ix_budgets_project_id'), table_name='budgets')
    op.drop_table('budgets')
    op.drop_index('ix_ai_decisions_subject', table_name='ai_decisions')
    op.drop_index(op.f('ix_ai_decisions_status'), table_name='ai_decisions')
    op.drop_index(op.f('ix_ai_decisions_project_id'), table_name='ai_decisions')
    op.drop_index(op.f('ix_ai_decisions_decision_type'), table_name='ai_decisions')
    op.drop_table('ai_decisions')
