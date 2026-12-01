export type ModuleEntry = {
  id: string;
  kind: string;
  name: string;
  app_id?: string | null;
  parent_id?: string | null;
  position?: number;
  enabled?: boolean;
};
export function modulePath(entries: ModuleEntry[], id?: string | null): string {
  if (!id) return "未分类";
  const parts: string[] = [],
    seen = new Set<string>();
  let item = entries.find((e) => e.id === id);
  while (item && !seen.has(item.id)) {
    seen.add(item.id);
    parts.unshift(item.name);
    item = entries.find((e) => e.id === item?.parent_id);
  }
  return parts.join(" / ") || "历史模块";
}
export type ModuleNode = {
  key: string;
  value: string;
  title: string;
  disabled?: boolean;
  children: ModuleNode[];
};
export function moduleNodes(
  entries: ModuleEntry[],
  appId?: string,
  parentId: string | null = null,
  visited = new Set<string>(),
  parentDisabled = false,
): ModuleNode[] {
  if (!appId) return [];
  return entries
    .filter(
      (e) =>
        e.kind === "module" &&
        e.app_id === appId &&
        (e.parent_id ?? null) === parentId &&
        !visited.has(e.id),
    )
    .sort(
      (a, b) =>
        (a.position ?? 0) - (b.position ?? 0) || a.name.localeCompare(b.name),
    )
    .map((e) => ({
      key: e.id,
      value: e.id,
      title: e.name,
      disabled: parentDisabled || e.enabled === false,
      children: moduleNodes(
        entries,
        appId,
        e.id,
        new Set([...visited, e.id]),
        parentDisabled || e.enabled === false,
      ),
    }));
}
