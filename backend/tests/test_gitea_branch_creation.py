"""Simulate Gitea response loss without repeating a remote write."""
import json
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

import pytest
from fastapi import HTTPException

from app.services import pull_service
from app.services.gitea_client import GiteaClient

SHA = "1" * 40
NAME = "feature/create_test"


def branch(name, sha=SHA):
    return BytesIO(json.dumps({"name": name, "commit": {"id": sha}}).encode())


def error(code):
    return HTTPError("http://localhost", code, "", {}, None)


@pytest.fixture
def remote(monkeypatch):
    client = object.__new__(GiteaClient)
    client.base, client.headers, client.opener = "http://localhost", {}, Mock()
    link = SimpleNamespace(project_id=1, full_name="team/orders")
    monkeypatch.setattr(pull_service, "require_link", lambda *a, **kw: link)
    monkeypatch.setattr(pull_service, "remote_for", lambda *a: client)
    monkeypatch.setattr(pull_service, "record", Mock())
    return client.opener.open


def create():
    return pull_service.create_branch(Mock(), 1, None, SimpleNamespace(name=NAME, source="main"))


def test_slow_branch_write_has_separate_timeout(remote):
    def respond(request, timeout):
        if request.get_method() == "GET":
            assert timeout == 5
            raise error(404)
        assert timeout == 30
        return branch(NAME)

    remote.side_effect = respond
    assert create() == {"name": NAME, "sha": SHA}


@pytest.mark.parametrize("failure", [TimeoutError(), URLError(TimeoutError()), error(500), ConnectionResetError()])
def test_lost_response_confirmed_once(remote, failure):
    remote.side_effect = [error(404), failure, branch(NAME), branch("main")]
    assert create() == {"name": NAME, "sha": SHA}
    assert [c.args[0].get_method() for c in remote.call_args_list] == ["GET", "POST", "GET", "GET"]
    assert remote.call_args_list[2].args[0].full_url.endswith("/branches/feature%2Fcreate_test")
    pull_service.record.assert_called_once()


@pytest.mark.parametrize("responses,status,message", [
    ([branch(NAME)], 409, "已存在"),
    ([error(404), error(409)], 409, "已存在"),
    ([error(404), error(403)], 403, "权限"),
    ([error(404), TimeoutError(), error(404)], 504, "刷新"),
    ([error(404), TimeoutError(), branch(NAME, "2" * 40), branch("main")], 504, "刷新"),
])
def test_no_false_success(remote, responses, status, message):
    remote.side_effect = responses
    with pytest.raises(HTTPException) as caught:
        create()
    assert caught.value.status_code == status
    assert message in caught.value.detail
    pull_service.record.assert_not_called()
