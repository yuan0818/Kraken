import type { Dashboard } from "@kraken/api-client";
import { Empty, Table, Tag } from "antd";
import { Metric, Panel, engineText, verdicts } from "../ui";

export const percent = (value: number | null) =>
  value === null ? "—" : `${value}%`;
const changeLabels: Record<string, string> = {
  new_failure: "新增失败候选",
  persistent_failure: "持续失败",
  recovered: "恢复通过",
  first_execution: "首次有结果",
  version_changed: "用例版本变化",
  inconclusive_baseline: "基线结论不足",
  stable_pass: "持续通过",
};
const causeLabels: Record<string, string> = {
  assertion: "断言失败",
  device: "设备不可用",
  resource: "资源不足",
  model: "模型请求异常",
  timeout: "超时",
  cleanup: "清理失败",
  evidence: "证据不足",
  unknown: "原因待确认",
};
const detail = (r: { run_id: string; case_id: string; attempt_id: string }) =>
  `#/executions/${r.run_id}?case=${r.case_id}&attempt=${r.attempt_id}`;

export function QualityMetrics({ summary: s }: { summary: Dashboard }) {
  return (
    <div className="metrics-grid dashboard-quality-metrics">
      <Metric
        title="有效验证覆盖率"
        value={percent(s.coverage_rate)}
        icon="cases"
        accent
        meta={`${s.coverage_verified} / ${s.coverage_total} 条当前启用 Stable · 真实执行`}
      />
      <Metric
        title="首次通过率"
        value={percent(s.first_pass_rate)}
        icon="reports"
        meta={`${s.first_pass} / ${s.settled_cases} 条已结束真实执行`}
      />
      <Metric
        title="最终通过率"
        value={percent(s.final_pass_rate)}
        icon="reports"
        meta="与首次通过率使用同一分母，包含阻塞与结论不充分"
      />
      <Metric
        title="有效结论率"
        value={percent(s.effective_conclusion_rate)}
        icon="layers"
        meta={`${s.evaluated} / ${s.settled_cases} 条已明确通过或失败`}
      />
      <Metric
        title="关键用例未通过"
        value={s.critical_risk_count ?? "—"}
        icon="cases"
        meta="P0 / P1 当前 Stable · 含未验证、阻塞及结论不充分"
      />
      <Metric
        title="新增失败候选"
        value={s.change_counts.new_failure || 0}
        icon="runs"
        meta="同一用例版本：上次通过 → 本次失败，环境仍需确认"
      />
    </div>
  );
}

function RateTrend({ summary: s }: { summary: Dashboard }) {
  const points = s.trend_rates;
  if (!points.length)
    return (
      <Empty
        image={Empty.PRESENTED_IMAGE_SIMPLE}
        description="暂无已结束的真实执行"
      />
    );
  const start = Date.parse(s.start_date),
    end = start + (s.trend.length - 1) * 86400000;
  const x = (date: string) =>
    42 + ((Date.parse(date) - start) / Math.max(86400000, end - start)) * 650;
  const y = (value: number) => 170 - value * 1.4;
  return (
    <>
      <div className="dashboard-rate-legend">
        <span style={{ color: "#526be8" }}>● 首次通过率</span>
        <span style={{ color: "#28a58e" }}>● 最终通过率</span>
      </div>
      <svg
        viewBox="0 0 730 205"
        role="img"
        aria-label="首次与最终通过率每日趋势"
        className="dashboard-rate-chart"
      >
        {[0, 50, 100].map((v) => (
          <g key={v}>
            <line x1="42" x2="692" y1={y(v)} y2={y(v)} stroke="#e7ecf4" />
            <text x="4" y={y(v) + 4}>
              {v}%
            </text>
          </g>
        ))}
        {(
          [
            ["first_pass_rate", "#526be8"],
            ["final_pass_rate", "#28a58e"],
          ] as const
        ).map(([field, color]) => (
          <g key={field}>
            <polyline
              fill="none"
              stroke={color}
              strokeWidth="2"
              points={points
                .map((p) => `${x(p.date)},${y(p[field] ?? 0)}`)
                .join(" ")}
            />
            {points.map((p) => (
              <circle
                key={p.date}
                cx={x(p.date)}
                cy={y(p[field] ?? 0)}
                r="4"
                fill={color}
              >
                <title>
                  {p.date}：首次 {percent(p.first_pass_rate)}，最终{" "}
                  {percent(p.final_pass_rate)}，已结束 {p.settled} 条
                </title>
              </circle>
            ))}
          </g>
        ))}
        <text x="42" y="198">
          {s.start_date}
        </text>
        <text x="692" y="198" textAnchor="end">
          {s.trend.at(-1)?.date}
        </text>
      </svg>
      <div className="dashboard-caption">
        按批次创建日期归组；无已结束样本的日期不记为
        0%。曲线呈现当前结果，尚在重试或恢复的用例不计入。
      </div>
    </>
  );
}

