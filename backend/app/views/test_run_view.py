from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.views.task_view import LinkedTaskSummary


class TestRunBase(BaseModel):
    project_id: int
    iteration_id: int | None = None
    name: str
    test_owner_id: int | None = None
    start_date: date | None = None
    end_date: date | None = None
    status: str = "planning"
    lifecycle_phase: str | None = None
    remark: str | None = None


class _TestRunWriteRequest(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def reject_actual_times(cls, value):
        if isinstance(value, dict) and {"actual_started_at", "actual_completed_at"}.intersection(value):
            raise ValueError("实际开始和完成时间由系统自动记录")
        return value


class TestRunCreate(TestRunBase, _TestRunWriteRequest):
    status: Literal["planning"] = "planning"


class TestRunUpdate(_TestRunWriteRequest):
    project_id: int | None = None
    iteration_id: int | None = None
    name: str | None = None
    test_owner_id: int | None = None
    start_date: date | None = None
    end_date: date | None = None
    status: str | None = None
    lifecycle_phase: str | None = None
    remark: str | None = None
    updater_id: int | None = None

    @field_validator("status", mode="before")
    @classmethod
    def reject_manual_status(cls, value):
        raise ValueError("测试单状态由执行、完成测试单或重新执行操作控制")


class TestRunCompleteRequest(BaseModel):
    confirm_incomplete: bool = False
    reason: str | None = Field(default=None, max_length=2000)


class TestRunLifecycleEventRead(BaseModel):
    id: int
    action: str
    actor_name: str | None = None
    create_time: datetime | None = None
    reason: str | None = None
    result_summary: dict[str, int] | None = None


class TestRunExecutionSessionRead(BaseModel):
    id: int
    test_run_id: int
    case_ids: list[int]
    result_summary: dict[str, int]
    ended: bool


class TestRunRead(TestRunBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actual_started_at: datetime | None = None
    actual_completed_at: datetime | None = None
    creator_id: int | None = None
    updater_id: int | None = None
    create_time: datetime | None = None
    update_time: datetime | None = None
    delete_time: datetime | None = None
    linked_tasks: list[LinkedTaskSummary] = Field(default_factory=list)


class SelectTestCasesRequest(BaseModel):
    test_case_ids: list[int]
    tester_id: int | None = None


class TestRunCaseUpdate(BaseModel):
    execution_session_id: int | None = Field(default=None, gt=0)
    tester_id: int | None = None
    result: Literal["not_run", "passed", "failed", "blocked", "ignored"] | None = None
    execute_time: datetime | None = None
    remark: str | None = None
    steps_result_json: list[dict] | None = Field(default=None, min_length=1)

    @field_validator("steps_result_json")
    @classmethod
    def validate_step_results(cls, rows):
        if rows is not None and any(
            not isinstance(row.get("result"), str) or row["result"] not in {"passed", "failed", "blocked", "ignored"}
            for row in rows
        ):
            raise ValueError("每个步骤必须选择有效的测试结果")
        return rows


class TestRunCaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    test_run_id: int
    test_case_id: int
    tester_id: int | None = None
    result: str
    execute_time: datetime | None = None
    remark: str | None = None
    create_time: datetime | None = None
    update_time: datetime | None = None


class TestRunSelectedCaseRead(TestRunCaseRead):
    title: str | None = None
    case_type: str | None = None
    tester_name: str | None = None
    test_case_available: bool = False


class TestRunDetailRead(TestRunRead):
    can_manage: bool = False
    project_name: str | None = None
    iteration_name: str | None = None
    test_owner_name: str | None = None
    cases: list[TestRunSelectedCaseRead] = Field(default_factory=list)
    result_summary: dict[str, int] = Field(default_factory=dict)
    lifecycle_history: list[TestRunLifecycleEventRead] = Field(default_factory=list)
