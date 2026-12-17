"""Domain enumerations and strict state-machine transition maps."""

from __future__ import annotations

from enum import StrEnum


class JobStatus(StrEnum):
    DRAFT = "DRAFT"
    QUEUED = "QUEUED"
    WAITING_PREREQ = "WAITING_PREREQ"
    LEASED = "LEASED"
    RUNNING = "RUNNING"
    PAUSE_REQUESTED = "PAUSE_REQUESTED"
    PAUSED = "PAUSED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    CANCELLED = "CANCELLED"
    RETRY_WAIT = "RETRY_WAIT"
    FAILED = "FAILED"
    SUCCEEDED = "SUCCEEDED"
    BLOCKED = "BLOCKED"


class ProductionStatus(StrEnum):
    IDEA = "IDEA"
    SCRIPT = "SCRIPT"
    STORYBOARD = "STORYBOARD"
    PREVIEW = "PREVIEW"
    RENDERING = "RENDERING"
    EDITING = "EDITING"
    QC_PENDING = "QC_PENDING"
    REVISION = "REVISION"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    APPROVED = "APPROVED"
    ARCHIVED = "ARCHIVED"
    FAILED = "FAILED"


class PublishStatus(StrEnum):
    DRAFT = "DRAFT"
    NEEDS_CONSENT = "NEEDS_CONSENT"
    SCHEDULED = "SCHEDULED"
    UPLOADING = "UPLOADING"
    PROCESSING = "PROCESSING"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"
    BLOCKED_EXTERNAL = "BLOCKED_EXTERNAL"
    UNKNOWN_REMOTE_STATE = "UNKNOWN_REMOTE_STATE"
    USER_REPORTED_PUBLISHED = "USER_REPORTED_PUBLISHED"


class PublishMode(StrEnum):
    LOCAL_DRAFT = "LOCAL_DRAFT"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    AUTO_WHERE_ALLOWED = "AUTO_WHERE_ALLOWED"


class RenderProfile(StrEnum):
    PREVIEW = "preview"
    BALANCED = "balanced"
    PREMIUM = "premium"


class Platform(StrEnum):
    YOUTUBE = "youtube"
    INSTAGRAM = "instagram"
    TIKTOK = "tiktok"


class Severity(StrEnum):
    INFO = "info"
    MINOR = "minor"
    MAJOR = "major"
    CRITICAL = "critical"


class QCDecision(StrEnum):
    PASS = "pass"
    REVISE = "revise"
    NEEDS_REVIEW = "needs_review"
    BLOCKED = "blocked"


ALLOWED_JOB_TRANSITIONS: dict[JobStatus, set[JobStatus]] = {
    JobStatus.DRAFT: {JobStatus.QUEUED, JobStatus.WAITING_PREREQ, JobStatus.CANCELLED},
    JobStatus.QUEUED: {JobStatus.LEASED, JobStatus.WAITING_PREREQ, JobStatus.CANCELLED, JobStatus.BLOCKED, JobStatus.PAUSED},
    JobStatus.WAITING_PREREQ: {JobStatus.QUEUED, JobStatus.PAUSED, JobStatus.CANCELLED, JobStatus.FAILED, JobStatus.BLOCKED},
    JobStatus.LEASED: {
        JobStatus.RUNNING,
        JobStatus.QUEUED,  # lease recovery
        JobStatus.WAITING_PREREQ,
        JobStatus.CANCEL_REQUESTED,
        JobStatus.CANCELLED,
        JobStatus.FAILED,
        JobStatus.BLOCKED,
    },
    JobStatus.RUNNING: {
        JobStatus.PAUSE_REQUESTED,
        JobStatus.PAUSED,
        JobStatus.CANCEL_REQUESTED,
        JobStatus.CANCELLED,
        JobStatus.RETRY_WAIT,
        JobStatus.FAILED,
        JobStatus.SUCCEEDED,
        JobStatus.BLOCKED,
        JobStatus.QUEUED,  # crash lease recovery
    },
    JobStatus.PAUSE_REQUESTED: {
        JobStatus.PAUSED,
        JobStatus.RUNNING,
        JobStatus.SUCCEEDED,
        JobStatus.FAILED,
        JobStatus.CANCELLED,
    },
    JobStatus.PAUSED: {JobStatus.QUEUED, JobStatus.CANCELLED},
    JobStatus.CANCEL_REQUESTED: {JobStatus.CANCELLED, JobStatus.FAILED, JobStatus.SUCCEEDED},
    JobStatus.RETRY_WAIT: {JobStatus.QUEUED, JobStatus.CANCELLED, JobStatus.FAILED, JobStatus.PAUSED},
    JobStatus.FAILED: {JobStatus.QUEUED},  # explicit user retry creates new attempt
    JobStatus.BLOCKED: {JobStatus.QUEUED, JobStatus.CANCELLED},
    JobStatus.CANCELLED: {JobStatus.QUEUED},  # explicit user retry
    JobStatus.SUCCEEDED: set(),
}

