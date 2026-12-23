"""chat lock and chosen budgets"""

import sqlalchemy as sa
from alembic import op

revision = '0002'
down_revision = '0001'


def upgrade() -> None:
    op.add_column('conversations', sa.Column('busy_until', sa.Float(), server_default='0', nullable=False))
    op.add_column('users', sa.Column('budget_set', sa.Boolean(), server_default='false', nullable=False))
    # Accounts that differ from the default of ₹500 chose their budget. Guests did not say, so they stay unmarked.
    op.execute("UPDATE users SET budget_set = true WHERE email IS NOT NULL AND budget <> 500")


def downgrade() -> None:
    op.drop_column('users', 'budget_set')
    op.drop_column('conversations', 'busy_until')
