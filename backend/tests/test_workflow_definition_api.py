from copy import deepcopy
from datetime import datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.db.session import SessionLocal
from app.models.role import Role
from app.models.status_operation import StatusOperationLog
from app.models.workflow_definition import WorkflowState, WorkflowTransition
from app.services import workflow_definition_service


@pytest.fixture(autouse=True)
def _real_iteration_defaults(client: TestClient):
    client.enable_real_iteration_defaults()


def _create_config(client: TestClient, *, clear_initial_definitions: bool = True) -> int:
    response = client.post(
        "/api/v1/assignee-rule-configs",
        json={
            "name": f"Designer Config {uuid4().hex[:8]}",
        },
    )
    assert response.status_code == 201
    config_id = response.json()["id"]
    if clear_initial_definitions:
        definitions = client.get(
            f"/api/v1/workflow-definitions?scope_type=assignee_rule_config&scope_id={config_id}"
        ).json()
        for definition in definitions:
            disabled = client.delete(f"/api/v1/workflow-definitions/{definition['id']}")
            assert disabled.status_code == 204, disabled.text
    return config_id


def _role_id(role_name: str) -> int:
    with SessionLocal() as db:
        role_id = db.query(Role.id).filter(Role.role_name == role_name, Role.enabled.is_(True)).scalar()
    assert role_id is not None, f"Missing enabled role: {role_name}"
    return int(role_id)


def test_create_and_list_workflow_definition(client: TestClient):
    config_id = _create_config(client)

    created = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": "Bug visual workflow",
            "object_type": "bug",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
            "enabled": False,
        },
    )

    assert created.status_code == 201
    data = created.json()
    assert data["name"] == "Bug visual workflow"
    assert data["object_type"] == "bug"
    assert data["scope_id"] == config_id

    listed = client.get(f"/api/v1/workflow-definitions?object_type=bug&scope_id={config_id}")
    assert listed.status_code == 200
    assert data["id"] in {item["id"] for item in listed.json()}


@pytest.mark.parametrize(
    "legacy_roles,expected_roles",
    [
        ("reporter", "project_member"),
        ("project_member,reporter", "project_member"),
        ("current_handler,reporter", "current_handler,project_member"),
    ],
)
def test_save_bug_graph_migrates_stale_reporter_permissions(
    client: TestClient, legacy_roles: str, expected_roles: str,
):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Legacy bug permissions {uuid4().hex[:8]}",
            "object_type": "bug",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    url = f"/api/v1/workflow-definitions/{definition['id']}/graph"
    response = client.put(url, json={
        "initial_state_id": -1,
        "states": [{"id": -1, "status_name": "待处理", "category": "start"}],
        "transitions": [{
            "action_name": "评论", "from_state_id": -1, "to_state_id": -1,
            "allowed_roles": legacy_roles,
        }],
    })
    assert response.status_code == 200, response.text
    assert response.json()["transitions"][0]["allowed_roles"] == expected_roles
    persisted = client.get(f"/api/v1/workflow-definitions/{definition['id']}")
    assert persisted.status_code == 200, persisted.text
    assert persisted.json()["transitions"][0]["allowed_roles"] == expected_roles


def test_assignee_rule_scheme_rejects_duplicate_enabled_object_workflows(client: TestClient):
    config_id = _create_config(client, clear_initial_definitions=False)
    payload = {
        "name": f"Duplicate Bug workflow {uuid4().hex[:8]}",
        "object_type": "bug",
        "scope_type": "assignee_rule_config",
        "scope_id": config_id,
    }

    rejected_create = client.post("/api/v1/workflow-definitions", json=payload)

    assert rejected_create.status_code == 409
    assert "工作流方案" in rejected_create.json()["detail"]["message"]
    assert "缺陷" in rejected_create.json()["detail"]["message"]

    draft = client.post("/api/v1/workflow-definitions", json={**payload, "enabled": False})
    assert draft.status_code == 201, draft.text

    rejected_enable = client.patch(
        f"/api/v1/workflow-definitions/{draft.json()['id']}",
        json={"enabled": True},
    )

    assert rejected_enable.status_code == 409
    assert "工作流方案" in rejected_enable.json()["detail"]["message"]
    assert "缺陷" in rejected_enable.json()["detail"]["message"]


def test_graph_save_generates_private_identity_and_protects_persisted_transition(client: TestClient):
    config_id = _create_config(client)
    created_definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Protected transition workflow {uuid4().hex[:8]}",
            "object_type": "requirement",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    )
    assert created_definition.status_code == 201, created_definition.text
    definition = created_definition.json()
    payload = {
        "initial_state_id": -1,
        "states": [
            {"id": -1, "status_name": "待处理", "category": "start"},
            {"id": -2, "status_name": "处理中", "category": "normal"},
        ],
        "transitions": [
            {
                "action_name": "开始处理",
                "from_state_id": -1,
                "to_state_id": -2,
                "ui_config": {"list_display": "primary"},
                "sort_order": 10,
            }
        ],
    }

    saved = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=payload)

    assert saved.status_code == 200, saved.text
    assert "action_key" not in saved.json()["transitions"][0]
    protected_payload = {
        "initial_state_id": saved.json()["definition"]["initial_state_id"],
        "states": saved.json()["states"],
        "transitions": [],
    }
    rejected = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=protected_payload)
    assert rejected.status_code == 422
    assert rejected.json()["detail"]["message"]


