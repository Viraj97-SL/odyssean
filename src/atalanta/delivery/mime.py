"""Build the MIME message for SMTP (multipart/alternative plus inline-free PNG attachments)."""

from __future__ import annotations

from email.message import EmailMessage

from atalanta.delivery.models import OutgoingEmail


def build_mime(message: OutgoingEmail, sender: str) -> EmailMessage:
    """Plain-text body first, HTML alternative second, then PNG attachments."""
    mime = EmailMessage()
    mime["Subject"] = message.subject
    mime["From"] = sender
    mime["To"] = ", ".join(message.recipients)
    mime.set_content(message.text)
    mime.add_alternative(message.html, subtype="html")
    for attachment in message.attachments:
        mime.add_attachment(
            attachment.content,
            maintype="image",
            subtype="png",
            filename=attachment.filename,
        )
    return mime
