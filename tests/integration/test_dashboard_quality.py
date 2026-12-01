"""Quality cohort, current Stable coverage and historical comparison regressions."""

import json
from datetime import timedelta
from uuid import uuid4

import pytest
from control_plane.entrypoints.api import app
from control_plane.infrastructure import db
from control_plane.modules import dashboard
from fastapi.testclient import TestClient
from test_dashboard import NOW

pytestmark = pytest.mark.integration


def case(conn, *, level="P1", platform="android", status="active", app=None, module=None):
    cid, vid = uuid4(), uuid4()
    db.execute(
        conn,
        "INSERT INTO cases(id,name,code,app_id,module_id) VALUES (:id,'测试用例',:code,:app,:module)",
        id=cid,
        code=str(cid),
        app=app or "00000000-0000-0000-0000-000000001801",
        module=module,
    )
    content = dict(
        title="测试",
        steps=["操作"],
        assertions=["通过"],
        level=level,
        device_platform=platform,
        status=status,
    )
    db.execute(
        conn,
        "INSERT INTO case_versions(id,case_id,content,created_by) VALUES (:id,:case,CAST(:content AS jsonb),'anonymous')",
        id=vid,
        case=cid,
        content=json.dumps(content),
    )
    db.execute(conn, "UPDATE cases SET stable_version_id=:v WHERE id=:c", v=vid, c=cid)
    return cid, vid, content


def run(
    conn,
    c,
    verdicts=("pass",),
    *,
    at=NOW,
    config=None,
    cancelled=False,
    state="completed",
    evidence="complete",
    task=None,
    simulation=False,
    diagnostics=None,
):
    cid, vid, content = c
    rid, crid = uuid4(), uuid4()
    config = {"auto_assign": True} if config is None else config
    snapshot = dict(name="质量测试", configuration=config, case_ids=[str(cid)])
    db.execute(
        conn,
        """INSERT INTO runs(id,request_id,request_fingerprint,created_at,task_snapshot,cancel_requested,task_id)
        VALUES (:id,:req,'test',:at,CAST(:snap AS jsonb),:cancel,:task)""",
        id=rid,
        req=uuid4(),
        at=at,
        snap=json.dumps(snapshot),
        cancel=cancelled,
        task=task,
    )
    db.execute(
        conn,
        "INSERT INTO case_runs(id,run_id,case_id) VALUES (:id,:run,:case)",
        id=crid,
        run=rid,
        case=cid,
    )
    for number, verdict in enumerate(verdicts, 1):
        db.execute(
            conn,
            """INSERT INTO attempts(id,case_run_id,number,state,verdict,cleanup,evidence,simulation,version_id,snapshot,finished_at,diagnostics)
            VALUES (:id,:cr,:num,:state,:verdict,:cleanup,:evidence,:simulation,:version,CAST(:snap AS jsonb),:at,CAST(:diag AS jsonb))""",
            id=uuid4(),
            cr=crid,
            num=number,
            state=state,
            verdict=verdict,
            cleanup="failed" if state == "needs_recovery" else "verified",
            evidence=evidence,
            simulation=simulation,
            version=vid,
            snap=json.dumps(content),
            at=at,
            diag=json.dumps(diagnostics or {}),
        )
    return rid


def test_cohort_rates_retry_cancellation_and_unknown(database):
    with database.begin() as conn:
        c = case(conn)
        run(conn, c, ("fail", "pass"))
        run(conn, case(conn), ("fail",), evidence="partial")
        run(conn, case(conn), ("blocked",), evidence="missing")
        run(conn, case(conn), ("inconclusive",), evidence="complete")
        run(conn, case(conn), ("fail",), config={"auto_assign": True, "max_retries": 2})
        run(conn, case(conn), ("blocked",), state="needs_recovery", evidence="missing")
        run(conn, case(conn), cancelled=True)
        run(conn, case(conn), ("not_evaluated",), state="queued")
        run(conn, case(conn), ("fail",), simulation=True, config={})
        result = dashboard.read(conn, mode="all", now=NOW)
        assert result["cases"] == 9 and result["attempts"] == 10
        assert result["settled_cases"] == 4 and result["excluded_cases"] == 5
        assert result["first_pass_rate"] == 0 and result["final_pass_rate"] == 25
        assert result["effective_conclusion_rate"] == 50 and result["pass_rate"] == 50
        assert result["failure_evidence"] == {"complete": 1, "partial": 1, "missing": 1}
        assert result["failure_evidence_rate"] == 33.3
        assert result["coverage_verified"] == 2 and result["coverage_total"] == 9
        assert result["critical_risk_count"] == 8
        simulated = dashboard.read(conn, mode="simulation", now=NOW)
        assert simulated["coverage_rate"] is None and simulated["first_pass_rate"] is None
        assert simulated["critical_risk_count"] is None
        assert simulated["settled_cases"] == 0