def test_graph_save_synchronizes_transition_availability_with_state_enablement(client: TestClient):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"State availability workflow {uuid4().hex[:8]}",
            "object_type": "requirement",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    created = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [
                {"id": -1, "status_name": "开始", "category": "start"},
                {"id": -2, "status_name": "处理中", "category": "normal"},
                {"id": -3, "status_name": "待确认", "category": "normal"},
            ],
            "transitions": [
                {"action_name": "进入处理", "from_state_id": -1, "to_state_id": -2},
                {"action_name": "提交确认", "from_state_id": -2, "to_state_id": -3},
                {
                    "action_name": "手工停用",
                    "from_state_id": -1,
                    "to_state_id": -3,
                    "enabled": False,
                },
            ],
        },
    )
    assert created.status_code == 200, created.text

    def save(graph: dict) -> dict:
        payload = {
            "initial_state_id": graph["definition"]["initial_state_id"],
            "states": [
                {key: value for key, value in state.items() if key != "definition_id"}
                for state in graph["states"]
            ],
            "transitions": [
                {key: value for key, value in transition.items() if key != "definition_id"}
                for transition in graph["transitions"]
            ],
        }
        response = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    graph = created.json()
    state_by_name = {item["status_name"]: item for item in graph["states"]}
    state_by_name["处理中"]["enabled"] = False
    graph["transitions"].append(
        {
            "action_name": "新增受限流转",
            "from_state_id": state_by_name["开始"]["id"],
            "to_state_id": state_by_name["处理中"]["id"],
            "enabled": True,
        }
    )
    disabled = save(graph)
    disabled_by_name = {item["action_name"]: item for item in disabled["transitions"]}
    assert disabled_by_name["进入处理"]["enabled"] is False
    assert disabled_by_name["进入处理"]["auto_disabled_by_state"] is True
    assert disabled_by_name["提交确认"]["enabled"] is False
    assert disabled_by_name["提交确认"]["auto_disabled_by_state"] is True
    assert disabled_by_name["新增受限流转"]["enabled"] is False
    assert disabled_by_name["新增受限流转"]["auto_disabled_by_state"] is True
    assert disabled_by_name["手工停用"]["enabled"] is False
    assert disabled_by_name["手工停用"]["auto_disabled_by_state"] is False

    with SessionLocal() as db:
        persisted = {
            item.action_name: item
            for item in db.query(WorkflowTransition)
            .filter(WorkflowTransition.definition_id == definition["id"])
            .all()
        }
        assert persisted["进入处理"].auto_disabled_by_state is True
        assert persisted["手工停用"].auto_disabled_by_state is False

    state_by_name = {item["status_name"]: item for item in disabled["states"]}
    state_by_name["处理中"]["enabled"] = True
    state_by_name["待确认"]["enabled"] = False
    for transition in disabled["transitions"]:
        if transition["action_name"] == "提交确认":
            transition.pop("auto_disabled_by_state")
    one_endpoint_restored = save(disabled)
    one_endpoint_by_name = {item["action_name"]: item for item in one_endpoint_restored["transitions"]}
    assert one_endpoint_by_name["进入处理"]["enabled"] is True
    assert one_endpoint_by_name["进入处理"]["auto_disabled_by_state"] is False
    assert one_endpoint_by_name["提交确认"]["enabled"] is False
    assert one_endpoint_by_name["提交确认"]["auto_disabled_by_state"] is True
    assert one_endpoint_by_name["手工停用"]["enabled"] is False
    assert one_endpoint_by_name["手工停用"]["auto_disabled_by_state"] is False

    state_by_name = {item["status_name"]: item for item in one_endpoint_restored["states"]}
    state_by_name["待确认"]["enabled"] = True
    for transition in one_endpoint_restored["transitions"]:
        if transition["action_name"] == "提交确认":
            transition.pop("auto_disabled_by_state")
    restored = save(one_endpoint_restored)
    restored_by_name = {item["action_name"]: item for item in restored["transitions"]}
    assert restored_by_name["提交确认"]["enabled"] is True
    assert restored_by_name["提交确认"]["auto_disabled_by_state"] is False
    assert restored_by_name["手工停用"]["enabled"] is False
    assert restored_by_name["手工停用"]["auto_disabled_by_state"] is False

    with SessionLocal() as db:
        persisted = {
            item.action_name: item
            for item in db.query(WorkflowTransition)
            .filter(WorkflowTransition.definition_id == definition["id"])
            .all()
        }
        assert persisted["提交确认"].enabled is True
        assert persisted["提交确认"].auto_disabled_by_state is False
        assert persisted["手工停用"].enabled is False
        assert persisted["手工停用"].auto_disabled_by_state is False


def test_graph_rejects_duplicate_enabled_names_and_invalid_button_group(client: TestClient):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Validated transition workflow {uuid4().hex[:8]}",
            "object_type": "requirement",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    base = {
        "initial_state_id": -1,
        "states": [
            {"id": -1, "status_name": "待处理", "category": "start"},
            {"id": -2, "status_name": "处理中", "category": "normal"},
        ],
    }
    duplicate = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            **base,
            "transitions": [
                {"action_name": "处理", "from_state_id": -1, "to_state_id": -2},
                {"action_name": "处理", "from_state_id": -1, "to_state_id": -1},
            ],
        },
    )
    invalid_group = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            **base,
            "transitions": [
                {
                    "action_name": "处理",
                    "from_state_id": -1,
                    "to_state_id": -2,
                    "ui_config": {"list_display": "hidden"},
                }
            ],
        },
    )

    assert duplicate.status_code == 422
    assert invalid_group.status_code == 422


def test_graph_validates_and_preserves_work_item_state_roles(client: TestClient):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"State role workflow {uuid4().hex[:8]}",
            "object_type": "task",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    payload = {
        "initial_state_id": -1,
        "states": [
            {"id": -1, "status_name": "待分派", "category": "start", "state_role": "unassigned"},
            {"id": -2, "status_name": "待开始", "category": "normal", "state_role": "waiting_iteration"},
            {"id": -3, "status_name": "处理中", "category": "normal", "state_role": "active_work"},
        ],
        "transitions": [],
    }
    saved = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=payload)
    assert saved.status_code == 200, saved.text
    roles = {item["state_role"] for item in saved.json()["states"]}
    assert roles == {"unassigned", "waiting_iteration", "active_work"}

    legacy_payload = {
        "initial_state_id": saved.json()["definition"]["initial_state_id"],
        "states": [
            {key: value for key, value in item.items() if key not in {"definition_id", "state_role"}}
            for item in saved.json()["states"]
        ],
        "transitions": [],
    }
    preserved = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=legacy_payload)
    assert preserved.status_code == 200, preserved.text
    assert {item["state_role"] for item in preserved.json()["states"]} == roles

    duplicate = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            **payload,
            "states": [
                {"id": -1, "status_name": "待分派", "category": "start", "state_role": "unassigned"},
                {"id": -2, "status_name": "重复角色", "category": "normal", "state_role": "unassigned"},
            ],
        },
    )
    assert duplicate.status_code == 422

    invalid = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            **payload,
            "states": [
                {"id": -1, "status_name": "待分派", "category": "start", "state_role": "not_a_role"},
            ],
        },
    )
    assert invalid.status_code == 422

    project_definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Project state role workflow {uuid4().hex[:8]}",
            "object_type": "project",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
            "enabled": False,
        },
    ).json()
    unsupported = client.put(
        f"/api/v1/workflow-definitions/{project_definition['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [
                {"id": -1, "status_name": "规划中", "category": "start", "state_role": "unassigned"},
            ],
            "transitions": [],
        },
    )
    assert unsupported.status_code == 422


