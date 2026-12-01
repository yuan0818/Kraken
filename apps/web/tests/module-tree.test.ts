import assert from "node:assert/strict";
import test from "node:test";
import { modulePath, moduleNodes } from "../src/module-tree-model.ts";
const entries = [
  {
    id: "r",
    kind: "module",
    name: "账号",
    app_id: "app",
    parent_id: null,
    position: 2,
    enabled: true,
  },
  {
    id: "c",
    kind: "module",
    name: "登录",
    app_id: "app",
    parent_id: "r",
    enabled: true,
  },
  {
    id: "l",
    kind: "module",
    name: "密码",
    app_id: "app",
    parent_id: "c",
    enabled: true,
  },
  {
    id: "o",
    kind: "module",
    name: "账号",
    app_id: "other",
    parent_id: null,
    enabled: true,
  },
  {
    id: "a",
    kind: "module",
    name: "首页",
    app_id: "app",
    parent_id: null,
    position: 1,
    enabled: true,
  },
];
test("module picker scopes by app, sorts roots and retains nested paths", () => {
  const nodes = moduleNodes(entries, "app");
  assert.deepEqual(
    nodes.map((n) => n.key),
    ["a", "r"],
  );
  assert.equal(nodes[1].children[0].children[0].key, "l");
  assert.equal(modulePath(entries, "l"), "账号 / 登录 / 密码");
  assert.equal(modulePath(entries, null), "未分类");
});
test("disabled ancestors disable descendants in assignment picker", () => {
  const nodes = moduleNodes(
    entries.map((e) => ({ ...e, enabled: e.id !== "r" })),
    "app",
  );
  assert.equal(nodes[1].children[0].children[0].disabled, true);
});
