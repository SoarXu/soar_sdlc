"""Batch-level history derived from existing automation tasks, including old executions."""
from collections import Counter, defaultdict

from fastapi import HTTPException
from sqlalchemy import and_, case, func, or_

from app.models.project import Project
from app.models.test_case import TestCase
from app.models.test_run import TestRun, TestRunCase
from app.models.user import User
from app.services.agent_tasks import ACTIVE, Node, Task
from app.services.project_permission_service import executable_test_project_ids

REVIEWABLE = ("passed", "review", "blocked")
FINISHED = (*REVIEWABLE, "cancelled")
DEPLOYMENT = Task.report["deployment"].as_integer()
LIBRARY = func.coalesce(Task.report["library"].as_integer(), 0)
RUN_NAME = func.coalesce(Task.report["run_name"].as_string(), TestRun.name)


def case_preferences(db, pids, actor_id, *, case_id=None, run_id=None, case_ids=None):
    """A temporary override or a regression must never replace a user's saved choice."""
    if not case_id and not run_id and not case_ids:
        return []
    latest = db.query(func.max(Task.id)).filter(
        Task.project_id.in_(pids), Task.actor_id == actor_id, DEPLOYMENT.is_(None),
        func.coalesce(Task.report["remember"].as_integer(), 1) == 1,
    )
    if case_ids:
        latest = latest.join(TestCase, and_(Task.case_id == TestCase.id, Task.project_id == TestCase.project_id))
        latest = latest.filter(Task.case_id.in_(case_ids))
    elif case_id:
        latest = latest.filter(Task.case_id == case_id)
    else:
        members = db.query(TestRunCase.test_case_id).join(TestRun, TestRun.id == TestRunCase.test_run_id).filter(
            TestRun.id == run_id, TestRun.project_id.in_(pids), TestRun.deleted == 0)
        latest = latest.filter(Task.case_id.in_(members))
    rows = db.query(Task.case_id, Task.node_id, Task.report["account_id"].as_integer().label("account_id")).filter(
        Task.id.in_(latest.group_by(Task.case_id)))
    if case_ids:
        rows = rows.add_columns(Task.project_id)
    return [dict(r._mapping) for r in rows]


def _count(condition):
    return func.sum(case((condition, 1), else_=0))


def _status_filter(status):
    total = func.count(Task.id)
    queued = _count(Task.state == "queued")
    active = _count(Task.state.in_(ACTIVE))
    cancelled = _count(Task.state == "cancelled")
    return {
        "queued": queued == total,
        "running": (active > 0) & (queued < total),
        "finished": (active == 0) & (cancelled < total),
        "cancelled": cancelled == total,
        "pending": _count(Task.state.in_(REVIEWABLE) & Task.decision.is_(None)) > 0,
        "issues": _count(Task.state.in_(("review", "blocked")) | Task.decision.in_(("failed", "blocked"))) > 0,
    }[status]


def batch_page(db, actor, project_id, run_id, case_id, status, source, keyword, page, page_size):
    allowed = executable_test_project_ids(db, actor)
    groups = db.query(Task.batch).filter(Task.project_id.in_(allowed)).group_by(Task.batch)
    # A project filter selects matching batches. Aggregate all cases the actor is allowed to see.
    if project_id is not None or case_id is not None:
        match = Task.project_id == project_id if project_id is not None else Task.case_id == case_id
        if project_id is not None and case_id is not None:
            match = match & (Task.case_id == case_id)
        groups = groups.having(_count(match) > 0)
    if run_id is not None:
        groups = groups.filter(Task.run_id == run_id)
    if source:
        groups = groups.filter({
            "deployment": DEPLOYMENT.isnot(None),
            "run": Task.run_id.isnot(None) & DEPLOYMENT.is_(None),
            "case": Task.run_id.is_(None) & DEPLOYMENT.is_(None) & (LIBRARY == 0),
            "library": LIBRARY == 1,
        }[source])
    if keyword or status == "pending":
        groups = groups.outerjoin(TestRun, and_(TestRun.id == Task.run_id, TestRun.project_id == Task.project_id))
    if status == "pending":
        groups = groups.filter(Task.run_id.is_(None) | ((TestRun.deleted == 0) & (TestRun.status != "finished")))
    if status:
        groups = groups.having(_status_filter(status))
    if keyword:
        match = or_(*(field.contains(keyword, autoescape=True) for field in (Task.title, RUN_NAME, Task.batch)))
        groups = groups.having(_count(match) > 0)
    # Page batch keys first. A matching case must not shrink or split the displayed batch.
    total = groups.count()
    keys = [r.batch for r in groups.order_by(func.max(Task.id).desc()).offset((page - 1) * page_size).limit(page_size)]
    rows = defaultdict(list)
    if keys:
        for row in _rows(db, allowed, keys, detail=False):
            rows[row.batch].append(row)
    return dict(total=total, items=[_describe(rows[key]) for key in keys if rows[key]])


def batch_detail(db, actor, batch):
    rows = _rows(db, executable_test_project_ids(db, actor), [batch], detail=True)
    if not rows:
        raise HTTPException(404, "执行任务不存在或无权查看")
    return {**_describe(rows), "tasks": [_task(row, actor) for row in rows]}


