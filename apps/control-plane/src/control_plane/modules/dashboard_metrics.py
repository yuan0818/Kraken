"""Quality metrics over settled case executions and current enabled Stable scope."""

from collections import Counter

from control_plane.infrastructure import db
from control_plane.modules import tasks


def rate(numerator, denominator):
    return round(numerator / denominator * 100, 1) if denominator else None


def inventory(conn, app_id, module_id, device_platform, level):
    clauses, params = ["true"], {}
    for key, value, expression in (
        ("app", app_id, "c.app_id"),
        (
            "platform",
            device_platform,
            "coalesce(v.content->>'device_platform',CASE WHEN v.content->>'target'='ios_os' THEN 'ios' ELSE 'android' END)",
        ),
        ("level", level, "coalesce(v.content->>'level','P2')"),
    ):
        if value:
            clauses.append(f"{expression}=:{key}")
            params[key] = value
    if module_id:
        clauses.append("""c.module_id IN (WITH RECURSIVE tree AS (
            SELECT id FROM catalog_entries WHERE id=:module
            UNION SELECT e.id FROM catalog_entries e JOIN tree t ON e.parent_id=t.id)
            SELECT id FROM tree)""")
        params["module"] = module_id
    return db.rows(
        conn,
        """SELECT c.id,c.code,c.name,c.stable_version_id,c.app_id,c.module_id,
        jsonb_build_object('level',coalesce(v.content->>'level','P2'),
          'status',coalesce(v.content->>'status','active')) AS content,
        app.name AS app_name,module.name AS module_name
        FROM cases c LEFT JOIN case_versions v ON v.id=c.stable_version_id
        LEFT JOIN catalog_entries app ON app.id=c.app_id
        LEFT JOIN catalog_entries module ON module.id=c.module_id WHERE """
        + " AND ".join(clauses),
        **params,
    )


def settled(run, attempt):
    return (
        not run["cancel_requested"]
        and attempt["state"] in {"completed", "blocked"}
        and attempt["cleanup"] != "failed"
        and not tasks.retryable(run, attempt)
    )


def cause(attempt):
    # Only explicit messages are classified. These are operational categories,
    # not a diagnosis of product root cause; everything else remains unknown.
    reason = (attempt["reason"] or "").lower()
    if attempt["cleanup"] == "failed":
        return "cleanup"
    if any(
        s in reason
        for s in ("device offline", "device not found", "设备离线", "设备不可用", "设备断开")
    ):
        return "device"
    if any(s in reason for s in ("无可用设备", "无可用节点", "no eligible", "no available device")):
        return "resource"
    if any(
        s in reason
        for s in (
            "模型请求失败",
            "模型不可用",
            "model request failed",
            "rate limit",
            "invalid api key",
        )
    ):
        return "model"
    if any(s in reason for s in ("超时", "timeout", "timed out")):
        return "timeout"
    if any(
        s in reason for s in ("证据缺失", "证据不足", "missing evidence", "insufficient evidence")
    ):
        return "evidence"
    if attempt["verdict"] == "fail":
        return "assertion"
    return "unknown"


def reference(item):
    return dict(
        run_id=item["run_id"],
        case_id=item["case_id"],
        attempt_id=item["id"],
        name=f"{item['code']} · {item['name']}",
    )


