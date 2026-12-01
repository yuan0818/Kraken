"""Dashboard read models. Rates use latest verdict per case in a batch."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel


class DashboardDay(BaseModel):
    date: date
    total: int = 0
    passed: int = 0
    evaluated: int = 0


class DashboardIssue(BaseModel):
    run_id: UUID
    case_id: UUID | None = None
    attempt_id: UUID | None = None
    name: str
    state: str
    verdict: str
    reason: str


class DashboardBatch(BaseModel):
    id: UUID
    name: str
    created_at: datetime
    state: str
    total: int
    passed: int


class DashboardScopeRow(BaseModel):
    total: int
    verified: int
    passed: int
    failed: int
    blocked: int
    inconclusive: int
    unevaluated: int
    untested: int


class DashboardLevel(DashboardScopeRow):
    level: str


class DashboardModule(DashboardScopeRow):
    app_id: UUID | None
    module_id: UUID | None
    app_name: str
    module_name: str


class DashboardRisk(BaseModel):
    case_id: UUID
    name: str
    level: str
    verdict: str
    run_id: UUID | None
    attempt_id: UUID | None


class DashboardChange(BaseModel):
    run_id: UUID
    case_id: UUID
    attempt_id: UUID
    name: str
    kind: str
    verdict: str
    previous_verdict: str | None
    previous_run_id: UUID | None
    previous_attempt_id: UUID | None
    environment_verified: bool


class DashboardTrendRate(BaseModel):
    date: date
    settled: int
    first_pass_rate: float | None
    final_pass_rate: float | None


class Dashboard(BaseModel):
    generated_at: datetime
    start_date: date
    timezone: str
    batches: int
    batch_states: dict[str, int]
    cases: int
    verdicts: dict[str, int]
    evaluated: int
    pass_rate: float | None
    first_pass: int
    retried: int
    attempts: int
    anr: int
    crash: int
    diagnostics_complete: int
    diagnostics_total: int
    diagnostics_truncated: int
    trend: list[DashboardDay]
    issues: list[DashboardIssue]
    recent: list[DashboardBatch]

    settled_cases: int
    excluded_cases: int
    first_pass_rate: float | None
    final_pass_rate: float | None
    effective_conclusion_rate: float | None
    coverage_total: int
    coverage_verified: int
    coverage_rate: float | None
    critical_risk_count: int | None
    critical_risks: list[DashboardRisk]
    levels: list[DashboardLevel]
    modules: list[DashboardModule]
    causes: dict[str, int]
    failure_evidence: dict[str, int]
    failure_evidence_rate: float | None
    change_counts: dict[str, int]
    changes: list[DashboardChange]
    trend_rates: list[DashboardTrendRate]
