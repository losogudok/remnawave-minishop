"""Anonymized fiscal payment archive table for 54-FZ retention on account deletion."""

from sqlalchemy import inspect
from sqlalchemy.engine import Connection

from db.fiscal_archive_models import DeletedPaymentFiscalRecord

from .engine import Migration


def _migration_0119_fiscal_payment_archive(connection: Connection) -> None:
    inspector = inspect(connection)
    table_name = DeletedPaymentFiscalRecord.__tablename__
    if table_name in set(inspector.get_table_names()):
        return
    DeletedPaymentFiscalRecord.__table__.create(bind=connection, checkfirst=True)


CHAIN_0119_FISCAL_PAYMENT_ARCHIVE: list[Migration] = [
    Migration(
        id="0119_fiscal_payment_archive",
        description="Create deleted_payment_fiscal_records table for anonymized 54-FZ retention",
        upgrade=_migration_0119_fiscal_payment_archive,
    )
]
