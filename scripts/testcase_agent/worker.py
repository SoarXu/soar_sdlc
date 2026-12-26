"""Project-scoped pull worker. Run with the TestCaseAgent Python environment."""
import asyncio
import contextlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request, ProxyHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def post(path, body):
    base = os.environ.get("SDLC_AGENT_API", "http://127.0.0.1:8011").rstrip("/")
    url = urlsplit(base)
    if url.scheme != "https" and not (url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1")):
        raise ValueError("Use HTTPS outside localhost")
    req = Request(base + "/api/v1/automation" + path, data=json.dumps(body).encode(),
                  headers={"Content-Type": "application/json", "X-Agent-Token": os.environ["SDLC_AGENT_TOKEN"]})
    with build_opener(NoRedirect(), ProxyHandler({})).open(req, timeout=10) as res:
        return json.load(res)


def clean(value, size=2000):
    text = str(value or "")
    text = re.sub(r"(?i)(bearer\s+|(?:password|token|密码|api[_-]?key)\s*[:=：]\s*)\S+", r"\1***", text)
    return text[:size]


def summarize(data):
    status = data.get("status")
    steps = [{"description": clean(s.get("description")), "expected": clean(s.get("expected_result")),
              "status": clean(s.get("status"), 30), "actual": clean(s.get("result"))}
             for s in data.get("steps", [])[:100]]
    progress = data.get("progress", {})
    if status in ("running", "queued"):
        state = "running"
    elif (status == "completed" and data.get("passed") is True and steps
          and len(steps) == len(data["steps"]) == progress.get("total")
          and all(s["status"] == "success" for s in steps)):
        state = "passed"
    elif status in ("completed", "aborted", "failed") and steps:
        state = "review"
    else:
        state = "blocked"
    return dict(state=state, progress=progress.get("percent", 0), steps=steps,
                request_id=data.get("request_id", ""), message=clean(data.get("error"), 1000))


async def run_case(module, task, write):
    # Call the existing Flask contract in process. No public Agent port or shared browser session.
    client = module.app.test_client()
    response = client.post("/api/execute", json={"test_case": task["test_case"], "browser_mode": task["browser_mode"]})
    if response.status_code != 202:
        raise RuntimeError("Agent rejected test case")
    rid, source, mode = module.execution_queue.get_nowait()
    assert rid == response.json["request_id"]
    agent = module.MCPTestAgent()
    agent.auto_close_browser = True
    agent.intent_cache_path = None
    job = asyncio.create_task(agent.connect_to_mcp_server(test_case_text=source, request_id=rid, browser_mode=mode))
    try:
        while not job.done():
            await asyncio.wait([job], timeout=2)
            if not job.done():
                partial = summarize(client.get("/api/result/" + rid).json)
                write({**partial, "state": "running"})
        await job
        final = summarize(client.get("/api/result/" + rid).json)
        if final["state"] == "running":
            raise RuntimeError("No final result")
        return final
    finally:
        if not job.done():
            job.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await job


def child():
    task = json.load(sys.stdin)
    root = Path(os.environ["TESTCASE_AGENT_HOME"]).resolve()
    sys.path.insert(0, str(root))
    os.environ.update(TESTCASE_DB_PATH=str(Path.cwd() / "cases.db"), TESTCASE_REPORTS_DIR=str(Path.cwd()))
    import mcp_client_deepseek as agent
    configure_browser(agent, task["target"])

    def write(result):
        Path("next.json").write_text(json.dumps(result), encoding="utf8")
        Path("next.json").replace("progress.json")

    write(asyncio.run(run_case(agent, task, write)))


def configure_browser(agent, target):
    original = agent.build_mcp_args
    parameters = agent.ServerParams
    url = urlsplit(target)

    def browser_parameters(**kwargs):
        # TestCaseAgent loads its model credentials from .env before spawning MCP.
        kwargs["env"] = {k: v for k, v in kwargs["env"].items()
                         if k.upper() in SYSTEM_KEYS or k.upper().startswith("PLAYWRIGHT_")}
        return parameters(**kwargs)

    def args(chrome, mode):
        values = original(chrome, mode) + ["--isolated", "--allowed-origins", f"{url.scheme}://{url.netloc}"]
        if os.getenv("QA_STORAGE_STATE"):
            values.extend(["--storage-state", os.environ["QA_STORAGE_STATE"]])
        return values

    agent.build_mcp_args = args
    agent.ServerParams = browser_parameters


SYSTEM_KEYS = {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "HOME", "USERPROFILE",
               "APPDATA", "LOCALAPPDATA", "COMSPEC", "PATHEXT"}


def execute(task):
    path = f"/tasks/{task['id']}/progress"
    if task["target"].rstrip("/") != os.environ["QA_TARGET"].rstrip("/"):
        post(path, dict(state="blocked", progress=0, message="节点与项目的目标地址不一致"))
        return
    with tempfile.TemporaryDirectory() as tmp:
        # The child/MCP process never receives the worker token.
        allowed = SYSTEM_KEYS | {"TESTCASE_AGENT_HOME", "QA_STORAGE_STATE", "PLAYWRIGHT_MCP_COMMAND",
                                 "PLAYWRIGHT_MCP_ARGS", "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"}
        env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
        result = dict(state="running", progress=0)
        start = time.monotonic()
        with subprocess.Popen([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), "--child"],
                              cwd=tmp, env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL) as proc:
            try:
                proc.stdin.write(json.dumps(task).encode())
                proc.stdin.close()
                while True:
                    finished = proc.poll() is not None
                    report = Path(tmp) / "progress.json"
                    if report.exists():
                        result = json.loads(report.read_text(encoding="utf8"))
                    if finished:
                        if proc.returncode or result["state"] == "running":
                            result.update(state="blocked", message="执行器异常，请检查模型、浏览器及 MCP 配置")
                        break
                    if time.monotonic() - start > 600:
                        result.update(state="blocked", message="执行超过 10 分钟，需核对测试环境")
                        break
                    post(path, {**result, "state": "running"})
                    time.sleep(3)
            finally:
                if proc.poll() is None:
                    if os.name == "nt":
                        subprocess.run(["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    if proc.poll() is None:
                        proc.terminate()
                    proc.wait(10)
        post(path, result)


def main():
    if not (Path(os.environ["TESTCASE_AGENT_HOME"]) / "mcp_client_deepseek.py").is_file():
        raise SystemExit("Invalid TESTCASE_AGENT_HOME")
    if not os.getenv("SDLC_AGENT_TOKEN") or not os.getenv("QA_TARGET"):
        raise SystemExit("Set SDLC_AGENT_TOKEN and QA_TARGET")
    while True:
        try:
            task = post("/claim", {})
            if task:
                execute(task)
                continue
        except HTTPError as exc:
            if exc.code in (401, 403):
                raise SystemExit("Node access revoked")
            print("Task unavailable", exc.code, flush=True)
        except (OSError, ValueError):
            print("Connection or worker failure", flush=True)
        time.sleep(5)


if __name__ == "__main__":
    if "--child" in sys.argv:
        child()
    else:
        main()
