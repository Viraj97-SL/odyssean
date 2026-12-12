"""Email delivery for the weekly snapshot (FR-41)."""

from atalanta.delivery.models import Attachment, OutgoingEmail, SendResult, mask_address
from atalanta.delivery.sender import send_email

__all__ = ["Attachment", "OutgoingEmail", "SendResult", "mask_address", "send_email"]
