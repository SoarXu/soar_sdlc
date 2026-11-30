from uuid import uuid4

import pytest

from app.db.session import SessionLocal
from app.models.project_member import ProjectMember
from app.models.project import Project
from app.models.assignee_rule_config import AssigneeRuleConfig
from app.models.role import Role
from app.models.test_run import TestRun as RunModel
from app.models.user import User
from app.services import test_run_service


def _post(client, path, payload):
    response = client.post(path, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _project(client):
    return _post(client, '/api/v1/projects', {'name': f'Run-owner-{uuid4().hex[:8]}'})['id']


def _user(project_id=None, *, active=True, deleted=0):
    with SessionLocal() as db:
        user = User(username=f'run-owner-{uuid4().hex[:12]}', full_name='Run owner',
                    password_hash='unused', is_active=active, deleted=deleted)
        db.add(user)
        db.flush()
        user_id = user.id
        if project_id is not None:
            _add_member(db, project_id, user_id)
        db.commit()
        return user_id


def _add_member(db, project_id, user_id):
    role_id = db.query(Role.id).filter(Role.enabled.is_(True)).first()[0]
    db.add(ProjectMember(project_id=project_id, user_id=user_id, role_id=role_id))


@pytest.mark.parametrize('operation', ['create', 'update'])
@pytest.mark.parametrize('membership', ['member', 'outsider', 'other_project', 'inactive', 'deleted', 'unassigned'])
def test_new_test_run_owner_must_be_an_active_project_member(client, operation, membership):
    project_id = _project(client)
    run = _post(client, '/api/v1/test-runs', {'project_id': project_id, 'name': 'Before'})
    member_project = project_id if membership in {'member', 'inactive', 'deleted'} else None
    if membership == 'other_project':
        member_project = _project(client)
    owner_id = _user(member_project, active=membership != 'inactive', deleted=int(membership == 'deleted'))
    payload = {'project_id': project_id, 'name': 'After',
               'test_owner_id': None if membership == 'unassigned' else owner_id}
    response = client.post('/api/v1/test-runs', json=payload) if operation == 'create' else client.patch(
        f"/api/v1/test-runs/{run['id']}", json=payload)
    if membership in {'member', 'unassigned'}:
        assert response.status_code == 200, response.text
        assert response.json()['test_owner_id'] == (owner_id if membership == 'member' else None)
    else:
        assert response.status_code == 422, response.text
        assert response.json()['detail']['code'] == 'TEST_RUN_OWNER_NOT_PROJECT_MEMBER'
        with SessionLocal() as db:
            assert db.get(RunModel, run['id']).name == 'Before'
            assert not db.query(RunModel.id).filter(RunModel.project_id == project_id, RunModel.name == 'After').first()


@pytest.mark.parametrize('membership', ['member', 'outsider', 'other_project', 'inactive', 'deleted', 'missing', 'unassigned'])
def test_default_test_run_owner_is_used_only_when_an_active_project_member(client, monkeypatch, membership):
    project_id = _project(client)
    member_project = project_id if membership in {'member', 'inactive', 'deleted'} else None
    if membership == 'other_project':
        member_project = _project(client)
    owner_id = _user(member_project, active=membership != 'inactive', deleted=int(membership == 'deleted'))
    if membership == 'missing':
        with SessionLocal() as db:
            db.delete(db.get(User, owner_id))
            db.commit()
    monkeypatch.setattr(test_run_service, 'default_test_run_owner_id', lambda *_: None if membership == 'unassigned' else owner_id)
    run = _post(client, '/api/v1/test-runs', {'project_id': project_id, 'name': 'Configured owner'})
    assert run['test_owner_id'] == (owner_id if membership == 'member' else None)


def test_test_run_owner_still_follows_the_projects_configured_default_role(client):
    project_id = _project(client)
    owner_id = _user(project_id)
    with SessionLocal() as db:
        member = db.query(ProjectMember).filter_by(project_id=project_id, user_id=owner_id).one()
        config = AssigneeRuleConfig(name=f'Owner-rule-{uuid4().hex[:8]}',
                                    test_run_owner_role_ids=[member.role_id], enabled=True)
        db.add(config)
        db.flush()
        db.get(Project, project_id).assignee_rule_config_id = config.id
        db.commit()
    run = _post(client, '/api/v1/test-runs', {'project_id': project_id, 'name': 'Real configured default'})
    assert run['test_owner_id'] == owner_id


@pytest.mark.parametrize('include_owner', [False, True])
def test_unchanged_historical_owner_does_not_block_other_edits(client, include_owner):
    project_id = _project(client)
    owner_id = _user()
    with SessionLocal() as db:
        run = RunModel(project_id=project_id, name='Legacy run', test_owner_id=owner_id)
        db.add(run)
        db.commit()
        run_id = run.id
    payload = {'name': 'Updated legacy run', 'project_id': project_id}
    if include_owner:
        payload['test_owner_id'] = owner_id
    response = client.patch(f'/api/v1/test-runs/{run_id}', json=payload)
    assert response.status_code == 200, response.text
    assert response.json()['test_owner_id'] == owner_id


@pytest.mark.parametrize('selection', ['old_owner', 'omitted', 'new_owner', 'shared_owner', 'clear'])
def test_changing_run_project_revalidates_the_resulting_owner(client, selection):
    source_id, target_id = _project(client), _project(client)
    owner_id = _user(source_id)
    run = _post(client, '/api/v1/test-runs', {'project_id': source_id, 'name': 'Move run', 'test_owner_id': owner_id})
    payload = {'project_id': target_id}
    if selection == 'old_owner':
        payload['test_owner_id'] = owner_id
    elif selection == 'new_owner':
        payload['test_owner_id'] = _user(target_id)
    elif selection == 'shared_owner':
        with SessionLocal() as db:
            _add_member(db, target_id, owner_id)
            db.commit()
        payload['test_owner_id'] = owner_id
    elif selection == 'clear':
        payload['test_owner_id'] = None
    response = client.patch(f"/api/v1/test-runs/{run['id']}", json=payload)
    if selection in {'old_owner', 'omitted'}:
        assert response.status_code == 422, response.text
        assert response.json()['detail']['code'] == 'TEST_RUN_OWNER_NOT_PROJECT_MEMBER'
        with SessionLocal() as db:
            assert db.get(RunModel, run['id']).project_id == source_id
    else:
        assert response.status_code == 200, response.text
        assert response.json()['test_owner_id'] == payload['test_owner_id']
