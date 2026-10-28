from enum import Enum


class MeetingCallEventType(str, Enum):
    CALL_STARTED = "callStarted"
    CALL_ENDED = "callEnded"
    ROSTER_UPDATED = "rosterUpdated"


class SubscriptionLifecycleEvent(str, Enum):
    REAUTHORIZATION_REQUIRED = "reauthorizationRequired"
    SUBSCRIPTION_REMOVED = "subscriptionRemoved"
    MISSED = "missed"