def changes(conn, candidates):
    if not candidates:
        return []
    # The reference is the most recent settled real result of the same case and
    # task before this batch. Do not skip a version change to cherry-pick a pass.
    previous = db.rows(
        conn,
        """
        SELECT current.id AS current_id, prior.* FROM attempts current
        JOIN case_runs cr ON cr.id=current.case_run_id
        JOIN runs r ON r.id=cr.run_id
        LEFT JOIN LATERAL (
          SELECT a.verdict,a.version_id,a.id AS attempt_id,pr.id AS run_id
          FROM case_runs pc JOIN runs pr ON pr.id=pc.run_id
          JOIN LATERAL (SELECT * FROM attempts WHERE case_run_id=pc.id
            ORDER BY number DESC LIMIT 1) a ON true
          WHERE pc.case_id=cr.case_id AND pr.task_id IS NOT DISTINCT FROM r.task_id
            AND (pr.created_at,pr.id)<(r.created_at,r.id)
            AND NOT pr.cancel_requested AND NOT a.simulation
            AND a.state IN ('completed','blocked') AND a.cleanup<>'failed'
            AND a.verdict IN ('pass','fail','blocked','inconclusive','not_evaluated')
            AND NOT (a.cleanup='verified' AND a.finished_at IS NOT NULL
              AND a.verdict IN ('fail','blocked','inconclusive')
              AND a.number<=coalesce((pr.task_snapshot->'configuration'->>'max_retries')::int,0))
          ORDER BY pr.created_at DESC,pr.id DESC LIMIT 1
        ) prior ON true WHERE current.id=ANY(:ids)
    """,
        ids=[a["id"] for a in candidates],
    )
    lookup = {p["current_id"]: p for p in previous}
    result = []
    for a in candidates:
        p = lookup[a["id"]]
        if not p["attempt_id"]:
            kind = "first_execution"
        elif not a["version_id"] or a["version_id"] != p["version_id"]:
            kind = "version_changed"
        elif p["verdict"] == "pass" and a["verdict"] == "fail":
            kind = "new_failure"
        elif p["verdict"] == "fail" and a["verdict"] == "fail":
            kind = "persistent_failure"
        elif p["verdict"] == "fail" and a["verdict"] == "pass":
            kind = "recovered"
        elif p["verdict"] == a["verdict"] == "pass":
            kind = "stable_pass"
        else:
            kind = "inconclusive_baseline"
        result.append(
            reference(a)
            | dict(
                kind=kind,
                verdict=a["verdict"],
                previous_verdict=p["verdict"],
                previous_run_id=p["run_id"],
                previous_attempt_id=p["attempt_id"],
                environment_verified=False,
            )
        )
    return result


