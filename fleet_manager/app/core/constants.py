from enum import StrEnum


class AccountStatus(StrEnum):
    WARMUP = "warmup"
    ACTIVE = "active"
    FLOOD = "flood"
    SLEEPING = "sleeping"
    BANNED = "banned"


class WarmupTier(StrEnum):
    FRESH = "fresh"
    BASIC = "basic"
    INTERMEDIATE = "intermediate"
    READY = "ready"


class TaskType(StrEnum):
    SEND_MESSAGE = "send_message"
    JOIN_GROUP = "join_group"
    REACT = "react"
    RESOLVE_USERNAME = "resolve_username"
    INVITE_TO_GROUP = "invite_to_group"
    WARMUP_ACTION = "warmup_action"


class UseCase(StrEnum):
    REACTIONS = "reactions"
    JOIN_GROUPS = "join_groups"
    COLD_DM = "cold_dm"
    INVITING = "inviting"


class TaskStatus(StrEnum):
    QUEUED = "queued"
    EXECUTING = "executing"
    COMPLETE = "complete"
    FAILED = "failed"
    DEFERRED = "deferred"