def test_graph_save_remaps_temporary_ids_and_preserves_ids_when_state_is_renamed(client: TestClient):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"ID graph workflow {uuid4().hex[:8]}",
            "object_type": "requirement",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    first_payload = {
        "initial_state_id": -1,
        "states": [
            {"id": -1, "status_name": "待处理", "category": "start", "x": 100, "y": 80},
            {"id": -2, "status_name": "处理中", "category": "normal", "x": 320, "y": 80},
        ],
        "transitions": [
            {
                "action_name": "开始处理",
                "from_state_id": -1,
                "to_state_id": -2,
            }
        ],
    }

    first = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=first_payload)

    assert first.status_code == 200
    first_graph = first.json()
    first_states = {item["status_name"]: item for item in first_graph["states"]}
    start_id = first_states["待处理"]["id"]
    active_id = first_states["处理中"]["id"]
    transition_id = first_graph["transitions"][0]["id"]
    assert start_id > 0 and active_id > 0
    assert first_graph["definition"]["initial_state_id"] == start_id
    assert first_graph["transitions"][0]["from_state_id"] == start_id
    assert first_graph["transitions"][0]["to_state_id"] == active_id
    assert "status_key" not in first_states["待处理"]
    assert "from_status" not in first_graph["transitions"][0]
    assert "to_status" not in first_graph["transitions"][0]

    second_payload = {
        "initial_state_id": start_id,
        "states": [
            {**first_states["待处理"], "status_name": "待受理"},
            first_states["处理中"],
        ],
        "transitions": [
            {key: value for key, value in item.items() if key != "definition_id"}
            for item in first_graph["transitions"]
        ],
    }
    second = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=second_payload)

    assert second.status_code == 200
    second_graph = second.json()
    assert {item["id"] for item in second_graph["states"]} == {start_id, active_id}
    assert next(item for item in second_graph["states"] if item["id"] == start_id)["status_name"] == "待受理"
    assert second_graph["transitions"][0]["id"] == transition_id


def test_graph_save_deletes_unreferenced_states_and_disables_referenced_states(client: TestClient):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Referenced state workflow {uuid4().hex[:8]}",
            "object_type": "requirement",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    created = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [
                {"id": -1, "status_name": "开始", "category": "start"},
                {"id": -2, "status_name": "有历史引用", "category": "normal"},
                {"id": -3, "status_name": "无引用", "category": "normal"},
            ],
            "transitions": [],
        },
    ).json()
    states = {item["status_name"]: item for item in created["states"]}
    with SessionLocal() as db:
        db.add(
            StatusOperationLog(
                object_type="requirement",
                object_id=999999,
                action="migration-test",
                workflow_definition_id=definition["id"],
                from_state_id=states["有历史引用"]["id"],
                to_state_id=states["有历史引用"]["id"],
                from_state_name="有历史引用",
                to_state_name="有历史引用",
                from_status="legacy",
                to_status="legacy",
                effective_time=datetime.now(),
            )
        )
        db.commit()

    saved = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": states["开始"]["id"],
            "states": [states["开始"]],
            "transitions": [],
        },
    )

    assert saved.status_code == 200, saved.text
    by_name = {item["status_name"]: item for item in saved.json()["states"]}
    assert "无引用" not in by_name
    assert by_name["有历史引用"]["enabled"] is False


def test_graph_save_rejects_cross_definition_and_disabled_initial_state_ids(client: TestClient):
    config_id = _create_config(client)
    definitions = [
        client.post(
            "/api/v1/workflow-definitions",
            json={
                "name": f"Cross definition {index}-{uuid4().hex[:8]}",
                    "object_type": "task",
                    "scope_type": "assignee_rule_config",
                    "scope_id": config_id,
                    "enabled": index == 0,
                },
        ).json()
        for index in range(2)
    ]
    first = client.put(
        f"/api/v1/workflow-definitions/{definitions[0]['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [{"id": -1, "status_name": "第一张图", "category": "start"}],
            "transitions": [],
        },
    ).json()
    foreign_state = first["states"][0]

    cross_definition = client.put(
        f"/api/v1/workflow-definitions/{definitions[1]['id']}/graph",
        json={
            "initial_state_id": foreign_state["id"],
            "states": [foreign_state],
            "transitions": [],
        },
    )
    disabled_initial = client.put(
        f"/api/v1/workflow-definitions/{definitions[1]['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [{"id": -1, "status_name": "停用开始", "category": "start", "enabled": False}],
            "transitions": [],
        },
    )

    assert cross_definition.status_code == 422
    assert disabled_initial.status_code == 422


def test_apply_template_creates_graph_nodes_and_transitions(client: TestClient):
    system_definition = next(
        item
        for item in client.get(
            "/api/v1/workflow-definitions?object_type=bug&scope_type=system"
        ).json()
        if item["is_default_template"]
    )
    system_graph = client.get(f"/api/v1/workflow-definitions/{system_definition['id']}").json()
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": "Bug template workflow",
            "object_type": "bug",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()

    applied = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template")

    assert applied.status_code == 200
    graph = applied.json()
    assert {node["status_name"] for node in graph["states"]} == {
        node["status_name"] for node in system_graph["states"]
    }
    names_by_id = {node["id"]: node["status_name"] for node in graph["states"]}
    assert any(edge["action_name"] == "提交验证" and names_by_id[edge["to_state_id"]] == "待验证" for edge in graph["transitions"])
    assert any(edge["action_name"] == "验证通过" and names_by_id[edge["to_state_id"]] == "已验证" for edge in graph["transitions"])
    assert any(edge["action_name"] == "关闭" and names_by_id[edge["to_state_id"]] == "已关闭" for edge in graph["transitions"])


def test_workflow_designer_reads_do_not_reconcile_system_templates(client: TestClient, monkeypatch):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Independent system template target {uuid4().hex[:8]}",
            "object_type": "requirement",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    calls = []

    def ensure(_db, *, reconcile_existing=True, commit=True):
        calls.append((reconcile_existing, commit))
        return []

    monkeypatch.setattr(workflow_definition_service, "ensure_default_workflow_templates", ensure)
    monkeypatch.setattr(workflow_definition_service, "_save_graph", lambda *_args, **_kwargs: None)

    listed = client.get("/api/v1/workflow-definitions?object_type=requirement&scope_type=system")
    assert listed.status_code == 200, listed.text
    graph = client.get(f"/api/v1/workflow-definitions/{definition['id']}")
    assert graph.status_code == 200, graph.text
    preview = client.get(f"/api/v1/workflow-definitions/{definition['id']}/template-preview")
    assert preview.status_code == 200, preview.text
    applied = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template")
    assert applied.status_code == 200, applied.text

    assert calls == [(False, True)] * 4