def _rows(db, allowed, keys, detail):
    # Never transfer screenshots or previous attempts with batch rows.
    fields = [
        Task.id, Task.batch, Task.project_id, Project.name.label("project_name"),
        Task.actor_id, User.full_name.label("actor_name"), Task.run_id, RUN_NAME.label("run_name"),
        TestRun.status.label("run_status"), TestRun.deleted.label("run_deleted"), Task.title,
        Task.case_id, Task.state, Task.decision, Task.created, Task.progress, Task.node_id,
        func.coalesce(Task.report["node_name"].as_string(), Node.name).label("node_name"),
        DEPLOYMENT.label("deployment"), LIBRARY.label("library"),
    ]
    if detail:
        fields.extend([Task.mode, Task.report["account_id"].as_integer().label("account_id"),
                       Task.prompt, Task.report["steps"].label("steps"),
                       (func.length(Task.report["image"].as_string()) > 0).label("has_image")])
        fields.extend(Task.report[key].as_string().label(key) for key in
                      ("account_name", "message", "diagnosis", "note"))
    return (db.query(*fields).select_from(Task)
            .join(Project, Project.id == Task.project_id)
            .outerjoin(TestRun, and_(TestRun.id == Task.run_id, TestRun.project_id == Task.project_id))
            .outerjoin(User, User.id == Task.actor_id)
            .outerjoin(Node, and_(Node.id == Task.node_id, Node.project_id == Task.project_id))
            .filter(Task.project_id.in_(allowed), Task.batch.in_(keys)).order_by(Task.id).all())


def _task(row, actor):
    # Use the expectation sent at execution time, even if the library case has since changed.
    _, marker, expected = (row.prompt or "").rpartition("\n预期结果：")
    last = row.steps[-1] if isinstance(row.steps, list) and row.steps and isinstance(row.steps[-1], dict) else {}
    actual = last.get("actual") or row.message
    if row.state == "blocked" and row.message:
        actual = row.message
    reason = None
    if row.decision in ("failed", "blocked") or row.state in ("review", "blocked"):
        reason = next((text.strip() for text in (row.note, row.diagnosis, row.message)
                       if text and text.strip()), "请核对执行步骤和页面截图")
    return dict(id=row.id, case_id=row.case_id, title=row.title, run_id=row.run_id, mode=row.mode,
                project_id=row.project_id, project_name=row.project_name,
                node_id=row.node_id, node_name=row.node_name, account_id=row.account_id,
                account_name=row.account_name, state=row.state, progress=row.progress, decision=row.decision,
                expected=((marker and expected.strip()) or last.get("expected") or "")[:2000],
                actual=(actual or "")[:2000], has_image=bool(row.has_image),
                reason=reason, can_cancel=row.state in ACTIVE and (actor.is_system_admin or actor.id == row.actor_id))


def _describe(rows):
    first = rows[0]
    total = len(rows)
    counts = Counter(r.state for r in rows)
    decisions = Counter(r.decision for r in rows)
    confirmed = total - decisions[None]
    unconfirmed = sum(counts[k] for k in REVIEWABLE) - confirmed
    run_closed = bool(first.run_id and (first.run_deleted or first.run_status in (None, "finished")))
    completed = total - counts["queued"] - counts["running"]
    progress = (completed * 100 + sum(r.progress or 0 for r in rows if r.state == "running")) // total
    if completed < total:
        state = "queued" if counts["queued"] == total else "running"
    else:
        state = "cancelled" if counts["cancelled"] == total else "finished"
    source = "deployment" if first.deployment else "run" if first.run_id else "case"
    title = (first.run_name or f"测试单 #{first.run_id}") if first.run_id else first.title
    projects = {r.project_id: r.project_name for r in rows}
    if first.library:
        source = "library"
        title = f"{first.title} 等 {total} 条用例" if total > 1 else first.title
    environments = {r.node_id: r.node_name or f"环境 #{r.node_id}" for r in rows}
    summary = None
    if completed == total:
        labels = {"passed": "AI 通过", "review": "需复核", "blocked": "执行阻塞", "cancelled": "已取消"}
        parts = [f"{label} {counts[key]} 条" for key, label in labels.items() if counts[key]]
        summary = f"本次共 {total} 条用例，涉及 {len(environments)} 个环境。" + "，".join(parts) + "。"
        if confirmed:
            summary += f"已人工确认 {confirmed} 条，通过 {decisions['passed']} 条，失败 {decisions['failed']} 条，阻塞 {decisions['blocked']} 条。"
        if unconfirmed:
            summary += (f"{unconfirmed} 条未确认，测试单已结束或不可用，报告仅供查看。" if run_closed else
                        f"还有 {unconfirmed} 条未确认，可在用例明细中核对并统一提交。")
    return dict(batch=first.batch, project_id=first.project_id if len(projects) == 1 else None,
                project_name="、".join(projects.values()), project_count=len(projects),
                title=title, run_id=first.run_id, case_id=first.case_id if source == "case" else None,
                run_closed=run_closed, progress=progress,
                actor_name=first.actor_name or f"用户 #{first.actor_id}", source=source, deployment=first.deployment,
                created=first.created, environments=list(environments.values()), state=state, total=total,
                completed=completed, pending=0 if run_closed else unconfirmed, summary=summary,
                counts={k: counts[k] for k in (*ACTIVE, *FINISHED)},
                decisions={k: decisions[k] for k in ("passed", "failed", "blocked")})
