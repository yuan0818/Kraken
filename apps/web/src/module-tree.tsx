import { useMemo, useState } from "react";
import { Input, Select, Tree } from "antd";
import type { Catalog } from "@kraken/api-client";
import { modulePath, moduleNodes } from "./module-tree-model";
export { modulePath, moduleNodes } from "./module-tree-model";

export function ModuleTree({
  catalogs,
  appId,
  moduleId,
  unclassified,
  onChange,
}: {
  catalogs: Catalog[];
  appId?: string;
  moduleId?: string;
  unclassified?: boolean;
  onChange: (appId?: string, moduleId?: string, unclassified?: boolean) => void;
}) {
  const [search, setSearch] = useState("");
  const nodes = useMemo(
    () =>
      moduleNodes(
        catalogs.map((c) => ({ ...c, enabled: true })),
        appId,
      ),
    [catalogs, appId],
  );
  const matches = catalogs.filter(
    (c) =>
      c.kind === "module" &&
      c.app_id === appId &&
      modulePath(catalogs, c.id).toLowerCase().includes(search.toLowerCase()),
  );
  return (
    <aside className="module-sidebar">
      <strong>应用与模块</strong>
      <Select
        aria-label="选择应用"
        placeholder="全部应用"
        value={appId}
        allowClear
        showSearch
        optionFilterProp="label"
        options={catalogs
          .filter((c) => c.kind === "application")
          .map((c) => ({ value: c.id, label: c.name }))}
        onChange={(id) => {
          setSearch("");
          onChange(id);
        }}
      />
      {appId ? (
        <>
          <Input
            aria-label="搜索模块"
            placeholder="搜索模块或路径"
            value={search}
            allowClear
            onChange={(e) => setSearch(e.target.value)}
          />
          <Tree
            blockNode
            defaultExpandAll
            key={`${appId}:${search}:${catalogs.length}`}
            selectedKeys={[unclassified ? "unclassified" : (moduleId ?? "all")]}
            treeData={[
              { key: "all", title: "全部模块" },
              { key: "unclassified", title: "未分类" },
              ...(search
                ? matches.map((c) => ({
                    key: c.id,
                    title: modulePath(catalogs, c.id),
                  }))
                : nodes),
            ]}
            onSelect={(keys) => {
              const id = String(keys[0] ?? "all");
              onChange(
                appId,
                ["all", "unclassified"].includes(id) ? undefined : id,
                id === "unclassified",
              );
            }}
          />
        </>
      ) : (
        <p className="muted">选择应用后浏览模块树</p>
      )}
      <a href="#/catalogs">管理应用与模块</a>
    </aside>
  );
}
