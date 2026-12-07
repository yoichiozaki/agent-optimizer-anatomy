"""Expense review agent: an optimizer-ready hosted agent (Responses protocol, bring-your-own code).

The agent reviews an expense report with read-only mock tools. Everything it can
see about the Agent Optimizer (environment, config resolution, incoming requests,
model calls, tool calls) is recorded through observe.Observer.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import os
import re
import time

from azure.ai.agentserver.responses import (
    CreateResponse,
    ResponseContext,
    ResponseEventStream,
    ResponsesAgentServerHost,
    ResponsesServerOptions,
)
from azure.ai.agentserver.responses.models import (
    ResponseUsage,
    ResponseUsageInputTokensDetails,
    ResponseUsageOutputTokensDetails,
)

import expense_tools
from agent_loop import AgentLoop, ToolExecutor
from config_bundle import load_bundle
from observe import Observer, sha256

logging.basicConfig(level=logging.INFO)

# Header values worth keeping. Anything else is recorded by name only.
SAFE_HEADERS = (
    "x-request-id",
    "x-agent-session-id",
    "x-agent-foundry-call-id",
    "x-ms-client-request-id",
    "apim-request-id",
    "traceparent",
    "user-agent",
)
HASHED_HEADERS = ("x-agent-user-id",)
_http_request: contextvars.ContextVar[dict] = contextvars.ContextVar("http_request", default={})

observer = Observer()
bundle = load_bundle(observer)


def _make_client():
    if os.environ.get("AGENT_FAKE_MODEL") == "1":
        from fake_model import FakeResponsesClient

        return FakeResponsesClient()
    from azure.ai.projects import AIProjectClient
    from azure.identity import DefaultAzureCredential

    endpoint = os.environ.get("FOUNDRY_PROJECT_ENDPOINT") or os.environ.get("AZURE_AI_PROJECT_ENDPOINT")
    if not endpoint:
        raise OSError("FOUNDRY_PROJECT_ENDPOINT or AZURE_AI_PROJECT_ENDPOINT must be set.")
    return AIProjectClient(endpoint=endpoint, credential=DefaultAzureCredential()).get_openai_client().responses


client = _make_client()
executor = ToolExecutor(expense_tools.TOOLS, bundle.skills, observer)


class HeaderCaptureMiddleware:
    """Pure ASGI middleware that records the platform headers on each POST .../responses."""

    def __init__(self, app, recorder: Observer) -> None:
        self.app = app
        self.recorder = recorder

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope.get("type") == "http" else ""
        if scope.get("method") != "POST" or not path.rstrip("/").endswith("responses"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        picked = {name: headers[name] for name in SAFE_HEADERS if name in headers}
        picked.update({name: sha256(headers[name])[:12] for name in HASHED_HEADERS if name in headers})
        token = _http_request.set({"path": path, "headers": picked, "header_names": sorted(headers)})
        self.recorder.emit("http_request", path=path, headers=picked, header_names=sorted(headers),
                           query_string=scope.get("query_string", b"").decode("latin-1"))
        try:
            await self.app(scope, receive, send)
        finally:
            _http_request.reset(token)


app = ResponsesAgentServerHost(options=ResponsesServerOptions(default_fetch_history_count=20))
app.add_middleware(HeaderCaptureMiddleware, recorder=observer)


def _history_items(history) -> list[dict]:
    items: list[dict] = []
    for item in history or []:
        for content in item.get("content") or []:
            text = content.get("text")
            if content.get("type") == "output_text" and text:
                items.append({"role": "assistant", "content": text})
            elif content.get("type") == "input_text" and text:
                items.append({"role": "user", "content": text})
    return items


def _request_snapshot(request: CreateResponse) -> dict:
    as_dict = getattr(request, "as_dict", None)
    data = as_dict() if callable(as_dict) else dict(request or {})
    data.pop("input", None)
    return data


@app.response_handler
async def handler(request: CreateResponse, context: ResponseContext, _cancellation_signal: asyncio.Event):
    started = time.perf_counter()
    user_text = await context.get_input_text() or ""
    history = _history_items(await context.get_history())
    http = _http_request.get()
    report_id = re.search(r"EXP-\d{4}-\d{4}", user_text)
    token = observer.bind_request(
        response_id=context.response_id,
        request_id=http.get("headers", {}).get("x-request-id"),
        session_header=http.get("headers", {}).get("x-agent-session-id"),
        call_id=context.platform_context.call_id,
        query_sha=sha256(user_text)[:12],
    )
    try:
        request_data = _request_snapshot(request)
        observer.emit(
            "request_start",
            payload={"query": user_text, "request": request_data},
            report_id=report_id.group(0) if report_id else "",
            query_chars=len(user_text),
            history_items=len(history),
            conversation_id=context.conversation_id,
            previous_response_id=request_data.get("previous_response_id"),
            request_keys=sorted(request_data),
            request_metadata=request_data.get("metadata"),
            client_headers=context.client_headers,
            query_parameters=context.query_parameters,
        )
        loop = AgentLoop(
            client=client,
            model=bundle.model,
            instructions=bundle.composed_instructions,
            tools=bundle.responses_tools,
            temperature=bundle.temperature,
            executor=executor,
            observer=observer,
        )
        run_context = contextvars.copy_context()
        try:
            result = await asyncio.get_running_loop().run_in_executor(None, run_context.run, loop.run, user_text,
                                                                      history)
        except Exception as exc:
            observer.emit("request_error", error=repr(exc)[:2000],
                          elapsed_ms=round((time.perf_counter() - started) * 1000, 1))
            raise
        observer.emit(
            "request_end",
            payload={"answer": result.text},
            rounds=result.rounds,
            tool_calls=result.tool_calls,
            tools_used=result.tools_used,
            stop_reason=result.stop_reason,
            answer_sha=sha256(result.text)[:12],
            answer_chars=len(result.text),
            elapsed_ms=round((time.perf_counter() - started) * 1000, 1),
            **{f"usage_{k}": v for k, v in vars(result.usage).items()},
        )
    finally:
        observer.reset_request(token)
        observer.flush()

    usage = ResponseUsage(
        input_tokens=result.usage.input_tokens,
        output_tokens=result.usage.output_tokens,
        total_tokens=result.usage.total_tokens,
        input_tokens_details=ResponseUsageInputTokensDetails(cached_tokens=result.usage.cached_tokens),
        output_tokens_details=ResponseUsageOutputTokensDetails(reasoning_tokens=result.usage.reasoning_tokens),
    )
    stream = ResponseEventStream(response_id=context.response_id, request=request)

    async def events():
        yield stream.emit_created()
        yield stream.emit_in_progress()
        message = stream.add_output_item_message()
        yield message.emit_added()
        text_content = message.add_text_content()
        yield text_content.emit_added()
        yield text_content.emit_delta(result.text)
        yield text_content.emit_text_done(result.text)
        yield text_content.emit_done()
        yield message.emit_done()
        yield stream.emit_completed(usage=usage)

    return events()


if __name__ == "__main__":
    observer.emit("server_start", model=bundle.model, source=bundle.source)
    observer.flush()
    app.run()
