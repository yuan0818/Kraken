from datetime import datetime
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator

from platform_contracts.models import (
    BrowserExecution,
    CaseContent,
    DeviceDiagnostics,
    Verdict,
    WireModel,
)


class TaskSchedule(WireModel):
    enabled: bool = False
    frequency: Literal["daily", "weekly"] = "daily"
    time: str = Field(default="02:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    timezone: str = "Asia/Taipei"
    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4], max_length=7)

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("请填写有效的 IANA 时区，例如 Asia/Taipei") from None
        return value

    @model_validator(mode="after")
    def valid_days(self):
        if any(day < 0 or day > 6 for day in self.weekdays) or len(set(self.weekdays)) != len(
            self.weekdays
        ):
            raise ValueError("星期必须唯一且在 0（周一）至 6（周日）之间")
        if self.frequency == "weekly" and not self.weekdays:
            raise ValueError("每周执行需至少选择一天")
        return self


class TaskConfiguration(WireModel):
    auto_assign: bool = False
    browser: BrowserExecution | None = None

    @model_validator(mode="after")
    def valid_browser(self):
        if self.auto_assign and (self.target_device_id or self.browser):
            raise ValueError("自动分配移动设备不能同时指定设备或浏览器配置")
        if self.browser and (self.target_device_id or self.quality_tools):
            raise ValueError("浏览器执行不能同时选择手机或移动设备效果采集工具")
        return self

    quality_tools: list[Literal["visual", "audio"]] = Field(default_factory=list, max_length=2)
    target_device_id: UUID | None = None
    model_config_id: UUID | None = None
    schedule: TaskSchedule = Field(default_factory=TaskSchedule)
    execution_order: Literal["parallel", "serial"] = "parallel"
    max_parallel: int = Field(default=4, ge=1, le=60)
    max_retries: int = Field(default=0, ge=0, le=10)
    retry_interval_seconds: int = Field(default=30, ge=0, le=86400)


class CreateTask(WireModel):
    request_id: UUID
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value):
        if not value.strip():
            raise ValueError("任务名称不能为空")
        return value.strip()


class SaveTask(WireModel):
    expected_revision: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    case_ids: list[UUID] = Field(default_factory=list, max_length=2000)
    configuration: TaskConfiguration

    @model_validator(mode="after")
    def valid_definition(self):
        self.name = self.name.strip()
        if not self.name or len(set(self.case_ids)) != len(self.case_ids):
            raise ValueError("任务名称不能为空，用例不能重复")
        if self.configuration.schedule.enabled and not self.case_ids:
            raise ValueError("请先添加用例，再启用定时执行")
        return self


class TriggerTask(WireModel):
    request_id: UUID
    expected_revision: int = Field(ge=1)


class TaskRecord(WireModel):
    id: UUID
    name: str
    description: str
    revision: int
    configuration: TaskConfiguration
    next_trigger_at: datetime | None
    created_at: datetime
    updated_at: datetime
    case_count: int


class TaskPage(WireModel):
    items: list[TaskRecord]
    total: int


class TaskCase(WireModel):
    stable_browser_engines: list[str] = Field(default_factory=list)
    app_id: UUID | None = None
    module_id: UUID | None = None
    stable_platform: str | None = None
    id: UUID
    code: str
    name: str
    position: int
    latest_content: CaseContent | None
    stable_version_id: UUID | None
    stable_ready: bool


class TaskDetail(TaskRecord):
    cases: list[TaskCase]


class TaskAttempt(WireModel):
    id: UUID
    case_run_id: UUID
    number: int
    state: str
    version_id: UUID | None
    snapshot: CaseContent | None
    verdict: str
    cleanup: str
    evidence: str
    reason: str
    simulation: bool
    created_at: datetime
    eligible_at: datetime
    finished_at: datetime | None
    diagnostics: DeviceDiagnostics | None = None


class BatchCase(WireModel):
    case_id: UUID
    case_name: str
    code: str
    position: int
    attempts: list[TaskAttempt]


class ExecutionBatch(WireModel):
    id: UUID
    task_id: UUID | None
    task_revision: int | None
    task_snapshot: dict | None
    trigger: str
    trigger_at: datetime | None
    created_at: datetime
    state: str
    reason: str
    total: int
    finished: int
    cancel_requested: bool


class BatchDetail(ExecutionBatch):
    cases: list[BatchCase]


class ReportPage(WireModel):
    items: list[ExecutionBatch]
    total: int


class ReportCase(WireModel):
    case_id: UUID
    code: str
    case_name: str
    state: str
    first_verdict: Verdict
    verdict: Verdict
    attempts: int
    attempt_id: UUID | None
    version_id: UUID | None
    reason: str


class ReportSummary(WireModel):
    verdicts: dict[Verdict, int]
    states: dict[str, int]
    first_pass: int
    retried: int
    passed_after_retry: int
    attempts: int


class BatchReport(ExecutionBatch):
    summary: ReportSummary
    cases: list[ReportCase]
