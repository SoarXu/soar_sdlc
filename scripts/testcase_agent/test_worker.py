"""Exercise the real TestCaseAgent Flask API and browser without model calls or business data."""
import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch

import worker


class Demo(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<h1>Automation smoke test</h1>")


def main():
    with tempfile.TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), Demo) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        os.environ.update(TESTCASE_DB_PATH=str(Path(tmp)/"test.db"), TESTCASE_REPORTS_DIR=tmp,
                          DEEPSEEK_API_KEY="local-only", DEEPSEEK_BASE_URL="http://127.0.0.1:1/v1")
        sys.path.insert(0, os.environ["TESTCASE_AGENT_HOME"])
        import mcp_client_deepseek as agent
        origin = f"http://127.0.0.1:{server.server_port}"

        async def scripted(self, session, source, request_id=None):
            await session.call_tool("browser_navigate", {"url": origin})
            page = await session.call_tool("browser_snapshot", {})
            assert "Automation smoke test" in str(page)
            data = agent.execution_results[request_id]
            data.update(steps=[{"description": "Open local fixture", "status": "success", "result": "OK"}],
                        progress={"total": 1, "current": 1, "percent": 100}, passed=True)
            agent.mark_result_finished(data, "completed")

        task = dict(test_case="Open " + origin, browser_mode="headless")
        with patch.object(agent.MCPTestAgent, "execute_single_test_case", scripted):
            worker.configure_browser(agent, origin)
            result = asyncio.run(worker.run_case(agent, task, lambda _: None))
        assert result["state"] == "passed" and result["request_id"]
        assert worker.summarize({"status":"completed", "passed":True, "steps":[]})["state"] == "blocked"
        assert worker.summarize({"status":"error", "passed":False})["state"] == "blocked"
        assert worker.summarize({"status":"aborted", "steps":[{"status":"error"}]})["state"] == "review"
        server.shutdown()
        print("Browser, Flask contract and report mapping passed")


if __name__ == "__main__":
    main()