def test_template_preview_does_not_persist_graph_changes(client: TestClient):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": "Template preview workflow",
            "object_type": "requirement",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    saved_response = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [
                {"id": -1, "status_name": "Saved start", "category": "start", "x": 10, "y": 20},
                {
                    "id": -2,
                    "status_name": "Saved end",
                    "category": "terminal",
                    "terminal_kind": "completed",
                    "x": 300,
                    "y": 20,
                },
            ],
            "transitions": [
                {"action_name": "Saved transition", "from_state_id": -1, "to_state_id": -2},
            ],
        },
    )
    assert saved_response.status_code == 200, saved_response.text
    saved = saved_response.json()

    preview = client.get(f"/api/v1/workflow-definitions/{definition['id']}/template-preview")

    assert preview.status_code == 200
    preview_graph = preview.json()
    assert "Saved start" not in {item["status_name"] for item in preview_graph["states"]}
    assert preview_graph["definition"]["initial_state_id"] in {
        item["id"] for item in preview_graph["states"]
    }
    assert all(item.get("action_key") for item in preview_graph["transitions"])
    persisted_response = client.get(f"/api/v1/workflow-definitions/{definition['id']}")
    assert persisted_response.status_code == 200, persisted_response.text
    persisted = persisted_response.json()
    assert persisted["definition"]["version"] == saved["definition"]["version"]
    assert [(item["id"], item["status_name"], item["x"], item["y"]) for item in persisted["states"]] == [
        (item["id"], item["status_name"], item["x"], item["y"]) for item in saved["states"]
    ]
    assert [item["action_name"] for item in persisted["transitions"]] == ["Saved transition"]

    replacement = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": preview_graph["definition"]["initial_state_id"],
            "replace_existing_transitions": True,
            "states": [
                {key: value for key, value in item.items() if key != "definition_id"}
                for item in preview_graph["states"]
            ],
            "transitions": [
                {key: value for key, value in item.items() if key != "definition_id"}
                for item in preview_graph["transitions"]
            ],
        },
    )
    assert replacement.status_code == 200, replacement.text
    with SessionLocal() as db:
        enabled_transitions = (
            db.query(WorkflowTransition)
            .filter(
                WorkflowTransition.definition_id == definition["id"],
                WorkflowTransition.enabled.is_(True),
            )
            .all()
        )
        assert {item.action_key for item in enabled_transitions} == {
            item["action_key"]
            for item in preview_graph["transitions"]
            if item["enabled"]
        }
        assert all(not item.action_key.startswith("custom_") for item in enabled_transitions)


def test_template_preview_and_apply_copy_persisted_system_layout_and_route(client: TestClient):
    system_definition = next(
        item
        for item in client.get(
            "/api/v1/workflow-definitions?object_type=requirement&scope_type=system"
        ).json()
        if item["is_default_template"]
    )
    source_graph = client.get(f"/api/v1/workflow-definitions/{system_definition['id']}").json()
    source_start = next(item for item in source_graph["states"] if item["category"] == "start")
    source_waiting = next(item for item in source_graph["states"] if item["state_role"] == "waiting_iteration")
    source_transition = next(
        item
        for item in source_graph["transitions"]
        if item["from_state_id"] == source_start["id"] and item["to_state_id"] == source_waiting["id"]
    )
    source_route = {
        "version": 1,
        "routing_mode": "manual",
        "source_anchor": {"side": "bottom", "ratio": 0.5},
        "target_anchor": {"side": "top", "ratio": 0.5},
        "waypoints": [{"x": 159, "y": 180}, {"x": 379, "y": 180}],
    }
    with SessionLocal() as db:
        start_state = db.get(WorkflowState, source_start["id"])
        waiting_state = db.get(WorkflowState, source_waiting["id"])
        transition = db.get(WorkflowTransition, source_transition["id"])
        original_layout = (start_state.x, start_state.y, waiting_state.x, waiting_state.y)
        original_route = deepcopy(transition.diagram_config)
        start_state.x, start_state.y = 100, 100
        waiting_state.x, waiting_state.y = 320, 240
        transition.diagram_config = source_route
        db.commit()
    try:
        config_id = _create_config(client)
        target_definition = client.post(
            "/api/v1/workflow-definitions",
            json={
                "name": f"Persisted system template target {uuid4().hex[:8]}",
                "object_type": "requirement",
                "scope_type": "assignee_rule_config",
                "scope_id": config_id,
            },
        ).json()

        preview = client.get(f"/api/v1/workflow-definitions/{target_definition['id']}/template-preview")
        assert preview.status_code == 200, preview.text
        preview_graph = preview.json()
        preview_start = next(item for item in preview_graph["states"] if item["category"] == "start")
        preview_waiting = next(
            item for item in preview_graph["states"] if item["state_role"] == "waiting_iteration"
        )
        preview_transition = next(
            item
            for item in preview_graph["transitions"]
            if item["from_state_id"] == preview_start["id"]
            and item["to_state_id"] == preview_waiting["id"]
        )
        assert (preview_start["x"], preview_start["y"]) == (100, 100)
        assert (preview_waiting["x"], preview_waiting["y"]) == (320, 240)
        assert preview_transition["diagram_config"] == source_route

        applied = client.post(f"/api/v1/workflow-definitions/{target_definition['id']}/apply-template")
        assert applied.status_code == 200, applied.text
        applied_graph = applied.json()
        applied_start = next(item for item in applied_graph["states"] if item["category"] == "start")
        applied_waiting = next(
            item for item in applied_graph["states"] if item["state_role"] == "waiting_iteration"
        )
        applied_transition = next(
            item
            for item in applied_graph["transitions"]
            if item["from_state_id"] == applied_start["id"]
            and item["to_state_id"] == applied_waiting["id"]
        )
        assert (applied_start["x"], applied_start["y"]) == (100, 100)
        assert (applied_waiting["x"], applied_waiting["y"]) == (320, 240)
        assert applied_transition["diagram_config"] == source_route
    finally:
        with SessionLocal() as db:
            start_state = db.get(WorkflowState, source_start["id"])
            waiting_state = db.get(WorkflowState, source_waiting["id"])
            transition = db.get(WorkflowTransition, source_transition["id"])
            start_state.x, start_state.y, waiting_state.x, waiting_state.y = original_layout
            transition.diagram_config = original_route
            db.commit()


def test_apply_template_reuses_state_ids_on_repeated_application(client: TestClient):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Repeat template workflow {uuid4().hex[:8]}",
            "object_type": "requirement",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()

    first = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template")
    second = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template")

    assert first.status_code == 200
    assert second.status_code == 200
    first_ids = {
        (item["status_name"], item["category"]): item["id"]
        for item in first.json()["states"]
        if item["enabled"]
    }
    second_ids = {
        (item["status_name"], item["category"]): item["id"]
        for item in second.json()["states"]
        if item["enabled"]
    }
    assert second_ids == first_ids
    assert len(second_ids) == 7
    assert len(second.json()["states"]) == 7
    assert {item["id"] for item in second.json()["transitions"]} == {
        item["id"] for item in first.json()["transitions"]
    }
    assert len(second.json()["transitions"]) == len(first.json()["transitions"])


def test_apply_template_reuses_and_enables_unique_disabled_state(client: TestClient):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Disabled template workflow {uuid4().hex[:8]}",
            "object_type": "bug",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    first = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template").json()
    disabled = next(item for item in first["states"] if item["status_name"] == "修复中")
    with SessionLocal() as db:
        state = db.get(WorkflowState, disabled["id"])
        state.enabled = False
        db.commit()

    applied = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template")

    assert applied.status_code == 200
    reused = next(item for item in applied.json()["states"] if item["status_name"] == "修复中")
    assert reused["id"] == disabled["id"]
    assert reused["enabled"] is True


