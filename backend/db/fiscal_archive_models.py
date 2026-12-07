"""Anonymized fiscal payment records retained after account deletion (e.g. 54-FZ)."""

from sqlalchemy import Column, DateTime, Float, Integer, String
from sqlalchemy.sql import func

from db.base import Base


class DeletedPaymentFiscalRecord(Base):
    """Non-PII accounting/fiscal snapshot preserved when a user deletes their account.

    No user identifier, email, Telegram ID, payment URL, or provider request
    snapshot is stored here; only the statutory fiscal transaction fields are
    retained so accounting stays intact while user PII is completely removed.
    """

    __tablename__ = "deleted_payment_fiscal_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    original_payment_id = Column(Integer, nullable=False, unique=True, index=True)
    provider = Column(String(64), nullable=False, index=True)
    provider_payment_id = Column(String(255), nullable=True, index=True)
    provider_method = Column(String(48), nullable=True)
    amount = Column(Float, nullable=False)
    currency = Column(String(16), nullable=False)
    status = Column(String(32), nullable=False, index=True)
    sale_mode = Column(String(64), nullable=True)
    tariff_key = Column(String(128), nullable=True)
    payment_created_at = Column(DateTime(timezone=True), nullable=True)
    archived_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