ALLOWED_PRODUCTION_TRANSITIONS: dict[ProductionStatus, set[ProductionStatus]] = {
    ProductionStatus.IDEA: {ProductionStatus.SCRIPT, ProductionStatus.FAILED, ProductionStatus.ARCHIVED},
    ProductionStatus.SCRIPT: {
        ProductionStatus.STORYBOARD,
        ProductionStatus.REVISION,
        ProductionStatus.FAILED,
    },
    ProductionStatus.STORYBOARD: {
        ProductionStatus.PREVIEW,
        ProductionStatus.RENDERING,
        ProductionStatus.REVISION,
        ProductionStatus.FAILED,
    },
    ProductionStatus.PREVIEW: {
        ProductionStatus.RENDERING,
        ProductionStatus.REVISION,
        ProductionStatus.FAILED,
    },
    ProductionStatus.RENDERING: {
        ProductionStatus.EDITING,
        ProductionStatus.REVISION,
        ProductionStatus.FAILED,
    },
    ProductionStatus.EDITING: {
        ProductionStatus.QC_PENDING,
        ProductionStatus.REVISION,
        ProductionStatus.FAILED,
    },
    ProductionStatus.QC_PENDING: {
        ProductionStatus.REVISION,
        ProductionStatus.NEEDS_REVIEW,
        ProductionStatus.APPROVED,
        ProductionStatus.FAILED,
    },
    ProductionStatus.REVISION: {
        ProductionStatus.SCRIPT,
        ProductionStatus.STORYBOARD,
        ProductionStatus.PREVIEW,
        ProductionStatus.RENDERING,
        ProductionStatus.EDITING,
        ProductionStatus.QC_PENDING,
        ProductionStatus.NEEDS_REVIEW,
        ProductionStatus.FAILED,
    },
    ProductionStatus.NEEDS_REVIEW: {
        ProductionStatus.APPROVED,
        ProductionStatus.REVISION,
        ProductionStatus.ARCHIVED,
        ProductionStatus.FAILED,
    },
    ProductionStatus.APPROVED: {ProductionStatus.REVISION, ProductionStatus.ARCHIVED},
    ProductionStatus.FAILED: {ProductionStatus.REVISION, ProductionStatus.IDEA, ProductionStatus.ARCHIVED},
    ProductionStatus.ARCHIVED: set(),
}

ALLOWED_PUBLISH_TRANSITIONS: dict[PublishStatus, set[PublishStatus]] = {
    PublishStatus.DRAFT: {
        PublishStatus.NEEDS_CONSENT,
        PublishStatus.SCHEDULED,
        PublishStatus.BLOCKED_EXTERNAL,
        PublishStatus.USER_REPORTED_PUBLISHED,
        PublishStatus.FAILED,
    },
    PublishStatus.NEEDS_CONSENT: {
        PublishStatus.SCHEDULED,
        PublishStatus.DRAFT,
        PublishStatus.BLOCKED_EXTERNAL,
        PublishStatus.USER_REPORTED_PUBLISHED,
        PublishStatus.FAILED,
    },
    PublishStatus.SCHEDULED: {
        PublishStatus.UPLOADING,
        PublishStatus.DRAFT,
        PublishStatus.BLOCKED_EXTERNAL,
        PublishStatus.FAILED,
    },
    PublishStatus.UPLOADING: {
        PublishStatus.PROCESSING,
        PublishStatus.PUBLISHED,
        PublishStatus.FAILED,
        PublishStatus.BLOCKED_EXTERNAL,
        PublishStatus.UNKNOWN_REMOTE_STATE,
    },
    PublishStatus.PROCESSING: {
        PublishStatus.PUBLISHED,
        PublishStatus.FAILED,
        PublishStatus.UNKNOWN_REMOTE_STATE,
    },
    PublishStatus.UNKNOWN_REMOTE_STATE: {
        PublishStatus.PUBLISHED,
        PublishStatus.PROCESSING,
        PublishStatus.FAILED,
        PublishStatus.DRAFT,
    },
    PublishStatus.BLOCKED_EXTERNAL: {PublishStatus.DRAFT, PublishStatus.NEEDS_CONSENT, PublishStatus.SCHEDULED},
    PublishStatus.FAILED: {PublishStatus.DRAFT, PublishStatus.SCHEDULED},
    PublishStatus.PUBLISHED: set(),
    PublishStatus.USER_REPORTED_PUBLISHED: set(),
}