def test_current_stable_coverage_disabled_and_versions(database):
    with database.begin() as conn:
        c = case(conn)
        run(conn, c, at=NOW - timedelta(days=1))
        run(conn, c)  # Repeated passes don't inflate distinct coverage.
        run(conn, case(conn, status="disabled"))
        case(conn, status="draft")
        case(conn)  # Untested enabled case remains in denominator.
        first = dashboard.read(conn, now=NOW)
        assert first["coverage_total"] == 2 and first["coverage_verified"] == 1
        new_version = uuid4()
        db.execute(
            conn,
            "INSERT INTO case_versions(id,case_id,content,created_by) VALUES (:id,:case,CAST(:content AS jsonb),'anonymous')",
            id=new_version,
            case=c[0],
            content=json.dumps(c[2]),
        )
        db.execute(conn, "UPDATE cases SET stable_version_id=:v WHERE id=:c", v=new_version, c=c[0])
        updated = dashboard.read(conn, now=NOW)
        assert updated["coverage_verified"] == 0 and updated["coverage_rate"] == 0
        assert updated["levels"][1]["untested"] == 2


def test_platform_classification_and_diagnostics_eligibility(database):
    with database.begin() as conn:
        diag = {"status": "complete", "incidents": [{"kind": "anr"}]}
        run(conn, case(conn), diagnostics=diag)
        run(conn, case(conn, platform="ios"))
        run(conn, case(conn, platform="browser"), config={"browser": {"engine": "chromium"}})
        run(conn, case(conn), ("fail",), config={}, simulation=True)
        result = dashboard.read(conn, now=NOW)
        assert result["batches"] == 3
        assert result["diagnostics_total"] == result["diagnostics_complete"] == result["anr"] == 1
        browser = dashboard.read(conn, device_platform="browser", now=NOW)
        assert browser["batches"] == 1 and browser["diagnostics_total"] == 0
        assert browser["coverage_total"] == browser["coverage_verified"] == 1
        assert dashboard.read(conn, mode="simulation", now=NOW)["batches"] == 1


def test_result_change_baselines_outside_window_and_version_boundary(database):
    with database.begin() as conn:
        c = case(conn)
        baseline = run(conn, c, at=NOW - timedelta(days=8))
        run(conn, c, ("fail",))
        result = dashboard.read(conn, now=NOW)
        assert result["change_counts"] == {"new_failure": 1}
        assert result["changes"][0]["previous_run_id"] == baseline
        assert result["changes"][0]["environment_verified"] is False
        recovery = run(conn, c, ("pass",), at=NOW + timedelta(minutes=1))
        recovered = dashboard.read(conn, now=NOW + timedelta(minutes=1))
        assert recovered["change_counts"] == {"recovered": 1}
        vid = uuid4()
        db.execute(
            conn,
            "INSERT INTO case_versions(id,case_id,content,created_by) VALUES (:id,:case,CAST(:content AS jsonb),'anonymous')",
            id=vid,
            case=c[0],
            content=json.dumps(c[2]),
        )
        run(conn, (c[0], vid, c[2]), ("fail",), at=NOW + timedelta(minutes=2))
        changed = dashboard.read(conn, now=NOW + timedelta(minutes=2))
        assert changed["change_counts"] == {"version_changed": 1}
        assert changed["changes"][0]["previous_run_id"] == recovery


