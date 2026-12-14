"""promocion_cumpleanos: consentimiento de promociones y descuento de cumpleaños

Revision ID: a7c41e2b9d03
Revises: c3e9a6d47f15
Create Date: 2026-12-14 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a7c41e2b9d03'
down_revision = 'c3e9a6d47f15'
branch_labels = None
depends_on = None


def upgrade():
    # Los clientes existentes quedan sin consentimiento: nunca dieron permiso para promociones.
    with op.batch_alter_table('cliente', schema=None) as batch_op:
        batch_op.add_column(sa.Column('acepta_promociones', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column('fecha_consentimiento', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('cumpleanos_descuento', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('cumpleanos_pct', sa.Integer(), nullable=True))

    with op.batch_alter_table('cita', schema=None) as batch_op:
        batch_op.add_column(sa.Column('acepta_promociones', sa.Boolean(), nullable=False, server_default=sa.false()))

    # La promoción queda apagada hasta que el dueño la active desde el panel.
    with op.batch_alter_table('negocios', schema=None) as batch_op:
        batch_op.add_column(sa.Column('cumpleanos_activo', sa.Boolean(), nullable=False, server_default=sa.false()))
        # 20 % a petición del cliente; se puede cambiar desde el panel.
        batch_op.add_column(sa.Column('descuento_cumpleanos_pct', sa.Integer(), nullable=True, server_default='20'))


def downgrade():
    with op.batch_alter_table('negocios', schema=None) as batch_op:
        batch_op.drop_column('descuento_cumpleanos_pct')
        batch_op.drop_column('cumpleanos_activo')

    with op.batch_alter_table('cita', schema=None) as batch_op:
        batch_op.drop_column('acepta_promociones')

    with op.batch_alter_table('cliente', schema=None) as batch_op:
        batch_op.drop_column('cumpleanos_pct')
        batch_op.drop_column('cumpleanos_descuento')
        batch_op.drop_column('fecha_consentimiento')
        batch_op.drop_column('acepta_promociones')