def test_apply_template_reuses_legacy_state_when_role_is_missing(client: TestClient, monkeypatch):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Legacy state template workflow {uuid4().hex[:8]}",
            "object_type": "bug",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    first = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template").json()
    legacy_state = next(item for item in first["states"] if item["state_role"] == "active_work")
    with SessionLocal() as db:
        state = db.get(WorkflowState, legacy_state["id"])
        state.state_role = None
        db.commit()

    monkeypatch.setattr(
        workflow_definition_service,
        "ensure_default_workflow_templates",
        lambda _db, **_kwargs: None,
    )
    applied = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template")

    assert applied.status_code == 200, applied.text
    graph = applied.json()
    reused = next(item for item in graph["states"] if item["id"] == legacy_state["id"])
    assert reused["state_role"] == "active_work"
    assert len(graph["states"]) == len(first["states"])


def test_apply_template_rejects_ambiguous_semantic_state_matches(client: TestClient):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Ambiguous template workflow {uuid4().hex[:8]}",
            "object_type": "task",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    first = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template").json()
    existing = first["states"][0]
    with SessionLocal() as db:
        db.add(
            WorkflowState(
                definition_id=definition["id"],
                status_name=existing["status_name"],
                category=existing["category"],
                state_role=existing["state_role"],
                color=existing["color"],
                enabled=True,
            )
        )
        db.commit()

    applied = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template")

    assert applied.status_code == 422
    assert existing["status_name"] in applied.json()["detail"]["message"]


def test_save_graph_preserves_layout_and_validates_duplicates(client: TestClient):
    config_id = _create_config(client)
    role_id = _role_id("开发")
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": "Requirement graph workflow",
            "object_type": "requirement",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    payload = {
        "initial_state_id": -1,
        "states": [
            {"id": -1, "status_name": "Draft", "category": "start", "color": "#475569", "x": 120, "y": 80},
            {"id": -2, "status_name": "Active", "category": "normal", "color": "#2563eb", "x": 320, "y": 80},
        ],
        "transitions": [
            {
                "action_name": "Activate",
                "from_state_id": -1,
                "to_state_id": -2,
                "handler_rule": {"target_type": "project_role", "fallback_type": "keep_current"},
                "handler_target_role_ids": [role_id],
            }
        ],
    }

    saved = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=payload)

    assert saved.status_code == 200, saved.text
    states = {node["status_name"]: node for node in saved.json()["states"]}
    assert states["Active"]["x"] == 320
    assert states["Active"]["y"] == 80
    loaded = client.get(f"/api/v1/workflow-definitions/{definition['id']}")
    assert loaded.status_code == 200
    loaded_states = {node["status_name"]: node for node in loaded.json()["states"]}
    assert loaded_states["Draft"]["x"] == 120
    assert loaded_states["Draft"]["y"] == 80
    assert loaded_states["Active"]["x"] == 320
    assert loaded_states["Active"]["y"] == 80

    duplicate = dict(payload)
    duplicate["states"] = payload["states"] + [
        {"id": -2, "status_name": "Duplicate", "category": "normal", "x": 400, "y": 80}
    ]
    failed = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=duplicate)
    assert failed.status_code == 422


def test_transition_handler_rule_is_persisted_only_on_transition(client: TestClient):
    config_id = _create_config(client)
    role_id = _role_id("开发")
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": "Task graph workflow",
            "object_type": "task",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()

    saved = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [
                {"id": -1, "status_name": "Todo", "category": "start", "x": 100, "y": 100},
                {"id": -2, "status_name": "Doing", "category": "normal", "x": 280, "y": 100},
            ],
            "transitions": [
                {
                    "action_name": "Activate",
                    "from_state_id": -1,
                    "to_state_id": -2,
                    "allowed_roles": "project_member",
                    "handler_rule": {
                        "target_type": "project_role",
                        "fallback_type": "keep_current",
                    },
                    "handler_target_role_ids": [role_id],
                }
            ],
        },
    )

    assert saved.status_code == 200, saved.text
    state_ids = {item["status_name"]: item["id"] for item in saved.json()["states"]}
    transition = saved.json()["transitions"][0]
    assert transition["from_state_id"] == state_ids["Todo"]
    assert transition["to_state_id"] == state_ids["Doing"]
    assert transition["handler_rule"]["target_type"] == "project_role"
    assert transition["handler_target_role_ids"] == [role_id]
    assert client.get(f"/api/v1/handler-transition-rules?config_id={config_id}").status_code == 404


def test_save_graph_preserves_transition_ui_and_form_config(client: TestClient):
    config_id = _create_config(client)
    role_id = _role_id("测试")
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": "Bug action config workflow",
            "object_type": "bug",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()

    saved = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [
                {"id": -1, "status_name": "Fixing", "category": "start", "x": 100, "y": 100},
                {"id": -2, "status_name": "Verifying", "category": "normal", "x": 300, "y": 100},
            ],
            "transitions": [
                {
                    "action_name": "确认解决",
                    "from_state_id": -1,
                    "to_state_id": -2,
                    "ui_config": {
                        "button_type": "success",
                        "list_display": "primary",
                    },
                    "form_config": {
                        "title": "解决 Bug",
                        "submit_text": "确认解决",
                        "allow_unassigned": True,
                        "fields": [
                            {
                                "field": "resolution",
                                "label": "解决方案",
                                "type": "select",
                                "required": True,
                                "options": [
                                    {"label": "Fixed", "value": "fixed"},
                                    {"label": "Rejected", "value": "rejected"},
                                ],
                            }
                        ],
                    },
                    "handler_rule": {
                        "target_type": "project_role",
                        "fallback_type": "keep_current",
                    },
                    "handler_target_role_ids": [role_id],
                }
            ],
        },
    )

    assert saved.status_code == 200, saved.text
    transition = saved.json()["transitions"][0]
    assert transition["ui_config"]["button_type"] == "success"
    assert transition["ui_config"]["list_display"] == "primary"
    assert transition["form_config"]["title"] == "解决 Bug"
    assert transition["form_config"]["allow_unassigned"] is True
    loaded = client.get(f"/api/v1/workflow-definitions/{definition['id']}")
    assert loaded.json()["transitions"][0]["form_config"]["fields"][0]["field"] == "resolution"


@pytest.mark.parametrize("routing_mode", ["manual", "generated"])
def test_save_graph_round_trips_transition_diagram_config(
    client: TestClient,
    routing_mode: str,
):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Manual route workflow {uuid4().hex[:8]}",
            "object_type": "requirement",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    diagram_config = {
        "version": 1,
        "routing_mode": routing_mode,
        "source_anchor": {"side": "bottom", "ratio": 0.5},
        "target_anchor": {"side": "top", "ratio": 0.5},
        "waypoints": [{"x": 159, "y": 180}, {"x": 379, "y": 180}],
    }

    saved = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [
                {"id": -1, "status_name": "待处理", "category": "start", "x": 100, "y": 100},
                {"id": -2, "status_name": "处理中", "category": "normal", "x": 320, "y": 240},
            ],
            "transitions": [{
                "action_name": "开始处理",
                "from_state_id": -1,
                "to_state_id": -2,
                "diagram_config": diagram_config,
            }],
        },
    )

    assert saved.status_code == 200, saved.text
    assert saved.json()["transitions"][0]["diagram_config"] == diagram_config
    loaded = client.get(f"/api/v1/workflow-definitions/{definition['id']}")
    assert loaded.status_code == 200
    assert loaded.json()["transitions"][0]["diagram_config"] == diagram_config


