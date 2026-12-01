import { useEffect, useState } from "react";
import {
  Alert,
  Button,
  Input,
  Select,
  Segmented,
  Table,
  App as AntApp,
  Modal,
  TreeSelect,
  Checkbox,
} from "antd";
import {
  api,
  type CaseSearchPage,
  type CaseListRecord,
} from "@kraken/api-client";
import { navigate, usePlatform } from "../state";
import {
  Back,
  CaseBody,
  Icon,
  NoData,
  PageHeading,
  Status,
  shortId,
  time,
} from "../ui";
import { caseStatuses, levels, platformOptions } from "../case-model";
import { ModuleTree, moduleNodes, modulePath } from "../module-tree";
import { VersionComparison } from "../version-diff";

function editCaseHref(id: string, version?: string | null, back?: string) {
  const params = new URLSearchParams();
  if (version) params.set("version", version);
  if (back) params.set("back", back);
  return `#/cases/${id}/edit${params.size ? `?${params}` : ""}`;
}
export function CasesPage() {
  const { data, route, busy, mutate, setTaskCase } = usePlatform();
  const { message } = AntApp.useApp();
  const [filters, setFilters] = useState<Record<string, string>>(() =>
    Object.fromEntries(route.query),
  );
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<CaseSearchPage>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState<CaseListRecord[]>([]);
  const [moving, setMoving] = useState(false);
  const [moveApp, setMoveApp] = useState<string>();
  const [moveModule, setMoveModule] = useState<string>();
  const catalogs = data?.catalogs ?? [];
  const params = new URLSearchParams({
    ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v)),
    page: String(page),
    page_size: "10",
  });
  const query = params.toString(),
    back = `/cases?${query}`;
  const dataRevision = JSON.stringify([
    data?.cases,
    data?.versions.length,
    catalogs,
  ]);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    const timer = setTimeout(() => {
      api
        .searchCases(query, controller.signal)
        .then((r) => {
          setResult(r);
          setError("");
        })
        .catch((e) => {
          if (!controller.signal.aborted) setError(e.message);
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }, 180);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query, dataRevision, revision]);
  const update = (key: string, value?: string) => {
    setFilters((old) => ({ ...old, [key]: value ?? "" }));
    setPage(1);
    setSelected([]);
  };
  const options = (kind: string) =>
    catalogs
      .filter(
        (c) =>
          c.kind === kind &&
          (kind !== "app_version" ||
            !filters.app_id ||
            c.parent_id === filters.app_id),
      )
      .map((c) => ({ value: c.id, label: c.name }));
  const move = async () => {
    if (!moveApp) return;
    const value = await mutate(() =>
      api.moveCases({
        case_ids: selected.map((c) => c.id),
        app_id: moveApp,
        module_id: moveModule ?? null,
        expected_revisions: Object.fromEntries(
          selected.map((c) => [c.id, c.organization_revision]),
        ),
      }),
    );
    if (value) {
      setMoving(false);
      setSelected([]);
      setRevision((v) => v + 1);
      void message.success("用例已移动，内容版本与 Stable 保持不变");
    }
  };
  if (!data) return null;
  return (
    <>
      <PageHeading
        eyebrow="TEST LIBRARY"
        title="用例管理"
        description="按应用和模块组织用例，内容版本与执行平台独立管理。"
        actions={
          <>
            <Button href="#/imports">Excel 导入</Button>
            <Button href="#/catalogs">管理应用与模块</Button>
            <Button
              type="primary"
              disabled={busy}
              href={`#/cases/new?${new URLSearchParams({ app_id: filters.app_id ?? "", module_id: filters.module_id ?? "", device_platform: filters.device_platform || "android", back })}`}
            >
              新建用例
            </Button>
          </>
        }
      />
      <div className="case-library-layout">
        <ModuleTree
          catalogs={catalogs}
          appId={filters.app_id || undefined}
          moduleId={filters.module_id || undefined}
          unclassified={filters.unclassified === "true"}
          onChange={(app, module, unclassified) => {
            setFilters((old) => ({
              ...old,
              app_id: app ?? "",
              module_id: module ?? "",
              unclassified: unclassified ? "true" : "",
              app_version_id: "",
            }));
            setPage(1);
            setSelected([]);
          }}
        />
        <section className="panel list-panel case-library-content">
          <div className="list-tabs">
            <Segmented
              aria-label="执行平台筛选"
              value={filters.device_platform || "all"}
              options={[
                { value: "all", label: "全部平台" },
                ...platformOptions,
              ]}
              onChange={(v) => {
                setFilters((old) => ({
                  ...old,
                  device_platform: v === "all" ? "" : v,
                  android_version_id: "",
                }));
                setPage(1);
                setSelected([]);
              }}
            />
            <Checkbox
              checked={filters.include_descendants !== "false"}
              onChange={(e) =>
                update("include_descendants", String(e.target.checked))
              }
            >
              包含子模块
            </Checkbox>
          </div>
          <div className="case-search-grid">
            {[
              ["code", "编号"],
              ["q", "名称或关键词"],
              ["purpose", "测试目的"],
            ].map(([key, label]) => (
              <div className="search-field" key={key}>
                <span>{label}</span>
                <Input
                  aria-label={`检索${label}`}
                  value={filters[key]}
                  allowClear
                  placeholder={label}
                  onChange={(e) => update(key, e.target.value)}
                />
              </div>
            ))}
            <div className="search-field">
              <span>级别</span>
              <Select
                aria-label="检索级别"
                value={filters.level || undefined}
                allowClear
                placeholder="全部级别"
                options={levels.map((value) => ({ value, label: value }))}
                onChange={(v) => update("level", v)}
              />
            </div>
            <div className="search-field">
              <span>状态</span>
              <Select
                aria-label="检索状态"
                value={filters.status || undefined}
                allowClear
                placeholder="全部状态"
                options={Object.entries(caseStatuses).map(([value, label]) => ({
                  value,
                  label,
                }))}
                onChange={(v) => update("status", v)}
              />
            </div>
            <div className="search-field">
              <span>应用版本</span>
              <Select
                value={filters.app_version_id || undefined}
                allowClear
                placeholder="不限应用版本"
                options={options("app_version")}
                onChange={(v) => update("app_version_id", v)}
              />
            </div>
            {(!filters.device_platform ||
              filters.device_platform === "android") && (
              <div className="search-field">
                <span>Android 版本</span>
                <Select
                  aria-label="检索 Android 版本"
                  value={filters.android_version_id || undefined}
                  allowClear
                  placeholder="不限 Android 版本"
                  options={options("android_version")}
                  onChange={(v) => update("android_version_id", v)}
                />
              </div>
            )}
            <Button
              onClick={() => {
                setFilters({});
                setPage(1);
                setSelected([]);
              }}
            >
              重置筛选
            </Button>
          </div>
          <div className="filter-bar">
            <span>共 {result?.total ?? 0} 个用例</span>
            <Button
              disabled={!selected.length || busy}
              onClick={() => {
                setMoveApp(filters.app_id || selected[0]?.app_id);
                setMoveModule(undefined);
                setMoving(true);
              }}
            >
              移动所选 {selected.length || ""} 个用例
            </Button>
          </div>
          {error && (
            <Alert
              type="error"
              showIcon
              message={error}
              action={
                <Button onClick={() => setRevision((v) => v + 1)}>重试</Button>
              }
            />
          )}
          <Table<CaseListRecord>
            rowKey="id"
            className="platform-table"
            loading={loading}
            dataSource={result?.items ?? []}
            scroll={{ x: 1000 }}
            rowSelection={{
              selectedRowKeys: selected.map((c) => c.id),
              onChange: (_, items) => setSelected(items),
            }}
            pagination={{
              current: page,
              pageSize: 10,
              total: result?.total ?? 0,
              showSizeChanger: false,
              onChange: (p) => {
                setPage(p);
                setSelected([]);
              },
            }}
            columns={[
              {
                title: "编号 / 用例",
                width: 240,
                render: (_, c) => (
                  <a className="entity-link" href={`#/cases/${c.id}`}>
                    <span className="entity-title">{c.name}</span>
                    <span className="entity-sub mono">{c.code}</span>
                  </a>
                ),
              },
              {
                title: "应用 / 模块",
                width: 200,
                render: (_, c) => (
                  <>
                    <span>
                      {catalogs.find((e) => e.id === c.app_id)?.name ??
                        "待整理应用"}
                    </span>
                    <span className="cell-caption">
                      {modulePath(catalogs, c.module_id)}
                    </span>
                  </>
                ),
              },
              {
                title: "平台",
                width: 90,
                render: (_, c) =>
                  platformOptions.find(
                    (p) =>
                      p.value ===
                      (c.latest_content?.device_platform ?? "android"),
                  )?.label,
              },
              {
                title: "测试目的",
                width: 220,
                render: (_, c) => (
                  <span className="case-purpose-cell">
                    {c.latest_content?.purpose ||
                      c.latest_content?.title ||
                      "未填写"}
                  </span>
                ),
              },
              {
                title: "级别",
                width: 70,
                render: (_, c) => c.latest_content?.level ?? "P2",
              },
              {
                title: "状态",
                width: 80,
                render: (_, c) =>
                  caseStatuses[c.latest_content?.status ?? "active"],
              },
              {
                title: "Stable",
                width: 90,
                render: (_, c) => (c.stable_version_id ? "已设置" : "未设置"),
              },
              {
                title: "操作",
                width: 170,
                fixed: "right",
                render: (_, c) => (
                  <div className="table-actions">
                    <a href={`#/cases/${c.id}`}>详情</a>
                    <a href={editCaseHref(c.id, c.latest_version_id, back)}>
                      编辑
                    </a>
                    <Button
                      type="link"
                      size="small"
                      disabled={busy || c.latest_content?.status !== "active"}
                      onClick={() => setTaskCase(c.id)}
                    >
                      建任务
                    </Button>
                  </div>
                ),
              },
            ]}
          />
          <div className="panel-footnote">
            归属调整不改变版本。执行开始时读取
            Stable，并保存当时的应用和模块路径。
          </div>
        </section>
      </div>
      <Modal
        centered
        open={moving}
        title="移动用例"
        onCancel={() => !busy && setMoving(false)}
        onOk={() => void move()}
        confirmLoading={busy}
        okButtonProps={{ disabled: !moveApp }}
        okText="移动"
        cancelText="取消"
      >
        <p>移动 {selected.length} 个用例，保留版本历史和 Stable。</p>
        <div className="module-move-fields">
          <Select
            aria-label="移动到应用"
            value={moveApp}
            options={options("application")}
            onChange={(id) => {
              setMoveApp(id);
              setMoveModule(undefined);
            }}
          />
          <TreeSelect
            aria-label="移动到模块"
            value={moveModule}
            onChange={setMoveModule}
            treeData={moduleNodes(catalogs, moveApp)}
            treeDefaultExpandAll
            allowClear
            showSearch
            treeNodeFilterProp="title"
            placeholder="未分类"
          />
        </div>
      </Modal>
    </>
  );
}

