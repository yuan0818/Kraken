"""Application ownership and module trees; historical content remains immutable."""

from uuid import UUID, uuid4

from control_plane.infrastructure.db import execute, one, rows
from sqlalchemy.exc import IntegrityError

UNSORTED_APP = UUID("00000000-0000-0000-0000-000000001801")


def conflict(code, detail):
    from control_plane.modules.service import Conflict

    raise Conflict(code, detail)


def lock_tree(conn):
    # Serialize topology edits and case assignment so moves/deletes cannot race validation.
    execute(conn, "SELECT pg_advisory_xact_lock(180018)")


def list_entries(conn):
    return rows(
        conn,
        """SELECT e.*,
        (SELECT count(*) FROM case_version_catalog_refs r WHERE r.entry_id=e.id) AS reference_count
        FROM catalog_entries e ORDER BY e.position,lower(e.name),e.id""",
    )


def module_path(conn, module_id):
    if not module_id:
        return "未分类"
    parts = rows(
        conn,
        """WITH RECURSIVE path AS (
        SELECT id,parent_id,name,0 AS depth FROM catalog_entries WHERE id=:id
        UNION ALL SELECT e.id,e.parent_id,e.name,p.depth+1 FROM catalog_entries e
        JOIN path p ON e.id=p.parent_id)
        SELECT name FROM path ORDER BY depth DESC""",
        id=module_id,
    )
    return " / ".join(p["name"] for p in parts)


def validate_organization(conn, app_id, module_id, require_enabled=True):
    app = one(conn, "SELECT * FROM catalog_entries WHERE id=:id", id=app_id)
    if not app or app["kind"] != "application":
        conflict("invalid_app", "请选择有效的所属应用")
    if require_enabled and not app["enabled"]:
        conflict("app_disabled", "所属应用已停用")
    if module_id:
        module = one(conn, "SELECT * FROM catalog_entries WHERE id=:id", id=module_id)
        if not module or module["kind"] != "module" or module["app_id"] != app["id"]:
            conflict("app_scope_mismatch", "模块必须属于所选应用")
        if require_enabled:
            disabled = one(
                conn,
                """WITH RECURSIVE path AS (
                SELECT id,parent_id,enabled FROM catalog_entries WHERE id=:id
                UNION ALL SELECT e.id,e.parent_id,e.enabled FROM catalog_entries e
                JOIN path p ON e.id=p.parent_id)
                SELECT id FROM path WHERE NOT enabled LIMIT 1""",
                id=module_id,
            )
            if disabled:
                conflict("catalog_disabled", "模块或上级模块已停用")
    return app


def save_entry(conn, values, subject, entry_id=None):
    from control_plane.modules.service import audit

    lock_tree(conn)
    values = dict(values)
    old = (
        one(conn, "SELECT * FROM catalog_entries WHERE id=:id FOR UPDATE", id=entry_id)
        if entry_id
        else None
    )
    if entry_id and not old:
        conflict("not_found", "基础数据不存在")
    if old:
        values = {**dict(old), **values}
    kind = old["kind"] if old else values["kind"]
    parent_id = values.get("parent_id", old["parent_id"] if old else None)
    app_id = old["app_id"] if old else values.get("app_id")
    # Accept legacy clients/import files while storing a single module model.
    if kind == "system_module":
        kind, app_id, parent_id = "module", UNSORTED_APP, None
    elif kind == "app_module":
        kind, app_id, parent_id = "module", parent_id, None
    if old and kind != "module" and parent_id != old["parent_id"]:
        conflict("immutable_catalog_owner", "应用版本的所属应用不能修改")
    if kind == "module":
        validate_organization(conn, app_id, parent_id, values["enabled"])
        if entry_id and parent_id:
            cycle = one(
                conn,
                """WITH RECURSIVE children AS (
                SELECT id FROM catalog_entries WHERE id=:id
                UNION ALL SELECT e.id FROM catalog_entries e JOIN children c ON e.parent_id=c.id)
                SELECT id FROM children WHERE id=:parent""",
                id=entry_id,
                parent=parent_id,
            )
            if cycle:
                conflict("module_cycle", "不能将模块移动到自身或子模块下")
    elif kind == "app_version":
        validate_organization(conn, parent_id, None, values["enabled"])
    elif parent_id:
        conflict("invalid_parent", "该基础数据不能设置父模块")
    params = dict(
        name=values["name"],
        description=values.get("description", ""),
        enabled=values["enabled"],
        position=values.get("position", old["position"] if old else 0),
        parent_id=parent_id,
        app_id=app_id,
        kind=kind,
    )
    try:
        with conn.begin_nested():
            if old:
                result = one(
                    conn,
                    """UPDATE catalog_entries SET name=:name,description=:description,
                    enabled=:enabled,parent_id=:parent_id,position=:position,updated_at=now()
                    WHERE id=:id RETURNING *""",
                    id=entry_id,
                    **params,
                )
            else:
                result = one(
                    conn,
                    """INSERT INTO catalog_entries
                    (id,kind,name,description,enabled,parent_id,app_id,position)
                    VALUES (:id,:kind,:name,:description,:enabled,:parent_id,:app_id,:position)
                    RETURNING *""",
                    id=uuid4(),
                    **params,
                )
    except IntegrityError:
        conflict("duplicate_catalog_name", "同一应用、同一父模块下已存在该名称")
    audit(conn, subject, "catalog.update" if old else "catalog.create", result["id"])
    return dict(result)


