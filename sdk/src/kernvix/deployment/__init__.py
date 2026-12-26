"""Deployment to a free cloud service. Importing ``kernvix`` does not load this."""

from __future__ import annotations

from kernvix.deployment.render import (
    DeploymentRecord,
    LocalRevision,
    deploy,
    local_revision,
    plan,
)

__all__ = ["DeploymentRecord", "LocalRevision", "deploy", "local_revision", "plan"]