export function CaseDetailPage({ id }: { id: string }) {
  const { data, route, busy, mutate, setTaskCase } = usePlatform();
  const { message } = AntApp.useApp();
  if (!data) return null;
  const item = data.cases.find((c) => c.id === id);
  if (!item)
    return (
      <>
        <Back href="#/cases" label="返回用例库" />
        <NoData text="未找到该用例" />
      </>
    );
  const versions = data.versions
    .filter((v) => v.case_id === id)
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  const version =
    versions.find((v) => v.id === route.version) ??
    versions.find((v) => v.id === item.stable_version_id) ??
    versions[0];
  const promote = async () => {
    if (!version) return;
    const ok = await mutate(async () => {
      await api.setStable(id, version.id, item.stable_version_id ?? null);
      return true;
    });
    if (ok) void message.success("Stable 已切换，后续开始的任务将读取此版本");
  };
  return (
    <>
      <Back href="#/cases" label="返回用例库" />
      <PageHeading
        title={item.name}
        description={`${item.code} · ${versions.length} 个不可变版本`}
        actions={
          <>
            <Button
              aria-label="编辑用例"
              disabled={busy}
              href={editCaseHref(id, version?.id)}
            >
              编辑用例
            </Button>
            <Button
              type="primary"
              icon={<Icon name="play" />}
              disabled={
                busy || !versions[0] || versions[0].content.status !== "active"
              }
              onClick={() => setTaskCase(id)}
            >
              创建测试任务
            </Button>
          </>
        }
      />
      <div className="detail-layout">
        <section className="panel version-navigation">
          <div className="panel-heading">
            <h2>版本记录</h2>
            <span className="count-badge">{versions.length}</span>
          </div>
          <div className="version-list">
            {versions.map((v, i) => (
              <button
                key={v.id}
                className={v.id === version?.id ? "selected" : ""}
                onClick={() => navigate(`/cases/${id}?version=${v.id}`)}
              >
                <span className="version-row">
                  <strong>版本 {versions.length - i}</strong>
                  {v.id === item.stable_version_id && (
                    <span className="stable-badge">Stable</span>
                  )}
                </span>
                <span className="version-title">{v.content.title}</span>
                <small>
                  {time(v.created_at)}
                  <span className="mono">{shortId(v.id)}</span>
                </small>
              </button>
            ))}
            {!versions.length && <NoData text="尚无版本" />}
          </div>
          <p className="side-explainer">修改会创建新版本，历史内容始终保留。</p>
        </section>
        <section className="panel version-content">
          {version ? (
            <>
              <div className="panel-heading">
                <div>
                  <h2>版本内容</h2>
                  <p>
                    创建于 {time(version.created_at)} ·{" "}
                    <span className="mono">{shortId(version.id)}</span>
                  </p>
                </div>
                {version.id === item.stable_version_id ? (
                  <Status state="available" label="当前 Stable" />
                ) : (
                  <Button
                    onClick={() => void promote()}
                    disabled={busy}
                    icon={<Icon name="check" size={16} />}
                  >
                    设为 Stable
                  </Button>
                )}
              </div>
              <p className="form-intro">
                当前归属：
                {data.catalogs.find((c) => c.id === item.app_id)?.name} /{" "}
                {modulePath(data.catalogs, item.module_id)}
              </p>
              <CaseBody content={version.content} code={item.code} />
              <VersionComparison
                key={version.id}
                current={version}
                versions={versions}
                stableId={item.stable_version_id}
              />
              <div className="panel-footnote">
                <Icon name="help" size={15} />
                本页展示所选版本。已开始的尝试始终保留自己的执行快照。
              </div>
            </>
          ) : (
            <NoData
              text="创建首个版本，定义操作步骤和断言"
              action={
                <Button type="primary" href={editCaseHref(id)}>
                  编辑用例
                </Button>
              }
            />
          )}
        </section>
      </div>
    </>
  );
}