def summarize(conn, runs, facts, inventory, task_id, mode):
    run_map = {r["id"]: r for r in runs}
    closed = [a for a in facts if not a["simulation"] and settled(run_map[a["run_id"]], a)]
    passed = sum(a["verdict"] == "pass" for a in closed)
    conclusive = sum(a["verdict"] in {"pass", "fail"} for a in closed)
    first = sum(a["first_verdict"] == "pass" for a in closed)
    problem = [a for a in closed if a["verdict"] in {"fail", "blocked", "inconclusive"}]
    evidence = Counter({"complete": 0, "partial": 0, "missing": 0})
    evidence.update(a["evidence"] for a in problem)
    # Diagnostics/operational issues also include unresolved recovery/retry states.
    outstanding = [
        a
        for a in facts
        if not run_map[a["run_id"]]["cancel_requested"]
        and (a["verdict"] in {"fail", "blocked", "inconclusive"} or a["state"] == "needs_recovery")
    ]
    causes = Counter(cause(a) for a in outstanding)
    for r in runs:
        if r["blocked_reason"] and not r["cancel_requested"]:
            causes[
                cause({"reason": r["blocked_reason"], "cleanup": "pending", "verdict": "blocked"})
            ] += 1

    if task_id:
        selected = {
            r["case_id"]
            for r in db.rows(conn, "SELECT case_id FROM task_cases WHERE task_id=:id", id=task_id)
        }
        inventory = [c for c in inventory if c["id"] in selected]
    eligible = [
        c
        for c in inventory
        if c["stable_version_id"] and (c["content"] or {}).get("status", "active") == "active"
    ]
    real = [a for a in closed if not a["simulation"]]
    verified = {(a["case_id"], a["version_id"]) for a in real if a["verdict"] in {"pass", "fail"}}
    real.sort(key=lambda a: (run_map[a["run_id"]]["created_at"], str(a["run_id"])), reverse=True)
    latest = {}
    for a in real:
        latest.setdefault((a["case_id"], a["version_id"]), a)
    level_rows = {
        level: dict(
            level=level,
            total=0,
            verified=0,
            passed=0,
            failed=0,
            blocked=0,
            inconclusive=0,
            unevaluated=0,
            untested=0,
        )
        for level in ("P0", "P1", "P2", "P3")
    }
    matrix, risks = {}, []
    for c in eligible:
        key = (c["id"], c["stable_version_id"])
        checked = key in verified
        last = latest.get(key)
        outcome = last["verdict"] if last else "untested"
        level = (c["content"] or {}).get("level", "P2")
        row = level_rows[level]
        group_key = (c["app_id"], c["module_id"])
        group = matrix.setdefault(
            group_key,
            dict(
                app_id=c["app_id"],
                module_id=c["module_id"],
                app_name=c["app_name"] or "未归属应用",
                module_name=c["module_name"] or "未分类",
                total=0,
                verified=0,
                passed=0,
                failed=0,
                blocked=0,
                inconclusive=0,
                unevaluated=0,
                untested=0,
            ),
        )
        for target in (row, group):
            target["total"] += 1
            target["verified"] += checked
            target[
                {"pass": "passed", "fail": "failed", "not_evaluated": "unevaluated"}.get(
                    outcome, outcome
                )
            ] += 1
        if level in {"P0", "P1"} and outcome != "pass":
            risks.append(
                dict(
                    case_id=c["id"],
                    name=f"{c['code']} · {c['name']}",
                    level=level,
                    verdict=outcome,
                    run_id=last["run_id"] if last else None,
                    attempt_id=last["id"] if last else None,
                )
            )
    covered = sum(r["verified"] for r in level_rows.values())
    # One most recent settled pass/fail per case in the selected window.
    latest_case = {}
    for a in real:
        latest_case.setdefault(a["case_id"], a)
    comparisons = changes(
        conn, [a for a in latest_case.values() if a["verdict"] in {"pass", "fail"}]
    )
    change_counts = Counter(c["kind"] for c in comparisons)
    # No task/scope edits can change the immutable numerator's version identity.
    return dict(
        settled_cases=len(closed),
        excluded_cases=len(facts) - len(closed),
        evaluated=conclusive,
        pass_rate=rate(passed, conclusive),
        first_pass=first,
        first_pass_rate=rate(first, len(closed)),
        final_pass_rate=rate(passed, len(closed)),
        effective_conclusion_rate=rate(conclusive, len(closed)),
        coverage_total=len(eligible),
        coverage_verified=covered,
        coverage_rate=rate(covered, len(eligible)) if mode != "simulation" else None,
        critical_risk_count=len(risks) if mode != "simulation" else None,
        critical_risks=sorted(risks, key=lambda r: (r["level"], r["name"]))[:50]
        if mode != "simulation"
        else [],
        levels=list(level_rows.values()) if mode != "simulation" else [],
        modules=sorted(matrix.values(), key=lambda r: (r["app_name"], r["module_name"]))
        if mode != "simulation"
        else [],
        causes=dict(causes),
        failure_evidence=dict(evidence),
        failure_evidence_rate=rate(evidence["complete"], len(problem)),
        change_counts=dict(change_counts),
        changes=[c for c in comparisons if c["kind"] != "stable_pass"][:50],
        trend_rates=[
            dict(
                date=d,
                settled=len(items),
                first_pass_rate=rate(sum(a["first_verdict"] == "pass" for a in items), len(items)),
                final_pass_rate=rate(sum(a["verdict"] == "pass" for a in items), len(items)),
            )
            for d, items in _daily(closed, run_map).items()
        ],
    )


def _daily(items, runs):
    from zoneinfo import ZoneInfo

    days = {}
    for item in items:
        day = runs[item["run_id"]]["created_at"].astimezone(ZoneInfo("Asia/Taipei")).date()
        days.setdefault(day, []).append(item)
    return dict(sorted(days.items()))
