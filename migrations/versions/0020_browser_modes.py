from pathlib import Path

from alembic import op

revision = "0020"
down_revision = "0019"


def upgrade():
    op.get_bind().exec_driver_sql(Path(__file__).with_suffix(".sql").read_text())


def downgrade():
    raise RuntimeError("Restore a backup to preserve browser execution history")
