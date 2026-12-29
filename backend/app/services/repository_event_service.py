"""Durable authenticated deliveries with background processing and explicit retry."""
from datetime import datetime
import hashlib
import hmac
import logging

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.db.session import SessionLocal
from app.models.devops import DevopsRepository
from app.models.devops_integration import GitDelivery
from app.models.jenkins import JenkinsBinding
from app.services.git_client import check_branch, check_sha
from app.services.repository_access import find_link, record, remote_for, require_link
from app.services.repository_service import _secret, save_commit


logger = logging.getLogger(__name__)


def _extract(payload, event):
    if event in {"pull_request", "pull_request_sync"}:
        number = (payload.get("pull_request") or {}).get("number") or payload.get("number")
        if type(number) is not int or number <= 0:
            raise HTTPException(422, "缺少合并请求编号")
        return {"number": number}
    ref = payload.get("ref") or ""
    if event != "push" or not ref.startswith("refs/heads/"):
        return None
    head = payload.get("after")
    if head and not head.strip("0"):
        return None
    branch = check_branch(ref.removeprefix("refs/heads/"))
    rows = payload.get("commits") or []
    # A new ref with no commits points to existing history, not a new tip to fetch.
    if not rows and payload.get("before") in ("0" * 40, "0" * 64):
        return None
    if not isinstance(rows, list) or len(rows) > 100:
        raise HTTPException(422, "推送包含过多提交，请分批同步")
    commits = []
    for row in rows:
        author = row.get("author") or {}
        commits.append({"id": check_sha(row.get("id") or row.get("sha")), "message": row.get("message"),
                        "timestamp": row.get("timestamp"), "author": {"name": author.get("name"),
                                                                      "email": author.get("email")}})
    return {"branch": branch, "after": check_sha(head) if head else None, "commits": commits}


def _gitlab_payload(payload, header, link, repo):
    source = payload.get("project")
    if (not isinstance(source, dict) or source.get("id") != link.remote_id
            or payload.get("project_id", link.remote_id) != link.remote_id
            or source.get("path_with_namespace") != link.full_name
            or (source.get("web_url") and source["web_url"].rstrip("/") != repo.repository_url.rstrip("/"))):
        raise HTTPException(403, "GitLab 项目身份不匹配")
    kind = payload.get("object_kind")
    if header == "Merge Request Hook" and kind == "merge_request":
        number = (payload.get("object_attributes") or {}).get("iid")
        return "pull_request", _extract({"number": number}, "pull_request")
    if header != "Push Hook" or kind != "push":
        return None, None
    clean = _extract(payload, "push")
    if not clean:
        return "push", None
    count = len(clean["commits"])
    total = payload.get("total_commits_count", count)
    if type(total) is not int or not count <= total <= 100:
        raise HTTPException(422, "推送计数无效或超过 100 个提交，请分批同步")
    before = payload.get("before")
    clean.update(total=total, before=check_sha(before) if before else None)
    # Only store references. The platform credential reads authoritative metadata.
    clean["commits"] = [{"id": item["id"]} for item in clean["commits"]]
    return "push", clean


def _github_payload(payload, event, link, repo):
    source = payload.get("repository")
    if (not isinstance(source, dict) or type(source.get("id")) is not int or source["id"] != link.remote_id
            or source.get("full_name") != link.full_name
            or (source.get("html_url") or "").rstrip("/") != repo.repository_url.rstrip("/")):
        raise HTTPException(403, "GitHub 仓库身份不匹配")
    if event == "pull_request":
        return _extract(payload, event)
    if event != "push" or payload.get("deleted"):
        return None
    clean = _extract(payload, event)
    if not clean:
        return None
    count = len(clean["commits"])
    if payload.get("size", count) != count or (count and clean["after"] not in {c["id"] for c in clean["commits"]}):
        raise HTTPException(422, "GitHub 推送范围不完整，请按分支分批同步")
    # Only keep identifiers in the queue. Read the author, message and parents from GitHub.
    clean["commits"] = [{"id": c["id"]} for c in clean["commits"]]
    return clean