def test_save_graph_clears_stale_generated_route_after_transition_target_changes(client: TestClient):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Generated route retarget workflow {uuid4().hex[:8]}",
            "object_type": "bug",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    created = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [
                {"id": -1, "status_name": "待验证", "category": "start", "x": 100, "y": 100},
                {"id": -2, "status_name": "已关闭", "category": "terminal", "terminal_kind": "completed", "x": 320, "y": 240},
                {"id": -3, "status_name": "修复中", "category": "normal", "x": 540, "y": 240},
            ],
            "transitions": [{
                "action_name": "验证不通过",
                "from_state_id": -1,
                "to_state_id": -2,
                "diagram_config": {
                    "version": 1,
                    "routing_mode": "generated",
                    "source_anchor": {"side": "bottom", "ratio": 0.5},
                    "target_anchor": {"side": "top", "ratio": 0.5},
                    "waypoints": [{"x": 159, "y": 180}, {"x": 379, "y": 180}],
                },
            }],
        },
    )
    assert created.status_code == 200, created.text

    graph = created.json()
    graph["transitions"][0]["to_state_id"] = graph["states"][2]["id"]
    transitions = [
        {key: value for key, value in transition.items() if key != "definition_id"}
        for transition in graph["transitions"]
    ]
    updated = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": graph["definition"]["initial_state_id"],
            "states": graph["states"],
            "transitions": transitions,
        },
    )

    assert updated.status_code == 200, updated.text
    assert updated.json()["transitions"][0]["diagram_config"] is None


@pytest.mark.parametrize(
    "diagram_config",
    [
        {
            "version": 2,
            "routing_mode": "manual",
            "source_anchor": {"side": "bottom", "ratio": 0.5},
            "target_anchor": {"side": "top", "ratio": 0.5},
            "waypoints": [{"x": 159, "y": 180}, {"x": 379, "y": 180}],
        },
        {
            "version": 1,
            "routing_mode": "automatic",
            "source_anchor": {"side": "bottom", "ratio": 0.5},
            "target_anchor": {"side": "top", "ratio": 0.5},
            "waypoints": [{"x": 159, "y": 180}, {"x": 379, "y": 180}],
        },
        {
            "version": 1,
            "routing_mode": "manual",
            "source_anchor": {"side": "center", "ratio": 0.5},
            "target_anchor": {"side": "top", "ratio": 0.5},
            "waypoints": [{"x": 159, "y": 180}, {"x": 379, "y": 180}],
        },
        {
            "version": 1,
            "routing_mode": "manual",
            "source_anchor": {"side": "bottom", "ratio": -0.1},
            "target_anchor": {"side": "top", "ratio": 0.5},
            "waypoints": [{"x": 159, "y": 180}, {"x": 379, "y": 180}],
        },
        {
            "version": 1,
            "routing_mode": "manual",
            "source_anchor": {"side": "bottom", "ratio": True},
            "target_anchor": {"side": "top", "ratio": 0.5},
            "waypoints": [{"x": 159, "y": 180}, {"x": 379, "y": 180}],
        },
        {
            "version": 1,
            "routing_mode": "manual",
            "source_anchor": {"side": "bottom", "ratio": 0.5},
            "target_anchor": {"side": "top", "ratio": 0.5},
            "waypoints": [{"x": "159", "y": 180}, {"x": 379, "y": 180}],
        },
        {
            "version": 1,
            "routing_mode": "manual",
            "source_anchor": {"side": "bottom", "ratio": 0.5},
            "target_anchor": {"side": "top", "ratio": 0.5},
            "waypoints": [{"x": 159, "y": 180}] * 33,
        },
        {
            "version": 1,
            "routing_mode": "manual",
            "source_anchor": {"side": "bottom", "ratio": 0.5},
            "target_anchor": {"side": "top", "ratio": 0.5},
            "waypoints": [{"x": 159, "y": 180}, {"x": 300, "y": 200}],
        },
    ],
)
def test_save_graph_rejects_invalid_transition_diagram_config(
    client: TestClient,
    diagram_config: dict,
):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Invalid manual route {uuid4().hex[:8]}",
            "object_type": "requirement",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()

    response = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": -1,
            "states": [
                {"id": -1, "status_name": "待处理", "category": "start", "x": 100, "y": 100},
                {"id": -2, "status_name": "处理中", "category": "normal", "x": 320, "y": 240},
            ],
            "transitions": [{
                "action_name": "开始处理",
                "from_state_id": -1,
                "to_state_id": -2,
                "diagram_config": diagram_config,
            }],
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["message"] == "图形路径无效，请恢复自动布线或重新绘制路径"


def _advanced_definition(client: TestClient) -> dict:
    config_id = _create_config(client)
    return client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Advanced workflow {uuid4().hex[:8]}",
            "object_type": "bug",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()


def _advanced_graph(transition_overrides: dict | None = None) -> dict:
    with SessionLocal() as db:
        role_ids = {
            role.role_name: role.id
            for role in db.query(Role).filter(Role.role_name.in_(["项目负责人", "开发", "测试"])).all()
        }
    transition = {
        "action_name": "Classify",
        "from_state_id": -1,
        "to_state_id": -2,
        "allowed_roles": "current_handler,system_admin",
        "allowed_role_ids": [role_ids["开发"], role_ids["测试"]],
        "handler_rule": {
            "target_type": "project_role",
            "fallback_type": "project_role",
        },
        "handler_target_role_ids": [role_ids["开发"]],
        "handler_fallback_role_ids": [role_ids["项目负责人"]],
        "condition_config": {
            "field": "classification",
            "routes": {"real": -2, "invalid": -3},
            "routing_mode": "automatic_with_override",
            "allow_override_role_ids": [role_ids["项目负责人"]],
        },
        "form_config": {
            "title": "Classify Bug",
            "submit_text": "Confirm",
            "fields": [
                {
                    "field": "classification",
                    "label": "Classification",
                    "type": "select",
                    "required": True,
                    "options": [
                        {"label": "Real", "value": "real"},
                        {"label": "Invalid", "value": "invalid"},
                    ],
                }
            ],
        },
        "validator_config": {"type": "bug_close_gate"},
        "ui_config": {
            "button_type": "warning",
            "list_display": "primary",
            "action_category": "management",
        },
        "trigger_config": {
            "type": "notification",
            "receiver": "actor",
            "title": "Workflow started",
        },
        "post_action_config": {
            "type": "notification",
            "receiver": "next_handler",
            "title": "Work item assigned",
        },
    }
    transition.update(transition_overrides or {})
    return {
        "initial_state_id": -1,
        "states": [
            {"id": -1, "status_name": "Pending", "category": "start"},
            {"id": -2, "status_name": "Fixing", "category": "normal"},
            {"id": -3, "status_name": "Closed", "category": "terminal", "terminal_kind": "completed"},
        ],
        "transitions": [transition],
    }


