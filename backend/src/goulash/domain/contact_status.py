"""One private negotiation status per buyer and supplier product."""

from enum import StrEnum


class ContactStatus(StrEnum):
    NOT_CONTACTED = "not_contacted"
    IN_CONTACT = "in_contact"
    NO_RESPONSE = "no_response"
    READY = "ready"
    DECLINED = "declined"