def delete_entry(conn, entry_id, subject):
    from control_plane.modules.service import audit

    lock_tree(conn)
    entry = one(conn, "SELECT * FROM catalog_entries WHERE id=:id FOR UPDATE", id=entry_id)
    if not entry:
        conflict("not_found", "基础数据不存在")
    if entry["id"] == UNSORTED_APP:
        conflict("reserved_application", "待整理应用用于兼容未归类数据，不能删除")
    if one(
        conn,
        "SELECT id FROM catalog_entries WHERE parent_id=:id OR app_id=:id LIMIT 1",
        id=entry_id,
    ) or one(conn, "SELECT id FROM cases WHERE app_id=:id OR module_id=:id LIMIT 1", id=entry_id):
        conflict("catalog_in_use", "存在下级模块、版本或用例，请先迁移内容")
    if entry["kind"] not in {"module", "application"} and one(
        conn,
        "SELECT version_id FROM case_version_catalog_refs WHERE entry_id=:id LIMIT 1",
        id=entry_id,
    ):
        conflict("catalog_in_use", "适用条件已被用例版本引用，可改为停用")
    # Labels and paths are retained in immutable JSON; grouping is no longer a version FK.
    execute(conn, "DELETE FROM case_version_catalog_refs WHERE entry_id=:id", id=entry_id)
    execute(conn, "DELETE FROM catalog_entries WHERE id=:id", id=entry_id)
    audit(conn, subject, "catalog.delete", entry_id)
    return {"deleted": True}


def resolve_content(conn, content, case_code):
    from platform_contracts.models import CaseContent

    lock_tree(conn)
    value = CaseContent.model_validate(content).model_dump(mode="json")
    fields = {
        "module_id": "module",
        "app_id": "application",
        "android_version_ids": "android_version",
        "ios_version_ids": "ios_version",
        "app_version_ids": "app_version",
        "device_model_ids": "device_model",
        "chip_platform_ids": "chip_platform",
    }
    refs = {}
    for field, kind in fields.items():
        ids = value[field] if isinstance(value[field], list) else [value[field]]
        for entry_id in ids:
            if not entry_id:
                continue
            entry = one(conn, "SELECT * FROM catalog_entries WHERE id=:id", id=entry_id)
            if not entry or entry["kind"] != kind:
                conflict("invalid_catalog_reference", f"{field} 引用了不存在或分类错误的基础数据")
            if not entry["enabled"]:
                conflict("catalog_disabled", f"{entry['name']} 已停用，请重新选择")
            if kind == "module":
                app_id = value.get("app_id") or entry["app_id"]
                validate_organization(conn, app_id, entry_id)
            if kind == "app_version" and str(entry["parent_id"]) != value["app_id"]:
                conflict("app_scope_mismatch", "应用版本必须属于所选应用")
            refs[entry_id] = module_path(conn, entry_id) if kind == "module" else entry["name"]
    value["catalog_snapshot"] = refs
    value["case_code"] = case_code
    return value


def move_cases(conn, body, subject):
    from control_plane.modules.service import audit

    lock_tree(conn)
    validate_organization(conn, body.app_id, body.module_id)
    ids = sorted(set(body.case_ids))
    for case_id in ids:
        case = one(conn, "SELECT * FROM cases WHERE id=:id FOR UPDATE", id=case_id)
        if not case:
            conflict("not_found", "部分用例不存在，未执行移动")
        if body.expected_revisions.get(str(case_id)) != case["organization_revision"]:
            conflict("case_organization_changed", "用例归属已变化，请刷新后重试")
        if case["app_id"] != body.app_id:
            # App versions in immutable Stable would refer to the previous product.
            constrained = one(
                conn,
                """SELECT id FROM case_versions WHERE case_id=:id
                AND jsonb_array_length(coalesce(content->'app_version_ids','[]'::jsonb)) > 0 LIMIT 1""",
                id=case_id,
            )
            if constrained:
                conflict(
                    "app_version_scope",
                    "用例已有应用版本约束，不能直接跨应用移动；请在目标应用建立用例",
                )
        execute(
            conn,
            """UPDATE cases SET app_id=:app,module_id=:module,
            organization_revision=organization_revision+1 WHERE id=:id""",
            app=body.app_id,
            module=body.module_id,
            id=case_id,
        )
        audit(
            conn,
            subject,
            "case.move",
            case_id,
            {
                "app_id": str(body.app_id),
                "module_id": str(body.module_id) if body.module_id else None,
            },
        )
    return {"moved": len(ids)}


def execution_content(conn, case, content):
    """Capture today's grouping only when a new attempt starts, never edit historical JSON."""
    value = dict(content)
    app = one(conn, "SELECT name FROM catalog_entries WHERE id=:id", id=case["app_id"])
    # Legacy OS contracts disallow app_id; dedicated snapshot labels work for all versions.
    value["catalog_snapshot"] = dict(value.get("catalog_snapshot", {}))
    value["catalog_snapshot"]["application_name"] = app["name"] if app else "待整理应用"
    value["catalog_snapshot"]["module_path"] = module_path(conn, case["module_id"])
    if value.get("schema_version") == 3:
        value["app_id"] = str(case["app_id"])
        value["module_id"] = str(case["module_id"]) if case["module_id"] else None
        value["catalog_snapshot"][value["app_id"]] = value["catalog_snapshot"]["application_name"]
        if value["module_id"]:
            value["catalog_snapshot"][value["module_id"]] = value["catalog_snapshot"]["module_path"]
    return value
