"""Optional post-QA-deployment client. Never confirms results or completes a test run."""
import argparse
import json
import os
import time
from urllib.request import Request, ProxyHandler, build_opener
from urllib.parse import urlsplit

from urllib.request import HTTPRedirectHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(path, payload=None):
    base = os.environ.get("SDLC_AGENT_API", "http://127.0.0.1:8011").rstrip("/")
    url = urlsplit(base)
    if url.scheme not in ("http", "https") or not url.hostname:
        raise ValueError("Expected an HTTP or HTTPS service URL")
    req = Request(base + "/api/v1/automation" + path,
                  data=json.dumps(payload).encode() if payload else None,
                  headers={"Content-Type": "application/json", "Authorization": "Bearer " + os.environ["SDLC_QA_TOKEN"]})
    with build_opener(NoRedirect(), ProxyHandler({})).open(req, timeout=15) as res:
        return json.load(res)


def run(project, node, run_id, cases, timeout):
    path = f"/projects/{project}"
    target = os.environ["QA_TARGET"].rstrip("/")
    if not any(n["id"] == node and n["online"] and n["target"].rstrip("/") == target
               for n in request(path)["nodes"]):
        raise SystemExit("QA environment unavailable or project/target mismatch")
    batch = request("/tasks", dict(node_id=node, run_id=run_id, case_ids=cases))["batch"]
    print("SDLC QA batch", batch, flush=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        tasks = request(path + "?batch=" + batch)["tasks"]
        if (len(tasks) != len(cases) or {t["case_id"] for t in tasks} != set(cases)
                or any(t["node_id"] != node or t["run_id"] != run_id for t in tasks)):
            raise SystemExit("Unexpected QA batch")
        if all(t["state"] not in ("queued", "running") for t in tasks):
            print("AI results awaiting human review", [(t["id"], t["state"]) for t in tasks])
            return 0 if all(t["state"] == "passed" for t in tasks) else 1
        time.sleep(5)
    raise SystemExit("Polling timed out. Check remaining tasks in SDLC before retrying.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for field in ("project", "node", "run_id"):
        parser.add_argument("--" + field.replace("_", "-"), type=int, required=True)
    parser.add_argument("--cases", type=int, nargs="+", required=True)
    parser.add_argument("--timeout", type=int, default=1800)
    raise SystemExit(run(**vars(parser.parse_args())))