def receive_event(db, rid, payload, raw, signature, event, delivery, tasks, *,
                  gitlab_token=None, gitlab_event=None, gitlab_delivery=None,
                  github_signature=None, github_event=None, github_delivery=None):
    if len(raw) > 4_194_304:
        raise HTTPException(413, "事件过大，请通过仓库管理分批同步")
    link = find_link(db, rid)
    repo = db.get(DevopsRepository, rid) if link else None
    if not repo:
        raise HTTPException(403, "无法验证仓库回调")
    try:
        if repo.provider == "github":
            expected = "sha256=" + hmac.digest(_secret(link).encode(), raw, "sha256").hex()
            if not github_signature or not hmac.compare_digest(expected.encode(), github_signature.encode()):
                raise HTTPException(403, "GitHub Webhook 签名校验失败")
            if not github_event or not github_delivery:
                raise HTTPException(422, "缺少 GitHub 事件类型或投递编号")
            event, delivery = github_event, github_delivery
            clean = _github_payload(payload, event, link, repo)
        elif repo.provider == "gitlab":
            if not gitlab_token or not hmac.compare_digest(_secret(link).encode(), gitlab_token.encode()):
                raise HTTPException(403, "GitLab Webhook 密钥验证失败")
            event, clean = _gitlab_payload(payload, gitlab_event, link, repo)
            delivery = gitlab_delivery
        else:
            if not signature or not hmac.compare_digest(
                    hmac.digest(_secret(link).encode(), raw, "sha256").hex().encode(), signature.encode()):
                raise HTTPException(403, "Gitea Webhook 签名校验失败")
            source = payload.get("repository") or {}
            if (not isinstance(source, dict) or str(source.get("id")) != str(link.remote_id)
                    or source.get("full_name") != link.full_name):
                raise HTTPException(403, "Gitea 仓库身份不匹配")
            clean = _extract(payload, event)
    except (AttributeError, TypeError):
        raise HTTPException(422, "Git 事件格式异常") from None
    require_link(db, rid, None)
    if not clean:
        return {"accepted": 0}
    key = hashlib.sha256(delivery.encode() if delivery else raw).hexdigest()
    row = db.query(GitDelivery).filter_by(repository_id=rid, delivery_key=key).first()
    if row:
        return {"event_id": row.id, "accepted": row.accepted, "duplicate": True}
    row = GitDelivery(repository_id=rid, delivery_key=key, event=event, payload=clean)
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        duplicate = db.query(GitDelivery).filter_by(repository_id=rid, delivery_key=key).one_or_none()
        if not duplicate:
            raise
        return {"event_id": duplicate.id, "accepted": duplicate.accepted, "duplicate": True}
    tasks.add_task(process_event, row.id)
    return {"event_id": row.id, "accepted": len(clean.get("commits", [])) or 1, "status": "pending"}


def _apply(db, row):
    link = require_link(db, row.repository_id, None, lock=True)
    link.last_event_at = datetime.now()
    client = remote_for(db, link)
    data = row.payload
    if row.event != "push":
        from app.services.pull_service import receive_pull
        receive_pull(db, link, client, data)
        return 1
    branch, head = data["branch"], data["after"]
    jobs = {r.job_id for r in db.query(JenkinsBinding.job_id).filter_by(project_id=link.project_id, trigger_mode="push")}
    commits = (client.push_commits(link.full_name, data) if client.provider in {"gitlab", "github"}
               else list(data["commits"]))
    if head and not any((c.get("id") or c.get("sha")) == head for c in commits):
        tip = client.commit(link.full_name, head)
        if tip.get("sha") != head:
            raise HTTPException(409, "无法核对分支最新提交")
        commits.append(tip)
    return sum(save_commit(db, client, link, item, branch, jobs=jobs) is not None for item in commits)


def process_event(event_id):
    with SessionLocal() as db:
        row = db.query(GitDelivery).filter_by(id=event_id, status="pending").with_for_update().first()
        if not row:
            return
        try:
            # Keep the receipt locked while applying the entire event. A restart leaves it pending.
            with db.begin_nested():
                row.accepted = _apply(db, row)
                row.status, row.last_error, row.payload = "success", None, None
                db.flush()
        except HTTPException as exc:
            row.status, row.last_error = "failed", str(exc.detail)[:500]
        except Exception:
            logger.error("Repository event %s could not be applied", event_id)
            row.status, row.last_error = "failed", "无法处理远端数据，请核对仓库和事件后重试"
        db.commit()


def recover_events():
    with SessionLocal() as db:
        ids = [r.id for r in db.query(GitDelivery.id).filter_by(status="pending").order_by(GitDelivery.id).limit(20)]
    for event_id in ids:
        process_event(event_id)


def events(db, actor, rid):
    require_link(db, rid, actor, active=False)
    rows = db.query(GitDelivery).filter_by(repository_id=rid).order_by(GitDelivery.id.desc()).limit(100)
    return [{"id": row.id, "event": row.event, "status": row.status, "accepted": row.accepted,
             "last_error": row.last_error, "create_time": row.create_time} for row in rows]


def retry_event(db, actor, rid, event_id, tasks):
    link = require_link(db, rid, actor, manage=True)
    row = db.query(GitDelivery).filter_by(id=event_id, repository_id=rid).with_for_update().first()
    if not row or row.status != "failed" or not row.payload:
        raise HTTPException(409, "只能重试当前仓库的失败事件")
    row.status, row.last_error = "pending", None
    record(db, link.project_id, rid, actor, "repository.retry", event_id=event_id)
    db.commit()
    tasks.add_task(process_event, event_id)
    return {"status": "pending"}