@pytest.mark.parametrize(
    "overrides",
    [
        {"condition_config": {"field": "classification", "routes": {"real": -99}}},
        {"condition_config": {"field": "classification", "routes": {}}},
        {"form_config": {"fields": [{"field": "classification", "label": "Type", "type": "select"}]}},
        {"validator_config": {"type": "arbitrary_script"}},
        {"trigger_config": {"type": "webhook_script"}},
        {"post_action_config": {"type": "shell_command"}},
        {"allowed_roles": "unknown_workflow_role"},
        {"handler_rule": {"target_type": "unknown_resolver", "fallback_type": "keep_current"}},
    ],
)
def test_save_graph_rejects_unsupported_runtime_configuration(client: TestClient, overrides: dict):
    definition = _advanced_definition(client)

    response = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json=_advanced_graph(overrides),
    )

    assert response.status_code == 422


def test_save_graph_round_trips_controlled_runtime_configuration(client: TestClient):
    definition = _advanced_definition(client)
    payload = _advanced_graph()

    saved = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=payload)
    loaded = client.get(f"/api/v1/workflow-definitions/{definition['id']}")

    assert saved.status_code == 200, saved.text
    assert loaded.status_code == 200
    transition = loaded.json()["transitions"][0]
    for field in [
        "form_config",
        "validator_config",
        "ui_config",
        "trigger_config",
        "post_action_config",
        "handler_rule",
    ]:
        assert transition[field] == payload["transitions"][0][field]
    state_ids = {item["status_name"]: item["id"] for item in loaded.json()["states"]}
    assert transition["condition_config"] == {
        **payload["transitions"][0]["condition_config"],
        "routes": {"real": state_ids["Fixing"], "invalid": state_ids["Closed"]},
    }


def test_save_graph_accepts_builtin_workflow_roles(client: TestClient):
    definition = _advanced_definition(client)
    with SessionLocal() as db:
        role_ids = [role.id for role in db.query(Role).filter(Role.role_name.in_(["项目负责人", "开发主管"])).all()]
    payload = _advanced_graph({"allowed_roles": "current_handler", "allowed_role_ids": role_ids})

    saved = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=payload)

    assert saved.status_code == 200, saved.text


def test_save_graph_rejects_unknown_business_role_id(client: TestClient):
    definition = _advanced_definition(client)
    payload = _advanced_graph({"allowed_role_ids": [999999999]})

    saved = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=payload)

    assert saved.status_code == 422


def test_save_graph_accepts_system_action_marker(client: TestClient):
    definition = _advanced_definition(client)
    payload = _advanced_graph({"ui_config": {"list_display": "primary", "system_action": True}})

    saved = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=payload)

    assert saved.status_code == 200, saved.text
    assert saved.json()["transitions"][0]["ui_config"]["system_action"] is True


def test_save_graph_migrates_legacy_template_route_references(client: TestClient):
    definition = _advanced_definition(client)
    applied = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template")
    assert applied.status_code == 200, applied.text
    with SessionLocal() as db:
        transition = (
            db.query(WorkflowTransition)
            .filter(
                WorkflowTransition.definition_id == definition["id"],
                WorkflowTransition.action_key == "confirm_bug_type",
                WorkflowTransition.enabled.is_(True),
            )
            .one()
        )
        transition_id = transition.id
        transition.condition_config = {
            "field": "bug_type",
            "routing_mode": "automatic",
            "routes": {
                "code_issue": "fixing",
                "cannot_reproduce": "pending_verification",
            },
        }
        transition.form_config = {
            "title": "自定义缺陷分类",
            "submit_text": "确认分类",
            "fields": [
                {
                    "field": "bug_type",
                    "type": "select",
                    "required": False,
                    "placeholder": "请选择自定义分类",
                },
            ],
        }
        db.commit()

    graph = client.get(f"/api/v1/workflow-definitions/{definition['id']}").json()
    saved = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": graph["definition"]["initial_state_id"],
            "states": [
                {key: value for key, value in item.items() if key != "definition_id"}
                for item in graph["states"]
            ],
            "transitions": [
                {key: value for key, value in item.items() if key != "definition_id"}
                for item in graph["transitions"]
            ],
        },
    )

    assert saved.status_code == 200, saved.text
    migrated = next(item for item in saved.json()["transitions"] if item["id"] == transition_id)
    assert migrated["condition_config"]["route_dictionary"] == "bug_type"
    assert "routes" not in migrated["condition_config"]
    assert migrated["form_config"]["fields"][0] == {
        "field": "bug_type",
        "label": "Bug 类型",
        "type": "select",
        "dictionary": "bug_type",
        "required": False,
        "placeholder": "请选择自定义分类",
    }
    assert migrated["form_config"]["title"] == "自定义缺陷分类"
    assert migrated["form_config"]["submit_text"] == "确认分类"


def test_save_graph_does_not_migrate_custom_transition_with_template_action_key(client: TestClient):
    definition = _advanced_definition(client)
    applied = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template")
    assert applied.status_code == 200, applied.text
    graph = client.get(f"/api/v1/workflow-definitions/{definition['id']}").json()
    transition = next(item for item in graph["transitions"] if item["action_name"] == "确认缺陷类型")
    custom_source = next(
        item["id"] for item in graph["states"] if item["id"] != transition["from_state_id"]
    )
    transition["from_state_id"] = custom_source
    transition["condition_config"] = {
        "field": "bug_type",
        "routing_mode": "automatic",
        "routes": {"code_issue": "fixing"},
    }

    saved = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": graph["definition"]["initial_state_id"],
            "states": [
                {key: value for key, value in item.items() if key != "definition_id"}
                for item in graph["states"]
            ],
            "transitions": [
                {key: value for key, value in item.items() if key != "definition_id"}
                for item in graph["transitions"]
            ],
        },
    )

    assert saved.status_code == 422
    assert saved.json()["detail"]["message"]


def test_save_graph_migrates_stale_template_owner_routes(client: TestClient):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Legacy owner routes {uuid4().hex[:8]}",
            "object_type": "requirement",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    applied = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template")
    assert applied.status_code == 200, applied.text
    with SessionLocal() as db:
        transition = (
            db.query(WorkflowTransition)
            .filter(
                WorkflowTransition.definition_id == definition["id"],
                WorkflowTransition.action_key == "reactivate",
            )
            .first()
        )
        transition_id = transition.id
        transition.condition_config = {
            "target_state_id_by_owner": {
                "with_owner": 999001,
                "without_owner": 999002,
            }
        }
        db.commit()

    graph = client.get(f"/api/v1/workflow-definitions/{definition['id']}").json()
    saved = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": graph["definition"]["initial_state_id"],
            "states": [
                {key: value for key, value in item.items() if key != "definition_id"}
                for item in graph["states"]
            ],
            "transitions": [
                {key: value for key, value in item.items() if key != "definition_id"}
                for item in graph["transitions"]
            ],
        },
    )

    assert saved.status_code == 200, saved.text
    state_ids = {item["id"] for item in saved.json()["states"]}
    migrated = next(item for item in saved.json()["transitions"] if item["id"] == transition_id)
    assert set(migrated["condition_config"]["target_state_id_by_owner"].values()) <= state_ids


