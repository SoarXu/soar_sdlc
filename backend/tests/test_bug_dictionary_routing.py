from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from app.db.session import SessionLocal
from app.models.workflow_definition import WorkflowDefinition, WorkflowState, WorkflowTransition
from app.services import workflow_runtime_service as runtime
from app.views.workflow_runtime_view import WorkflowTransitionActionRead, WorkflowTransitionBatchRequest


def _routing_graph():
    with SessionLocal() as db:
        definition = WorkflowDefinition(name="Review routing regression", object_type="bug")
        db.add(definition)
        db.flush()
        states = {}
        for name, role in [("Repair", "active_work"), ("Verify", None), ("Review", None), ("Done", None)]:
            state = WorkflowState(definition_id=definition.id, status_name=name, state_role=role)
            db.add(state)
            db.flush()
            states[name] = state.id
        for key, source, target in [("submit_verification", "Repair", "Verify"), ("verification_passed", "Verify", "Done")]:
            db.add(WorkflowTransition(definition_id=definition.id, action_key=key, action_name=key,
                                      from_state_id=states[source], to_state_id=states[target]))
        db.commit()
        return definition.id, states


@pytest.mark.parametrize("submit_mode", ["disabled", "removed", "from_review"])
def test_bug_dictionary_repair_target_survives_review_workflow_changes(client, submit_mode):
    definition_id, states = _routing_graph()
    with SessionLocal() as db:
        submit = db.query(WorkflowTransition).filter_by(definition_id=definition_id, action_key="submit_verification").one()
        if submit_mode == "disabled":
            submit.enabled = False
        elif submit_mode == "removed":
            db.delete(submit)
        else:
            submit.from_state_id = states["Review"]
        db.commit()
        targets = runtime._bug_dictionary_target_state_ids(db, definition_id)
        assert targets == {True: states["Repair"], False: states["Verify"]}


@pytest.mark.parametrize("invalid_target", ["disabled", "ambiguous", "missing"])
def test_bug_dictionary_rejects_invalid_verification_targets(client, invalid_target):
    definition_id, states = _routing_graph()
    with SessionLocal() as db:
        if invalid_target == "disabled":
            db.get(WorkflowState, states["Verify"]).enabled = False
        elif invalid_target == "missing":
            db.query(WorkflowTransition).filter_by(definition_id=definition_id, action_key="verification_passed").delete()
        else:
            db.add(WorkflowTransition(definition_id=definition_id, action_key="verification_passed", action_name="Alternate verification",
                                      from_state_id=states["Review"], to_state_id=states["Done"]))
        db.commit()
        with pytest.raises(HTTPException) as raised:
            runtime._bug_dictionary_target_state_ids(db, definition_id)
        assert raised.value.status_code == 409


def test_bug_dictionary_ignores_disabled_verification_actions_from_old_states(client):
    definition_id, states = _routing_graph()
    with SessionLocal() as db:
        db.add(WorkflowTransition(definition_id=definition_id, action_key="verification_passed", action_name="Old verification",
                                  from_state_id=states["Review"], to_state_id=states["Done"], enabled=False))
        db.commit()
        assert runtime._bug_dictionary_target_state_ids(db, definition_id) == {True: states["Repair"], False: states["Verify"]}


@pytest.mark.parametrize("failure_status", [404, 409])
def test_batch_transitions_preserves_healthy_items_when_one_item_is_invalid(monkeypatch, failure_status):
    monkeypatch.setattr(runtime, "ensure_default_workflow_templates", lambda db: None)
    action = WorkflowTransitionActionRead(transition_id=4, action_key="submit_review", action_name="提交评审", from_state_id=1, to_state_id=2)

    def available(db, object_type, object_id, actor, **kwargs):
        if object_id == 11:
            raise HTTPException(status_code=failure_status, detail={"code": "INVALID_WORKFLOW", "message": "工作流配置异常"})
        return [action]

    monkeypatch.setattr(runtime, "list_available_transitions", available)
    result = runtime.batch_available_transitions(object(), WorkflowTransitionBatchRequest(items=[
        {"object_type": "bug", "id": 11}, {"object_type": "bug", "id": 12},
    ]), SimpleNamespace(id=7))
    assert [item.id for item in result.items] == [11, 12]
    assert result.items[0].transitions == []
    assert result.items[0].error["code"] == "INVALID_WORKFLOW"
    assert result.items[1].transitions == [action]
    assert result.items[1].error is None


@pytest.mark.parametrize("error", [HTTPException(status_code=403, detail="Forbidden"), RuntimeError("Unexpected failure")])
def test_batch_transitions_does_not_hide_auth_or_unexpected_errors(monkeypatch, error):
    monkeypatch.setattr(runtime, "ensure_default_workflow_templates", lambda db: None)

    def available(*args, **kwargs):
        raise error

    monkeypatch.setattr(runtime, "list_available_transitions", available)
    with pytest.raises(type(error)) as raised:
        runtime.batch_available_transitions(object(), WorkflowTransitionBatchRequest(items=[{"object_type": "bug", "id": 11}]), None)
    assert raised.value is error
