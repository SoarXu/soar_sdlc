from typing import Literal

from pydantic import Field

from app.views.repository_view import Input


class EnvironmentCreate(Input):
    project_id: int = Field(gt=0)
    job_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=100, pattern=r"^[\p{L}0-9_.-]+$")
    kind: Literal["development", "test", "staging", "production"]


class EnvironmentToggle(Input):
    enabled: bool


class ReleaseCreate(Input):
    project_id: int = Field(gt=0)
    build_id: int = Field(gt=0)
    artifact: str = Field(min_length=1, max_length=1000)
    version: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.+-]*$")
    iteration_id: int | None = Field(default=None, gt=0)
    component_id: int | None = Field(default=None, gt=0)
    notes: str = Field(default="", max_length=5000)


class TestEvidence(Input):
    test_run_id: int = Field(gt=0)


class ReleaseDecision(Input):
    decision: Literal["approve", "reject"]
    remark: str = Field(default="", max_length=1000)


class DeployRequest(Input):
    environment_id: int = Field(gt=0)


class RollbackRequest(Input):
    reason: str = Field(min_length=1, max_length=1000)


class ReconcileRequest(Input):
    reason: str = Field(min_length=1, max_length=1000)
    build_number: int | None = Field(default=None, gt=0)
    confirmed_not_started: bool = False
