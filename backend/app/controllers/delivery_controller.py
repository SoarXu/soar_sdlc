from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.auth_dependencies import get_current_user, require_system_admin
from app.db.session import get_db
from app.services import delivery_service as service
from app.services.delivery_query_service import overview
from app.views.delivery_view import (
    DeployRequest, EnvironmentCreate, EnvironmentToggle, ReleaseCreate, ReleaseDecision, RollbackRequest,
    TestEvidence, ReconcileRequest,
)


router = APIRouter()


@router.get("/delivery/{project_id}")
def project_delivery(project_id: int, page: int = Query(1, ge=1), object_type: str | None = None,
                     object_id: int | None = None, keyword: str | None = Query(None, max_length=150),
                     iteration_id: int | None = Query(None, ge=0), component_id: int | None = Query(None, gt=0),
                     pull_number: int | None = Query(None, gt=0),
                     db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return overview(db, actor, project_id, page, object_type, object_id, keyword,
                    iteration_id, component_id, pull_number)


@router.post("/environments", status_code=201)
def create_environment(data: EnvironmentCreate, db: Session = Depends(get_db), actor=Depends(require_system_admin)):
    return service.create_environment(db, actor, data)


@router.patch("/environments/{env_id}")
def update_environment(env_id: int, data: EnvironmentToggle, db: Session = Depends(get_db),
                       actor=Depends(require_system_admin)):
    return service.toggle_environment(db, actor, env_id, data.enabled)


@router.post("/releases", status_code=201)
def create_version(data: ReleaseCreate, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.create_release(db, actor, data)


@router.post("/releases/{rid}/evidence")
def evidence(rid: int, data: TestEvidence, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.confirm_tests(db, actor, rid, data.test_run_id)


@router.post("/releases/{rid}/submit")
def submit(rid: int, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.approval(db, actor, rid)


@router.post("/releases/{rid}/decision")
def decision(rid: int, data: ReleaseDecision, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.approval(db, actor, rid, data)


@router.post("/releases/{rid}/deploy", status_code=202)
def deploy(rid: int, data: DeployRequest, db: Session = Depends(get_db), actor=Depends(get_current_user)):
    return service.enqueue(db, actor, rid, data.environment_id)


@router.post("/deployments/{deployment_id}/rollback", status_code=202)
def rollback(deployment_id: int, data: RollbackRequest, db: Session = Depends(get_db),
             actor=Depends(get_current_user)):
    return service.rollback(db, actor, deployment_id, data.reason)


@router.post("/deployments/{deployment_id}/reconcile")
def reconcile(deployment_id: int, data: ReconcileRequest, db: Session = Depends(get_db),
              actor=Depends(require_system_admin)):
    return service.reconcile(db, actor, deployment_id, data)
