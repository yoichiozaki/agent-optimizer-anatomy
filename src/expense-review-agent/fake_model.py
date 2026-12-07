"""Scripted stand-in for the Responses API, used by local smoke tests (AGENT_FAKE_MODEL=1).

It never calls Azure: it reads the report, looks up the applicant, and answers
with a fixed verdict, which is enough to exercise the server, the tool loop, and
the observation events without spending tokens.
"""

from __future__ import annotations

import json
import re
import uuid


class FakeResponsesClient:
    def create(self, **kwargs) -> dict:
        items = kwargs["input"]
        outputs = [i for i in items if isinstance(i, dict) and i.get("type") == "function_call_output"]
        user_text = next((i["content"] for i in items if isinstance(i, dict) and i.get("role") == "user"), "")
        usage = {"input_tokens": 900 + 300 * len(outputs), "output_tokens": 40,
                 "total_tokens": 940 + 300 * len(outputs),
                 "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}

        if not outputs:
            match = re.search(r"EXP-\d{4}-\d{4}", user_text)
            return self._call("get_expense_report", {"report_id": match.group(0) if match else ""}, usage)
        if len(outputs) == 1:
            report = json.loads(outputs[0]["output"])
            return self._call("get_employee", {"employee_id": report.get("employee_id", "")}, usage)
        text = "判定: 承認\n違反明細: なし\n精算可能額: 0円\n承認者: 課長"
        return {"id": f"resp_fake_{uuid.uuid4().hex[:8]}", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": text}]}], "output_text": text,
            "usage": usage}

    @staticmethod
    def _call(name: str, arguments: dict, usage: dict) -> dict:
        return {"id": f"resp_fake_{uuid.uuid4().hex[:8]}", "output": [{
            "type": "function_call", "call_id": f"call_{uuid.uuid4().hex[:8]}", "name": name,
            "arguments": json.dumps(arguments, ensure_ascii=False)}], "usage": usage}
