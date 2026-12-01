from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

from app.views.task_view import LinkedTaskSummary
from app.views.business_component_view import BusinessComponentReferenceRead
from app.views.work_item_view import ProposerText


class BugBase(BaseModel):
    project_id: int
    iteration_id: int | None = None
    requirement_id: int | None = None
    task_id: int | None = None
    test_case_id: int | None = None
    test_run_id: int | None = None
    title: str
    bug_type: str | None = None
    severity: str = "3"
    priority: str = "3"
    owner_id: int | None = None
    proposer: ProposerText = None
    reproduce_steps: str | None = None
    expected_result: str | None = None
    actual_result: str | None = None
    lifecycle_phase: str | None = None
    resolution: str | None = None
    resolve_time: datetime | None = None
    resolved_by: int | None = None
    verify_result: str | None = None
    verify_time: datetime | None = None
    verified_by: int | None = None
    reopen_count: int = 0
    close_reason: str | None = None


class BugCreate(BugBase):
    model_config = ConfigDict(extra="forbid")

    primary_component_id: int | None = None
    related_component_ids: list[int] = Field(default_factory=list)


class BugUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: int | None = None
    iteration_id: int | None = None
    requirement_id: int | None = None
    task_id: int | None = None
    test_case_id: int | None = None
    test_run_id: int | None = None
    title: str | None = None
    bug_type: str | None = None
    severity: str | None = None
    priority: str | None = None
    owner_id: int | None = None
    proposer: ProposerText = None
    reproduce_steps: str | None = None
    expected_result: str | None = None
    actual_result: str | None = None
    lifecycle_phase: str | None = None
    resolution: str | None = None
    verify_result: str | None = None
    close_reason: str | None = None
    updater_id: int | None = None


class BugFromTestRunCaseRequest(BaseModel):
    execution_id: int | None = Field(default=None, gt=0)
    title: str
    bug_type: str | None = None
    severity: str = "3"
    priority: str = "3"
    proposer: ProposerText = None
    reproduce_steps: str | None = None
    expected_result: str | None = None
    actual_result: str | None = None


class BugRead(BugBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workflow_definition_id: int
    current_state_id: int
    status_name: str
    state_category: str
    creator_id: int | None = None
    updater_id: int | None = None
    create_time: datetime | None = None
    update_time: datetime | None = None
    delete_time: datetime | None = None
    linked_tasks: list[LinkedTaskSummary] = Field(default_factory=list)
    iteration_history: list[dict] = Field(default_factory=list)
    primary_component: BusinessComponentReferenceRead | None = None
    related_components: list[BusinessComponentReferenceRead] = Field(default_factory=list)
