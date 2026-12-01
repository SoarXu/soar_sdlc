"""Build Bug fields from the chosen immutable execution snapshot."""


def _escape_text(value) -> str:
    return (str(value or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#39;"))


def _execution_cell_html(value, rich_content) -> str:
    return str(value or "") if rich_content else _escape_text(value).replace("\n", "<br>")


def _rows(execution):
    rows = execution.steps_result_json if isinstance(execution.steps_result_json, list) else []
    return [row for row in rows if isinstance(row, dict)]


def build_reproduce_steps(test_case, execution) -> str:
    rows = _rows(execution)
    lines = ["<p>[步骤]</p>", "<ol>"]
    lines.extend(f"<li>{_execution_cell_html(row.get('step'), row.get('rich_content'))}</li>" for row in rows)
    lines.extend(["</ol>", "<p>[结果]</p>", "<ol>"])
    lines.extend(f"<li>{_escape_text(row.get('result') or '-')} {_escape_text(row.get('actual'))}</li>" for row in rows)
    lines.extend(["</ol>", "<p>[期望]</p>", "<ol>"])
    lines.extend(f"<li>{_execution_cell_html(row.get('expected'), row.get('rich_content'))}</li>" for row in rows)
    lines.append("</ol>")
    if not rows and test_case.expected_result:
        lines.append(f"<p>{test_case.expected_result}</p>")
    return "".join(lines)


def build_expected_result(test_case, execution) -> str | None:
    values = [_execution_cell_html(row.get("expected"), row.get("rich_content"))
              for row in _rows(execution) if row.get("expected")]
    return "<br>".join(values) if values else test_case.expected_result


def build_actual_result(execution) -> str | None:
    rows = _rows(execution)
    if any(isinstance(row.get("actual_html"), str) and row["actual_html"].strip() for row in rows):
        values = [row["actual_html"] if isinstance(row.get("actual_html"), str) and row["actual_html"].strip()
                  else _escape_text(row.get("actual")).replace("\n", "<br>") for row in rows]
        return "<br>".join(value for value in values if value)
    values = [str(row["actual"]) for row in rows if row.get("actual")]
    return "\n".join(values) if values else execution.result