def test_save_graph_does_not_replace_mixed_custom_owner_routes(client: TestClient):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Mixed owner routes {uuid4().hex[:8]}",
            "object_type": "requirement",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    applied = client.post(f"/api/v1/workflow-definitions/{definition['id']}/apply-template")
    assert applied.status_code == 200, applied.text
    graph = client.get(f"/api/v1/workflow-definitions/{definition['id']}").json()
    transition = next(item for item in graph["transitions"] if item["action_name"] == "重新激活")
    valid_target = transition["to_state_id"]
    transition["condition_config"] = {
        "target_state_id_by_owner": {
            "with_owner": valid_target,
            "without_owner": 999002,
        }
    }

    saved = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            "initial_state_id": graph["definition"]["initial_state_id"],
            "states": [
                {key: value for key, value in item.items() if key != "definition_id"}
                for item in graph["states"]
            ],
            "transitions": [
                {key: value for key, value in item.items() if key != "definition_id"}
                for item in graph["transitions"]
            ],
        },
    )

    assert saved.status_code == 422
    assert saved.json()["detail"]["message"]


def test_default_template_definitions_exist_for_core_objects(client: TestClient):
    listed = client.get("/api/v1/workflow-definitions?scope_type=system")

    assert listed.status_code == 200
    by_object_type = {
        item["object_type"]: item
        for item in listed.json()
        if item["is_default_template"] is True
    }
    assert {"requirement", "task", "bug", "iteration", "project"} <= set(by_object_type)
    assert by_object_type["bug"]["is_default_template"] is True
    assert by_object_type["task"]["is_default_template"] is True
    assert by_object_type["requirement"]["name"] == "默认需求工作流模板"
    assert by_object_type["task"]["name"] == "默认任务工作流模板"
    assert by_object_type["bug"]["name"] == "默认缺陷工作流模板"
    assert by_object_type["iteration"]["name"] == "默认迭代工作流模板"
    assert by_object_type["project"]["name"] == "默认项目工作流模板"


def test_bug_default_template_matches_prd_baseline(client: TestClient):
    listed = client.get("/api/v1/workflow-definitions?object_type=bug&scope_type=system")
    assert listed.status_code == 200
    definition = next(item for item in listed.json() if item["is_default_template"] is True)

    graph = client.get(f"/api/v1/workflow-definitions/{definition['id']}")

    assert graph.status_code == 200
    states_by_role = {
        node["state_role"]: node
        for node in graph.json()["states"]
        if node["state_role"]
    }
    assert {"unassigned", "waiting_iteration", "active_work"} <= set(states_by_role)
    assert states_by_role["unassigned"]["category"] == "start"
    transition_names = {item["action_name"] for item in graph.json()["transitions"]}
    assert {"确认缺陷类型", "提交验证", "验证通过", "验证不通过", "关闭", "激活", "重新判定缺陷类型"} <= transition_names
    assert all("status_key" not in node for node in graph.json()["states"])
    assert all("action_key" not in item for item in graph.json()["transitions"])
    assert graph.json()["definition"]["template_key"] == "bug.default"


def test_requirement_and_project_default_templates_expose_default_metadata(client: TestClient):
    requirement_list = client.get("/api/v1/workflow-definitions?object_type=requirement&scope_type=system")
    project_list = client.get("/api/v1/workflow-definitions?object_type=project&scope_type=system")

    assert requirement_list.status_code == 200
    assert project_list.status_code == 200
    requirement_definition = next(item for item in requirement_list.json() if item["is_default_template"] is True)
    project_definition = next(item for item in project_list.json() if item["is_default_template"] is True)
    assert requirement_definition["template_key"] == "requirement.default"
    assert project_definition["template_key"] == "project.default"
    assert requirement_definition["name"] == "默认需求工作流模板"
    assert project_definition["name"] == "默认项目工作流模板"

    requirement_graph = client.get(f"/api/v1/workflow-definitions/{requirement_definition['id']}")
    assert requirement_graph.status_code == 200
    requirement_state_names = {node["status_name"] for node in requirement_graph.json()["states"]}
    assert requirement_state_names == {"待分派", "待开始", "处理中", "Code Review", "待确认", "已完成", "已取消"}
    requirement_action_names = {item["action_name"] for item in requirement_graph.json()["transitions"]}
    assert {"认领", "指派", "完成", "取消", "重新激活"} <= requirement_action_names


def test_workflow_terminal_kind_is_saved_and_must_match_terminal_category(client: TestClient):
    config_id = _create_config(client)
    definition = client.post(
        "/api/v1/workflow-definitions",
        json={
            "name": f"Terminal kind workflow {uuid4().hex[:8]}",
            "object_type": "task",
            "scope_type": "assignee_rule_config",
            "scope_id": config_id,
        },
    ).json()
    payload = {
        "initial_state_id": -1,
        "states": [
            {"id": -1, "status_name": "开始", "category": "start"},
            {"id": -2, "status_name": "已完成", "category": "terminal", "terminal_kind": "completed"},
            {"id": -3, "status_name": "已取消", "category": "terminal", "terminal_kind": "terminated"},
        ],
        "transitions": [],
    }

    saved = client.put(f"/api/v1/workflow-definitions/{definition['id']}/graph", json=payload)

    assert saved.status_code == 200, saved.text
    terminal_kinds = {item["status_name"]: item["terminal_kind"] for item in saved.json()["states"]}
    assert terminal_kinds == {"开始": None, "已完成": "completed", "已取消": "terminated"}

    invalid = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={**payload, "states": [{"id": -1, "status_name": "开始", "category": "start", "terminal_kind": "completed"}]},
    )
    assert invalid.status_code == 422

    missing_terminal_kind = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            **payload,
            "states": [
                {"id": -1, "status_name": "开始", "category": "start"},
                {"id": -2, "status_name": "已完成", "category": "terminal"},
            ],
        },
    )
    assert missing_terminal_kind.status_code == 422
    assert missing_terminal_kind.json()["detail"]["message"] == "结束状态必须设置结束类型"

    empty_terminal_kind = client.put(
        f"/api/v1/workflow-definitions/{definition['id']}/graph",
        json={
            **payload,
            "states": [
                {"id": -1, "status_name": "开始", "category": "start"},
                {"id": -2, "status_name": "已完成", "category": "terminal", "terminal_kind": ""},
            ],
        },
    )
    assert empty_terminal_kind.status_code == 422
    assert empty_terminal_kind.json()["detail"]["message"] == "结束状态必须设置结束类型"
