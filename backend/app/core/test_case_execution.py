from html import escape


def calculate_execution_result(steps_result: dict | list | None) -> str:
    rows = steps_result if isinstance(steps_result, list) else []
    values = [row.get("result") for row in rows if isinstance(row, dict)]
    if "failed" in values:
        return "failed"
    if "blocked" in values:
        return "blocked"
    if values and all(value == "ignored" for value in values):
        return "ignored"
    return "passed"


def test_run_execution_steps(steps_content, steps_json, expected_result, result, remark) -> list[dict]:
    """A run provides one overall result, not individual step outcomes."""
    legacy = steps_json if isinstance(steps_json, list) else []
    step = steps_content or "<br>".join(
        escape(str(row.get("step") or "")) for row in legacy if isinstance(row, dict)
    ) or "测试单整体执行"
    expected = expected_result or "<br>".join(
        escape(str(row.get("expected") or "")) for row in legacy if isinstance(row, dict)
    )
    return [{"step": step, "expected": expected, "rich_content": True, "result": result, "actual": remark or ""}]
