"""Application/module ownership, immutable content, legacy migration and web admission."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from control_plane.entrypoints.api import app
from control_plane.infrastructure import db
from control_plane.modules import catalogs, imports, service
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


def entry(client, kind, name, **extra):
    r = client.post("/api/catalogs", json={"kind": kind, "name": name, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def setup_tree(client):
    app = entry(client, "application", "商城")
    root = entry(client, "module", "账号", app_id=app["id"])
    child = entry(client, "module", "登录", app_id=app["id"], parent_id=root["id"])
    leaf = entry(client, "module", "密码", app_id=app["id"], parent_id=child["id"])
    return app, root, child, leaf


def create(client, app, module=None, platform="android"):
    c = client.post("/api/cases", json={"name": "登录验证"}).json()
    content = dict(
        schema_version=3,
        app_id=app["id"],
        module_id=module["id"] if module else None,
        device_platform=platform,
        title="首次创建",
        purpose="验证登录成功",
        steps=["登录"],
        assertions=["显示账号名称"],
    )
    r = client.post(f"/api/cases/{c['id']}/versions", json=content)
    assert r.status_code == 201, r.text
    v = r.json()
    assert (
        client.put(
            f"/api/cases/{c['id']}/stable",
            json={"version_id": v["id"], "expected_version_id": None},
        ).status_code
        == 200
    )
    return c, v


def test_tree_scope_cycles_names_and_order(database):
    client = TestClient(app)
    application, root, child, leaf = setup_tree(client)
    other = entry(client, "application", "其他应用")
    assert (
        client.post(
            "/api/catalogs", json=dict(kind="module", name="账号", app_id=application["id"])
        ).status_code
        == 409
    )
    assert entry(client, "module", "账号", app_id=other["id"])
    assert entry(client, "module", "账号", app_id=application["id"], parent_id=child["id"])
    assert (
        client.post(
            "/api/catalogs",
            json=dict(kind="module", name="跨应用", app_id=other["id"], parent_id=root["id"]),
        ).status_code
        == 409
    )
    for parent in [root["id"], child["id"], leaf["id"]]:
        r = client.put(f"/api/catalogs/{root['id']}", json={"name": "账号", "parent_id": parent})
        assert r.status_code == 409 and r.json()["error"] == "module_cycle"
    assert client.delete(f"/api/catalogs/{root['id']}").status_code == 409
    moved = client.put(
        f"/api/catalogs/{leaf['id']}", json={"name": "密码登录", "parent_id": None, "position": 4}
    )
    assert moved.status_code == 200 and moved.json()["parent_id"] is None
    assert moved.json()["position"] == 4
    # Partial rename does not reset parent or sort position.
    updated = client.put(f"/api/catalogs/{child['id']}", json={"name": "登录方式"})
    assert updated.json()["parent_id"] == root["id"]


def test_case_move_search_stable_and_snapshot(database):
    client = TestClient(app)
    application, root, child, leaf = setup_tree(client)
    case, version = create(client, application, leaf)
    create(client, application)
    query = {"app_id": application["id"], "module_id": root["id"]}
    assert client.get("/api/cases", params=query).json()["total"] == 1
    assert (
        client.get("/api/cases", params={**query, "include_descendants": False}).json()["total"]
        == 0
    )
    assert (
        client.get("/api/cases", params={"app_id": application["id"], "unclassified": True}).json()[
            "total"
        ]
        == 1
    )
    with database.begin() as conn:
        c = db.one(conn, "SELECT * FROM cases WHERE id=:id", id=case["id"])
        before = catalogs.execution_content(conn, c, version["content"])
        assert before["catalog_snapshot"]["module_path"] == "账号 / 登录 / 密码"
    move = {
        "case_ids": [case["id"]],
        "app_id": application["id"],
        "module_id": child["id"],
        "expected_revisions": {case["id"]: 1},
    }
    assert client.put("/api/cases/organization", json=move).status_code == 200
    assert client.put("/api/cases/organization", json=move).status_code == 409
    overview = client.get("/api/overview").json()
    c = next(c for c in overview["cases"] if c["id"] == case["id"])
    v = next(v for v in overview["versions"] if v["id"] == version["id"])
    assert c["module_id"] == child["id"] and c["stable_version_id"] == version["id"]
    assert v["content"] == version["content"]
    assert len([v for v in overview["versions"] if v["case_id"] == case["id"]]) == 1
    assert client.delete(f"/api/catalogs/{leaf['id']}").status_code == 200
    assert before["catalog_snapshot"]["module_path"] == "账号 / 登录 / 密码"
    # Stale edit cannot move it back to a former folder.
    assert (
        client.post(f"/api/cases/{case['id']}/versions", json=version["content"]).status_code == 409
    )


def test_batch_move_atomic_and_disabled_ancestors(database):
    client = TestClient(app)
    application, root, child, leaf = setup_tree(client)
    a, _ = create(client, application, leaf)
    b, _ = create(client, application, child)
    r = client.put(
        "/api/cases/organization",
        json={
            "case_ids": [a["id"], b["id"]],
            "app_id": application["id"],
            "module_id": None,
            "expected_revisions": {a["id"]: 1, b["id"]: 9},
        },
    )
    assert r.status_code == 409
    assert client.get("/api/cases", params={"module_id": leaf["id"]}).json()["total"] == 1
    client.put(f"/api/catalogs/{root['id']}", json={"name": "账号", "enabled": False})
    r = client.post(
        "/api/catalogs",
        json={
            "kind": "module",
            "name": "新模块",
            "app_id": application["id"],
            "parent_id": leaf["id"],
        },
    )
    assert r.status_code == 409


def test_platform_fields_and_browser_never_matches_phone(database):
    client = TestClient(app)
    application = entry(client, "application", "网站")
    case, version = create(client, application, platform="browser")
    assert client.get("/api/cases", params={"device_platform": "browser"}).json()["total"] == 1
    assert not service.matches_device(version["content"], [], None)
    assert not service.matches_device(version["content"], [], "android")
    response = client.post("/api/runs", json={"case_id": case["id"], "request_id": str(uuid4())})
    assert response.status_code == 409 and response.json()["error"] == "browser_task_required"
    bad = {**version["content"], "android_version_ids": [str(uuid4())]}
    assert client.post(f"/api/cases/{case['id']}/versions", json=bad).status_code == 422
    android = entry(client, "android_version", "16")
    android_case, android_v = create(client, application)
    good = {**android_v["content"], "android_version_ids": [android["id"]]}
    assert client.post(f"/api/cases/{android_case['id']}/versions", json=good).status_code == 201


def test_import_full_module_path_and_platform(database):
    client = TestClient(app)
    application, root, child, leaf = setup_tree(client)
    with database.begin() as conn:
        _, content = imports.normalize(
            conn,
            dict(
                code="WEB-001",
                target="app",
                module="账号 / 登录 / 密码",
                purpose="导入",
                steps="登录",
                assertions="成功",
                device_platform="浏览器",
            ),
            None,
            None,
            application["id"],
            "android",
        )
        assert content["schema_version"] == 3 and content["device_platform"] == "browser"
        assert content["module_id"] == leaf["id"]
        assert content["catalog_snapshot"][leaf["id"]] == "账号 / 登录 / 密码"


def test_migration_preserves_versions_and_assigns_current_owner(database):
    # Build a real pre-migration schema, including duplicate names under different apps.
    schema = "legacy_" + uuid4().hex
    paths = sorted((Path(__file__).resolve().parents[2] / "migrations/versions").glob("*.sql"))
    with database.begin() as conn:
        conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
        conn.exec_driver_sql(f"SET LOCAL search_path TO {schema}")
        for path in paths:
            if path.name.startswith("0018"):
                break
            conn.exec_driver_sql(path.read_text())
        app_a, app_b, mod_a, mod_b, system, c, v = [uuid4() for _ in range(7)]
        for aid in [app_a, app_b]:
            db.execute(
                conn,
                "INSERT INTO catalog_entries(id,kind,name) VALUES (:id,'application',:name)",
                id=aid,
                name="待整理应用" if aid == app_a else str(aid),
            )
        for mid, aid in [(mod_a, app_a), (mod_b, app_b)]:
            db.execute(
                conn,
                "INSERT INTO catalog_entries(id,kind,name,parent_id) VALUES (:id,'app_module','同名',:app)",
                id=mid,
                app=aid,
            )
        db.execute(
            conn,
            "INSERT INTO catalog_entries(id,kind,name) VALUES (:id,'system_module','同名')",
            id=system,
        )
        db.execute(conn, "INSERT INTO cases(id,name) VALUES (:id,'旧用例')", id=c)
        content = dict(
            target="android_os", title="old", steps=["a"], assertions=["b"], module_id=str(system)
        )
        db.execute(
            conn,
            "INSERT INTO case_versions(id,case_id,content,created_by) VALUES (:id,:case,CAST(:value AS jsonb),'anonymous')",
            id=v,
            case=c,
            value=json.dumps(content),
        )
        db.execute(conn, "UPDATE cases SET stable_version_id=:v WHERE id=:id", v=v, id=c)
        conn.exec_driver_sql(
            next(p for p in paths if p.name == "0018_application_tree.sql").read_text()
        )
        assert (
            db.one(conn, "SELECT content FROM case_versions WHERE id=:id", id=v)["content"]
            == content
        )
        record = db.one(conn, "SELECT * FROM cases WHERE id=:id", id=c)
        assert (
            record["module_id"] == system
            and record["stable_version_id"] == v
            and record["app_id"] == catalogs.UNSORTED_APP
        )
        assert db.one(conn, "SELECT count(*) n FROM catalog_entries WHERE kind='module'")["n"] == 3
        conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