const scopeColumns = [
  { title: "启用 Stable", dataIndex: "total" },
  { title: "有效验证", dataIndex: "verified" },
  { title: "通过", dataIndex: "passed" },
  { title: "失败", dataIndex: "failed" },
  { title: "阻塞", dataIndex: "blocked" },
  { title: "结论不充分", dataIndex: "inconclusive" },
  { title: "结束未评估", dataIndex: "unevaluated" },
  { title: "无结束结果", dataIndex: "untested" },
];

export function QualityPanels({
  summary: s,
  simulation,
}: {
  summary: Dashboard;
  simulation: boolean;
}) {
  return (
    <div className="dashboard-quality-panels">
      <div className="dashboard-grid">
        <Panel
          title="首次与最终通过率趋势"
          description="同一批次的同一用例计一次，重试通过会体现在两条曲线的差异中。"
        >
          <RateTrend summary={s} />
        </Panel>
        <Panel
          title="结论与证据可信度"
          description="只统计已结束的真实执行；不含取消、待恢复、待重试及模拟执行。"
        >
          <div className="dashboard-quality-stat">
            <span>功能通过率</span>
            <strong>{percent(s.pass_rate)}</strong>
          </div>
          <div className="dashboard-caption">
            通过 ÷（通过 + 失败），需结合有效结论率{" "}
            {percent(s.effective_conclusion_rate)} 阅读。
          </div>
          <div className="dashboard-quality-stat">
            <span>失败证据完整率</span>
            <strong>{percent(s.failure_evidence_rate)}</strong>
          </div>
          <div className="dashboard-caption">
            失败 / 阻塞 / 结论不充分的最终尝试：完整{" "}
            {s.failure_evidence.complete || 0} · 部分{" "}
            {s.failure_evidence.partial || 0} · 缺失{" "}
            {s.failure_evidence.missing || 0}。
          </div>
          <div className="dashboard-caption">
            {s.excluded_cases}{" "}
            条执行未进入质量指标分母（包括进行中、待恢复、待重试、取消或模拟）。启动前阻塞的批次见下方异常列表。
          </div>
        </Panel>
      </div>
      {!simulation && (
        <>
          <Panel
            title="应用与模块验证情况"
            description="按用例当前归属、当前启用 Stable 版本统计。有效验证须在所选范围有真实通过 / 失败结论；状态列取该版本最近已结束结果。覆盖率不代表需求或代码覆盖率。"
          >
            <Table
              dataSource={s.modules}
              rowKey={(r) => `${r.app_id}-${r.module_id}`}
              pagination={{ pageSize: 10 }}
              scroll={{ x: 1000 }}
              columns={[
                {
                  title: "应用 / 模块",
                  key: "module",
                  render: (_, r) => (
                    <>
                      <strong>{engineText(r.app_name)}</strong>
                      <div className="muted">{engineText(r.module_name)}</div>
                    </>
                  ),
                },
                ...scopeColumns,
              ]}
            />
          </Panel>
          <div className="dashboard-grid">
            <Panel
              title="按级别查看风险"
              description="状态列互斥；有效验证是独立计数。当前任务筛选使用任务现有用例集作为覆盖范围。"
            >
              <Table
                dataSource={s.levels}
                rowKey="level"
                pagination={false}
                scroll={{ x: 700 }}
                columns={[
                  { title: "级别", dataIndex: "level" },
                  ...scopeColumns,
                ]}
              />
            </Panel>
            <Panel
              title="关键用例未通过清单"
              description={`共 ${s.critical_risk_count ?? 0} 条 P0 / P1，展示前 50 条；可打开执行报告或未验证用例。`}
            >
              {s.critical_risks.length ? (
                <div className="dashboard-issues">
                  {s.critical_risks.map((r) => (
                    <a
                      key={r.case_id}
                      className="dashboard-issue"
                      href={
                        r.run_id && r.attempt_id
                          ? detail({
                              ...r,
                              run_id: r.run_id,
                              attempt_id: r.attempt_id,
                            })
                          : `#/cases/${r.case_id}`
                      }
                    >
                      <strong>{engineText(r.name)}</strong>
                      <span>
                        {r.level} ·{" "}
                        {r.verdict === "untested"
                          ? "当前版本无已结束结果"
                          : verdicts[r.verdict]}
                      </span>
                    </a>
                  ))}
                </div>
              ) : (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description="当前范围无关键用例未通过项"
                />
              )}
            </Panel>
          </div>
          <Panel
            title="结果变化 · 待确认"
            description="比较每条用例在所选范围最近的已结束真实结果，与同一任务下的上一批已结束结果（基线可在时间范围外）。版本变化单列；实际被测版本与环境尚未核对，不直接认定为产品回归。"
          >
            <div className="dashboard-change-counts">
              {Object.entries(changeLabels).map(([key, label]) => (
                <Tag key={key}>
                  {label} {s.change_counts[key] || 0}
                </Tag>
              ))}
            </div>
            <Table
              dataSource={s.changes}
              rowKey="attempt_id"
              pagination={{ pageSize: 8 }}
              scroll={{ x: 700 }}
              locale={{ emptyText: "暂无可展示的结果变化" }}
              columns={[
                {
                  title: "用例",
                  dataIndex: "name",
                  render: (v, r) => <a href={detail(r)}>{engineText(v)}</a>,
                },
                {
                  title: "变化",
                  dataIndex: "kind",
                  render: (v) => changeLabels[v],
                },
                {
                  title: "上次结果",
                  key: "previous",
                  render: (_, r) =>
                    r.previous_run_id && r.previous_attempt_id ? (
                      <a
                        href={detail({
                          run_id: r.previous_run_id,
                          case_id: r.case_id,
                          attempt_id: r.previous_attempt_id,
                        })}
                      >
                        {verdicts[r.previous_verdict || "not_evaluated"]}
                      </a>
                    ) : (
                      "无历史基线"
                    ),
                },
                {
                  title: "本次结果",
                  dataIndex: "verdict",
                  render: (v) => verdicts[v],
                },
              ]}
            />
            <div className="dashboard-caption">
              汇总覆盖全部符合条件的用例；明细展示最多 50
              条变化，持续通过不重复列出。
            </div>
          </Panel>
        </>
      )}
      <Panel
        title="异常类型分布"
        description="按最新尝试的状态及明确错误描述归类，含待重试 / 待恢复；启动前阻塞每批计一项。分类仅供排查，不等同于缺陷根因。"
      >
        <div className="dashboard-cause-grid">
          {Object.entries(causeLabels).map(([key, label]) => (
            <div className="dashboard-quality-stat" key={key}>
              <span>{label}</span>
              <strong>{s.causes[key] || 0}</strong>
            </div>
          ))}
        </div>
        <div className="dashboard-caption">
          完整证据仍需结合报告判断。未能归类的异常保留为“原因待确认”，具体原因及证据见下方执行明细。
        </div>
      </Panel>
    </div>
  );
}