def test_app_module_subtree_and_task_scope(database):
    with database.begin() as conn:
        app_id, parent, child, task = uuid4(), uuid4(), uuid4(), uuid4()
        db.execute(
            conn,
            "INSERT INTO catalog_entries(id,kind,name) VALUES (:id,'application','应用')",
            id=app_id,
        )
        db.execute(
            conn,
            "INSERT INTO catalog_entries(id,kind,name,app_id) VALUES (:id,'module','父模块',:app)",
            id=parent,
            app=app_id,
        )
        db.execute(
            conn,
            "INSERT INTO catalog_entries(id,kind,name,app_id,parent_id) VALUES (:id,'module','子模块',:app,:parent)",
            id=child,
            app=app_id,
            parent=parent,
        )
        db.execute(
            conn,
            "INSERT INTO test_tasks(id,request_id,name,configuration,created_by) VALUES (:id,:req,'任务','{}','anonymous')",
            id=task,
            req=uuid4(),
        )
        a = case(conn, app=app_id, module=child, platform="browser")
        b = case(conn, app=app_id, module=parent, level="P2")
        run(conn, a, task=task)
        run(conn, b)
        db.execute(
            conn,
            "INSERT INTO task_cases(task_id,case_id,position) VALUES (:task,:case,0)",
            task=task,
            case=a[0],
        )
        result = dashboard.read(conn, app_id=app_id, module_id=parent, now=NOW)
        assert result["coverage_total"] == 2 and result["batches"] == 2
        assert dashboard.read(conn, module_id=child, now=NOW)["coverage_total"] == 1
        selected = dashboard.read(conn, task_id=task, now=NOW)
        assert selected["coverage_total"] == selected["coverage_verified"] == 1
        assert dashboard.read(conn, level="P2", now=NOW)["batches"] == 1
    client = TestClient(app)
    response = client.get(
        f"/api/dashboard?app_id={app_id}&module_id={parent}&level=P1&device_platform=browser"
    )
    assert response.status_code == 200, response.text
    for query in ("app_id=bad", "module_id=bad", "level=P9", "device_platform=windows"):
        assert client.get(f"/api/dashboard?{query}").status_code == 422


def test_terminal_without_verdict_does_not_inflate_conclusion_rate(database):
    with database.begin() as conn:
        run(conn, case(conn))
        run(conn, case(conn), ("not_evaluated",))
        result = dashboard.read(conn, now=NOW)
        assert result["settled_cases"] == 2
        assert result["effective_conclusion_rate"] == result["final_pass_rate"] == 50
        assert result["levels"][1]["unevaluated"] == 1
        assert result["coverage_verified"] == 1


def test_filtered_batch_retains_whole_batch_state_and_preflight_scope(database):
    with database.begin() as conn:
        a, b = case(conn, level="P1"), case(conn, level="P2")
        rid = run(conn, a)
        cr = uuid4()
        db.execute(
            conn,
            "INSERT INTO case_runs(id,run_id,case_id) VALUES (:id,:run,:case)",
            id=cr,
            run=rid,
            case=b[0],
        )
        db.execute(
            conn,
            "INSERT INTO attempts(id,case_run_id,number,simulation) VALUES (:id,:cr,1,false)",
            id=uuid4(),
            cr=cr,
        )
        r = dashboard.read(conn, level="P1", now=NOW)
        assert r["cases"] == 1 and r["batch_states"] == {"running": 1}
        # Preflight failure has no attempt and still reports selected planned cases.
        db.execute(
            conn,
            """INSERT INTO runs(id,request_id,request_fingerprint,created_at,task_snapshot,blocked_reason)
          VALUES (:id,:request,'fixture',:at,CAST(:snapshot AS jsonb),'执行模型不可用')""",
            id=uuid4(),
            request=uuid4(),
            at=NOW,
            snapshot=json.dumps(
                dict(
                    name="预检",
                    configuration={"browser": {"engine": "chromium"}},
                    case_ids=[str(a[0]), str(b[0])],
                )
            ),
        )
        result = dashboard.read(conn, level="P1", now=NOW)
        assert result["batches"] == 2 and result["cases"] == 2
        assert result["settled_cases"] == 1 and result["causes"]["model"] == 1


def test_empty_quality_denominators_are_unknown(database):
    with database.begin() as conn:
        result = dashboard.read(conn, now=NOW)
        for key in (
            "coverage_rate",
            "first_pass_rate",
            "final_pass_rate",
            "pass_rate",
            "effective_conclusion_rate",
            "failure_evidence_rate",
        ):
            assert result[key] is None
