"""Deterministic mock provider — makes the whole loop testable without a network.

Directives understood in the *last* user message:

- ``mock:edit <path> <content>``   → write_file tool call (``\\n`` in content = newline)
- ``mock:shell <command>``         → shell tool call
- ``mock:ask <question>``          → ask_user tool call
- ``mock:memory <text>``           → memory add tool call
- ``mock:wfplan goal :: step | step`` → workflow_plan tool call
- ``mock:wfupdate s1 done note``    → workflow_update tool call (or JSON args)
- ``mock:wfadd s1 :: new step``     → workflow_update add_steps tool call
- ``mock:show <path>``             → answer with a ``MEDIA:<path>`` line (inline image test)
- ``mock:slow <seconds> <text>``   → streams ``text`` slowly for N seconds
- anything else                    → "Mock reply: <text>"

When the previous message is a tool result, the mock finishes the turn with a summary.
For reflection prompts (system contains ``[reflection]``) it returns JSON proposals built
from ``LEARN:`` / ``LEARN_USER:`` / ``SKILL: name | description`` lines in the transcript.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, AsyncIterator

from ..util import dumps, estimate_messages_tokens, estimate_tokens, new_id
from .base import ChatRequest, ProviderConfig, capture_request, capture_response, collect_completion


def json_loads_safe(raw: str) -> dict[str, Any]:
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError):
        return {}


def _last_user_text(messages: list[dict[str, Any]]) -> str:
    for m in reversed(messages):
        if m.get("role") == "user":
            content = m.get("content") or ""
            if isinstance(content, list):
                return "\n".join(
                    str(p.get("text") or "")
                    for p in content
                    if isinstance(p, dict) and p.get("type") == "text"
                ).strip()
            return str(content)
    return ""


def _mock_usage(req: ChatRequest, out_text: str) -> dict[str, int]:
    msgs = [{"content": req.system}] + list(req.messages)
    total = estimate_messages_tokens(msgs) + (estimate_tokens(dumps(req.tools)) if req.tools else 0)
    last_tokens = estimate_tokens(_last_user_text(req.messages) or "") + 8
    cached = max(0, total - last_tokens) if len(req.messages) > 1 else 0
    return {
        "input_tokens": total,
        "cached_tokens": min(cached, total),
        "output_tokens": estimate_tokens(out_text),
        "reasoning_tokens": 0,
    }


def _reflection_json(req: ChatRequest) -> str:
    """Build a reflection JSON proposal from LEARN:/LEARN_USER:/SKILL: lines."""
    transcript = "\n".join((m.get("content") or "") for m in req.messages if m.get("role") == "user")
    memory = []
    user = []
    skills = []
    seen_mem: set[str] = set()
    seen_user: set[str] = set()
    seen_skill: set[str] = set()
    for line in transcript.splitlines():
        m = re.search(r"LEARN_USER:\s*(.+)$", line)
        if m and m.group(1).strip() not in seen_user:
            seen_user.add(m.group(1).strip())
            user.append({"action": "add", "content": m.group(1).strip()})
            continue
        m = re.search(r"LEARN:\s*(.+)$", line)
        if m and m.group(1).strip() not in seen_mem:
            seen_mem.add(m.group(1).strip())
            memory.append({"action": "add", "content": m.group(1).strip()})
            continue
        m = re.search(r"SKILL:\s*(.+)$", line)
        if m:
            rest = m.group(1).strip()
            name, _, desc = rest.partition("|")
            name = name.strip()
            if name and name.lower() not in seen_skill:
                seen_skill.add(name.lower())
                skills.append(
                    {
                        "action": "create",
                        "name": name,
                        "description": (desc.strip() or f"Skill {name}"),
                        "category": "learned",
                        "body": f"# {name}\n\n{desc.strip() or 'Learned from a conversation.'}\n",
                    }
                )
    return json.dumps({"memory": memory, "user": user, "skills": skills}, ensure_ascii=False)


def _chunk_text(text: str, size: int = 12) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]


class MockClient:
    def __init__(self, cfg: ProviderConfig):
        self.cfg = cfg

    async def stream_chat(self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None) -> AsyncIterator[dict[str, Any]]:
        if capture is None:
            async for ev in self._stream_chat(model, req):
                yield ev
            return
        capture_request(capture, url=f"mock://{model.get('id') or 'mock'}", headers={}, body={
            "provider": "mock",
            "model": model.get("id"),
            "stream": True,
            "effort": req.effort,
            "max_tokens": req.max_tokens,
            "purpose": req.purpose,
            "system": req.system,
            "messages": req.messages,
            "tools": [t["function"]["name"] for t in req.tools],
        })
        events: list[dict[str, Any]] = []
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        async for ev in self._stream_chat(model, req):
            events.append(ev)
            if ev.get("type") == "text":
                text_parts.append(ev.get("text") or "")
            elif ev.get("type") == "reasoning":
                reasoning_parts.append(ev.get("text") or "")
            yield ev
        done = events[-1] if events and events[-1].get("type") == "done" else {}
        capture_response(capture, {
            "http_status": 200,
            "raw_events": events[:5000],
            "finish_reason": done.get("finish_reason"),
            "usage": done.get("usage"),
            "tool_calls": done.get("tool_calls") or [],
            "text": "".join(text_parts) or done.get("text") or "",
            "reasoning": "".join(reasoning_parts) or done.get("reasoning") or "",
        })

    async def _stream_chat(self, model: dict[str, Any], req: ChatRequest) -> AsyncIterator[dict[str, Any]]:
        delay = 0.004
        text = ""
        burst = False      # mock:burst  → deliver the whole answer as ONE text chunk (UI smooth-stream test)
        inline_chunk = 10  # chunk size for text deltas
        tool_calls: list[dict[str, Any]] = []
        finish_override: str | None = None  # mock:length / mock:empty testing hooks
        last_user = _last_user_text(req.messages)
        last = req.messages[-1] if req.messages else {"role": "user", "content": ""}
        user_texts = [_last_user_text([m]) for m in req.messages if m.get("role") == "user"]
        always_length = any(c.startswith("mock:always_length") for c in user_texts)
        always_empty = any(c.startswith("mock:always_empty") for c in user_texts)
        shell_dirs = [c[len("mock:always_shell ") :].strip() for c in user_texts if c.startswith("mock:always_shell ")]
        read_dirs = [c[len("mock:always_read ") :].strip() for c in user_texts if c.startswith("mock:always_read ")]

        if "[reflection]" in (req.system or ""):
            text = _reflection_json(req)
        elif req.purpose == "vision":
            has_img = any(
                isinstance(m.get("content"), list)
                and any(isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"])
                for m in req.messages
            )
            detail = re.sub(r"\s+", " ", last_user).strip()[:160]
            text = f"Mock vision analysis ({'image received' if has_img else 'no image'}): {detail}"
        elif "[compaction]" in (req.system or ""):
            # structured checkpoint template (see agent/compact.py COMPACT_SYSTEM)
            text = (
                "## Objective\n- Continue the task from the compacted earlier turns.\n\n"
                "## Requirements\n- (none)\n\n"
                "## Decisions\n- (none)\n\n"
                "## Work State\n### Completed\n- earlier turns summarized\n### Active\n- continue the task\n### Blocked\n- (none)\n\n"
                "## Next Move\n1. Continue with the latest user request.\n\n"
                "## Errors & Fixes\n- (none)\n\n"
                "## Relevant Files\n- (none)\n\n"
                "## Important Context\n- mock checkpoint summary"
            )
        elif "[skill-creator]" in (req.system or ""):
            seed = re.sub(r"\s+", " ", last_user).strip()
            slug = re.sub(r"[^a-z0-9]+", "-", seed.lower()).strip("-")[:32] or "new-skill"
            desc = (seed[:80] or "Skill drafted with the assistant").replace("`", "'")
            title = seed[:60] or "New skill"
            text = (
                "Here is a first draft of the skill — adjust it in the editor before saving.\n\n"
                "```skill\n---\n"
                f"name: {slug}\n"
                f"description: {desc}\n"
                "---\n"
                f"# {title}\n\n"
                "## When to use\nUse this skill when the user asks for this procedure.\n\n"
                "## Steps\n1. Understand the goal and check the relevant files.\n2. Follow the procedure step by step.\n3. Verify the result.\n\n"
                "## Pitfalls\n- Keep the steps concrete and verifiable.\n"
                "```"
            )
        elif req.purpose == "title":
            raw = re.sub(r"\s+", " ", last_user).strip()
            text = "Mock: " + (raw[:36] + ("…" if len(raw) > 36 else "") if raw else "New task")
        elif req.purpose == "subagent":
            # the runtime appends "\n\n## Additional context\n…" to the brief; mock directives
            # read only the actual brief so the context doesn't leak into paths/results
            prompt = last_user.split("\n\n## Additional context", 1)[0].strip()
            if any(c.startswith("mock:cut ") for c in user_texts):
                if last_user.startswith("Your reply was cut off"):
                    text = "part2"
                else:
                    text = "part1"
                    finish_override = "length"
            elif prompt.startswith("mock:sleep "):
                rest = prompt[len("mock:sleep ") :]
                secs_raw, _, label = rest.partition(" ")
                try:
                    secs = max(0.0, min(30.0, float(secs_raw)))
                except ValueError:
                    secs = 0.0
                await asyncio.sleep(secs)
                text = "Subagent result: " + (label.strip() or "slept")
            elif prompt.startswith("mock:child_write "):
                path = prompt[len("mock:child_write ") :].strip() or "child.txt"
                if last.get("role") == "tool":
                    text = f"Subagent result: wrote {path}"
                else:
                    tool_calls = [{"id": new_id("call", 4), "name": "write_file", "arguments": dumps({"path": path, "content": "subagent was here\n"})}]
            elif prompt.startswith("mock:child_nested "):
                text = "Subagent result: " + prompt
                if last.get("role") == "tool":
                    text = "Subagent result: nested tool error observed"
                else:
                    tool_calls = [{"id": new_id("call", 4), "name": "subagent", "arguments": dumps({"description": "nested", "prompt": "should not run"})}]
            else:
                text = "Subagent result: " + re.sub(r"\s+", " ", prompt)[:240]
        elif shell_dirs:
            # loop tests: keep issuing the same shell call while tools are offered; during the
            # tool-free wrap-up step (tools=[]) answer with text instead
            if req.tools:
                tool_calls = [{"id": new_id("call", 4), "name": "shell", "arguments": dumps({"command": shell_dirs[0]})}]
            else:
                text = "Step budget wrap-up: work summarized without tools."
        elif read_dirs:
            if req.tools:
                tool_calls = [{"id": new_id("call", 4), "name": "read_file", "arguments": dumps({"path": read_dirs[0]})}]
            else:
                text = "Step budget wrap-up: work summarized without tools."
        elif always_length:
            text = "This answer was cut off by the output limit"
            finish_override = "length"
        elif always_empty:
            text = ""
        elif last.get("role") == "user" and last_user.startswith("mock:reads "):
            paths = [p.strip() for p in last_user[len("mock:reads ") :].split("|") if p.strip()]
            tool_calls = [
                {"id": new_id("call", 4), "name": "read_file", "arguments": dumps({"path": p})}
                for p in paths
            ]
        elif last.get("role") == "user" and last_user.startswith("mock:subagents "):
            rest = last_user[len("mock:subagents ") :].strip()
            count_raw, _, prompt = rest.partition(" ")
            try:
                count = max(1, min(10, int(count_raw)))
            except ValueError:
                count = 1
            prompt = prompt.strip() or "do the delegated task"
            tool_calls = [
                {
                    "id": new_id("call", 4),
                    "name": "subagent",
                    "arguments": dumps({"description": f"Subtask {i + 1}", "prompt": f"{prompt} #{i + 1}"}),
                }
                for i in range(count)
            ]
        elif last.get("role") == "user" and last_user.startswith("mock:subagent "):
            prompt = last_user[len("mock:subagent ") :].strip() or "do the delegated task"
            tool_calls = [
                {
                    "id": new_id("call", 4),
                    "name": "subagent",
                    "arguments": dumps({"description": "Delegated task", "prompt": prompt, "context": "Mock context line."}),
                }
            ]
        elif last.get("role") == "user" and last_user.startswith("mock:length "):
            text = last_user[len("mock:length ") :].strip() or "partial answer"
            finish_override = "length"
        elif last.get("role") == "user" and last_user.startswith("mock:empty"):
            text = ""
        elif last.get("role") == "user" and last_user.startswith("mock:verifyflow "):
            path = last_user[len("mock:verifyflow ") :].strip() or "flow.py"
            tool_calls = [{"id": new_id("call", 4), "name": "write_file", "arguments": dumps({"path": path, "content": "value = 1\n"})}]
        elif last_user.startswith("mock:verifyflow ") and last.get("role") == "tool":
            if last.get("tool_name") == "write_file":
                tool_calls = [{"id": new_id("call", 4), "name": "shell", "arguments": dumps({"command": "python3 -m compileall -q ."})}]
            else:
                text = "Implemented and verified."
        elif last.get("role") == "user" and last_user.startswith("mock:vision "):
            rest = last_user[len("mock:vision ") :].split("<workflow-status>")[0].strip()
            path, _, question = rest.partition("::")
            tool_args: dict[str, Any] = {"image_url": path.strip()}
            if question.strip():
                tool_args["question"] = question.strip()
            tool_calls = [{"id": new_id("call", 4), "name": "vision_analyze", "arguments": dumps(tool_args)}]
        elif last.get("role") == "tool" and last.get("tool_name") == "vision_analyze" and "mock:vision " in str(
            ("\n".join(user_texts))
        ):
            preview = re.sub(r"\s+", " ", last.get("content") or "").strip()[:240]
            text = f"Vision result used: {preview}"
        elif last.get("role") == "tool" and last.get("tool_name") == "process_manage":
            preview = re.sub(r"\s+", " ", last.get("content") or "").strip()[:240]
            text = f"Background process managed: {preview}"
        elif last.get("role") == "user" and last_user.startswith("mock:bg "):
            cmd = last_user[len("mock:bg ") :].split("<workflow-status>")[0].strip()
            tool_calls = [{"id": new_id("call", 4), "name": "shell", "arguments": dumps({"command": cmd, "background": True})}]
        elif last.get("role") == "tool" and last.get("tool_name") == "shell" and "mock:bgwait " in str(
            ("\n".join(user_texts))
        ):
            m = re.search(r"process_id:\s*(\S+)", last.get("content") or "")
            if m:
                tool_calls = [{"id": new_id("call", 4), "name": "process_manage", "arguments": dumps({"action": "wait", "process_id": m.group(1), "timeout_ms": 5000})}]
            else:
                text = "Background start failed: " + re.sub(r"\s+", " ", last.get("content") or "").strip()[:160]
        elif last.get("role") == "user" and last_user.startswith("mock:bgwait "):
            cmd = last_user[len("mock:bgwait ") :].split("<workflow-status>")[0].strip()
            tool_calls = [{"id": new_id("call", 4), "name": "shell", "arguments": dumps({"command": cmd, "background": True})}]
        elif last.get("role") == "tool":
            preview = re.sub(r"\s+", " ", last.get("content") or "").strip()[:160]
            text = f"Done — {last.get('tool_name') or 'tool'}: {preview}"
        elif last_user.startswith("mock:show "):
            path = last_user[len("mock:show ") :].split("<workflow-status>")[0].strip()
            text = f"Here is the image.\nMEDIA:{path}"
        elif last_user.startswith("mock:wfplan "):
            rest = last_user[len("mock:wfplan "):].split("<workflow-status>")[0].strip()
            goal, _, steps_raw = rest.partition("::")
            steps = [{"title": s.strip()} for s in steps_raw.split("|") if s.strip()]
            tool_calls = [{"id": new_id("call", 4), "name": "workflow_plan", "arguments": dumps({"goal": goal.strip() or "Task plan", "steps": steps})}]
        elif last_user.startswith("mock:wfupdate "):
            rest = last_user[len("mock:wfupdate "):].split("<workflow-status>")[0].strip()
            if rest.startswith("{"):
                args = json_loads_safe(rest)
                tool_calls = [{"id": new_id("call", 4), "name": "workflow_update", "arguments": dumps(args)}]
            else:
                parts = rest.split(None, 2)
                args: dict[str, Any] = {}
                if parts:
                    args["step_id"] = parts[0]
                if len(parts) > 1:
                    args["status"] = parts[1]
                if len(parts) > 2:
                    args["note"] = parts[2]
                tool_calls = [{"id": new_id("call", 4), "name": "workflow_update", "arguments": dumps(args)}]
        elif last_user.startswith("mock:wfadd "):
            rest = last_user[len("mock:wfadd "):].split("<workflow-status>")[0].strip()
            after, _, steps_raw = rest.partition("::")
            steps = [{"title": s.strip()} for s in steps_raw.split("|") if s.strip()]
            args = {"add_steps": steps}
            after = after.strip()
            if after and after != "-":
                args["insert_after"] = after
            tool_calls = [{"id": new_id("call", 4), "name": "workflow_update", "arguments": dumps(args)}]
        elif last_user.startswith("mock:edit "):
            rest = last_user[len("mock:edit ") :]
            path, _, content = rest.partition(" ")
            content = content.replace("\\n", "\n")
            if content and not content.endswith("\n"):
                content += "\n"
            tool_calls = [{"id": new_id("call", 4), "name": "write_file", "arguments": dumps({"path": path.strip(), "content": content})}]
        elif last_user.startswith("mock:shell "):
            tool_calls = [{"id": new_id("call", 4), "name": "shell", "arguments": dumps({"command": last_user[len("mock:shell ") :].strip()})}]
        elif last_user.startswith("mock:ask "):
            tool_calls = [{"id": new_id("call", 4), "name": "ask_user", "arguments": dumps({"question": last_user[len("mock:ask ") :].strip()})}]
        elif last_user.startswith("mock:memory "):
            tool_calls = [
                {
                    "id": new_id("call", 4),
                    "name": "memory",
                    "arguments": dumps({"operations": [{"action": "add", "target": "memory", "content": last_user[len("mock:memory ") :].strip()}]}),
                }
            ]
        elif last_user.startswith("mock:burst "):
            text = last_user[len("mock:burst "):]
            if text.startswith("mock:reason "):
                text = text[len("mock:reason "):]
            burst = True
        elif last_user.startswith("mock:inline "):
            # mock:inline <thinking> | <answer> → streamed as inline <think>…</think> in the content channel
            rest = last_user[len("mock:inline "):]
            think, _, answer = rest.partition("|")
            text = f"<think>{think.strip()}</think>{answer.strip()}"
            inline_chunk = 7
        elif last_user.startswith("mock:slow "):
            rest = last_user[len("mock:slow ") :]
            secs_raw, _, body = rest.partition(" ")
            try:
                secs = float(secs_raw)
            except ValueError:
                secs = 1.0
            reasoning = "Thinking about the request." if body.startswith("mock:reason ") else ""
            if reasoning:
                body = body[len("mock:reason ") :]
            text = body or "Working…"
            if reasoning:
                rchunks = _chunk_text(reasoning, 4)
                rdelay = max(0.01, (secs * 0.4) / max(1, len(rchunks)))
                for c in rchunks:
                    await asyncio.sleep(rdelay)
                    yield {"type": "reasoning", "text": c}
            chunks = _chunk_text(text, 4)
            delay = max(0.01, ((secs * 0.6) if reasoning else secs) / max(1, len(chunks)))
            for c in chunks:
                await asyncio.sleep(delay)
                yield {"type": "text", "text": c}
            yield {"type": "done", "finish_reason": "stop", "usage": _mock_usage(req, text), "tool_calls": [], "text": text, "reasoning": reasoning}
            return
        else:
            # the continuation nudge becomes the newest user message; the always_* flags above
            # are computed over the whole transcript so they still match
            clean = last_user.strip()
            text = "Mock reply: " + (clean[:500] if clean else "(empty)")

        # Emit optional reasoning for realistic streaming UI in tests.
        reasoning = "Thinking about the request." if ("mock:reason " in last_user) else ""

        if reasoning:
            for c in _chunk_text(reasoning, 8):
                await asyncio.sleep(delay)
                yield {"type": "reasoning", "text": c}

        if tool_calls:
            for tc in tool_calls:
                args = tc["arguments"]
                pieces = _chunk_text(args, 24)
                yield {"type": "tool_call_delta", "index": 0, "arguments_delta": ""}
                for piece in pieces:
                    await asyncio.sleep(delay)
                    yield {"type": "tool_call_delta", "index": 0, "arguments_delta": piece}
            yield {
                "type": "done",
                "finish_reason": "tool_calls",
                "usage": _mock_usage(req, json.dumps(tool_calls)),
                "tool_calls": tool_calls,
                "text": "",
                "reasoning": reasoning,
            }
            return

        if burst:
            await asyncio.sleep(0.15)  # leave a visible live window before the single big chunk lands
            yield {"type": "text", "text": text}
        else:
            for c in _chunk_text(text, inline_chunk):
                await asyncio.sleep(delay)
                yield {"type": "text", "text": c}

        yield {
            "type": "done",
            "finish_reason": finish_override or "stop",
            "usage": _mock_usage(req, text),
            "tool_calls": [],
            "text": text,
            "reasoning": reasoning,
        }

    async def complete(self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None) -> dict[str, Any]:
        return await collect_completion(self.stream_chat(model, req, capture=capture))
