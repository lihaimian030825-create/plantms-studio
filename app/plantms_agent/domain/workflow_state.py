from __future__ import annotations

RUN_STATES = {
    "created",
    "running",
    "paused_review",
    "needs_user",
    "blocked",
    "complete",
    "failed",
    "invalid",
    "cancelled",
}

REVIEW_CHECKPOINTS = {
    "feature_detection",
    "feature_ms2_linkage",
    "identity_evidence",
}

