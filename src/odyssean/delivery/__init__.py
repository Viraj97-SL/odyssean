"""Email delivery for the weekly snapshot (FR-41)."""

from odyssean.delivery.models import Attachment, OutgoingEmail, SendResult, mask_address
from odyssean.delivery.sender import send_email

__all__ = ["Attachment", "OutgoingEmail", "SendResult", "mask_address", "send_email"]
