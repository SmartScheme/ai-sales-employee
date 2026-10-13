from enum import StrEnum


class OutboxEventType(StrEnum):
    HOT_LEAD_ALERT = "HOT_LEAD_ALERT"
    HOT_LEAD_RECORDING = "HOT_LEAD_RECORDING"
    LIVE_HANDOFF_ALERT = "LIVE_HANDOFF_ALERT"
    CALLBACK_REQUEST = "CALLBACK_REQUEST"
    DAILY_REPORT = "DAILY_REPORT"
    CRM_SYNC = "CRM_SYNC"


class OutboxStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSED = "PROCESSED"
    FAILED = "FAILED"


class PermanentDeliveryError(Exception):
    """Retrying will not help (bad config, 4xx). Event goes straight to FAILED."""
