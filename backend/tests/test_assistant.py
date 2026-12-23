"""The AI assistant: reading tools, proposals that only change data after the person confirms, the person's role,
error handling and the audit trail. The language model is replaced by a scripted fake, so the tests say what the
application does with an answer — not what a model happens to say."""

import json

import httpx
import pytest
from conftest import new_item
from sqlalchemy import select
from test_functional import Product

from almlight.core.config import get_settings
from almlight.core.errors import ValidationFailed
from almlight.modules.assistant import llm, tools


class FakeModel:
    """Answers a scripted list of replies and records what it was asked."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen: list[list[dict]] = []
        self.tools: list[list[dict]] = []

    def __call__(self, messages, tools=None, **kw):
        self.seen.append(messages)
        self.tools.append(tools or [])
        if not self.replies:
            return llm.Reply(content="(no further answer)")
        return self.replies.pop(0)

    @property
    def tool_names(self) -> set[str]:
        return {t["function"]["name"] for t in (self.tools[-1] if self.tools else [])}


TOOL_SCHEMA = {"type": "function", "function": {"name": "search_items", "description": "Find items",
                                               "parameters": {"type": "object", "properties": {}}}}


def call(name, args, cid="c1"):
    return llm.Reply(tool_calls=[llm.ToolCall(id=cid, name=name, arguments=args)])


@pytest.fixture
def configured(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "azure_openai_endpoint", "https://example.invalid")
    monkeypatch.setattr(s, "azure_openai_api_key", "k")
    monkeypatch.setattr(s, "azure_openai_deployment", "gpt-test")
    monkeypatch.setattr(s, "assistant_api", "auto")
    llm._quirks.clear()  # what a deployment needs is learned per process
    llm._OLLAMA_CACHE.update(at=0.0, models=[])
    return s


def model(monkeypatch, *replies) -> FakeModel:
    fake = FakeModel(*replies)
    monkeypatch.setattr(llm, "chat", fake)
    return fake


def thread_of(api, project) -> str:
    return api.post(f"/projects/{project}/assistant/threads", expect=201)["id"]


def test_assistant_is_off_until_it_is_configured(team, project):
    c = team["contributor"]
    info = c.get(f"/projects/{project}/assistant")
    assert info["enabled"] is False and info["model"] is None and info["threads"] == []
    tid = thread_of(c, project)
    err = c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "Hello?"}, expect=422)
    assert "not configured" in err["error"]["message"]


def test_it_answers_from_the_project_with_its_tools(team, project, configured, monkeypatch, db):
    c = team["contributor"]
    new_item(c, project, "system_requirement", "Measure gauge pressure 0-10 bar")
    new_item(c, project, "system_requirement", "Withstand vibration")
    fake = model(monkeypatch,
                 call("search_items", {"types": ["system_requirement"], "limit": 10}),
                 llm.Reply(content="The project has 2 system requirements.", usage={"total_tokens": 42}))
    tid = thread_of(c, project)
    out = c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "How many requirements?"})

    assert [m["role"] for m in out["messages"]] == ["user", "assistant", "tool", "assistant"]
    assert out["messages"][-1]["content"] == "The project has 2 system requirements."
    assert out["pending"] == [] and out["title"] == "How many requirements?"
    found = json.loads(out["messages"][2]["content"])
    assert found["total"] == 2 and {i["title"] for i in found["items"]} == {"Measure gauge pressure 0-10 bar",
                                                                           "Withstand vibration"}
    assert found["filter"] == {"types": ["system_requirement"]}
    assert out["messages"][2]["meta"] == {"call_id": "c1", "name": "search_items", "ok": True}
    # the model was given the project in its system prompt, the question, and then the tool answer
    assert fake.seen[0][0]["role"] == "system" and f"project {project}" in fake.seen[0][0]["content"]
    assert "role there is contributor" in fake.seen[0][0]["content"]
    assert [m["role"] for m in fake.seen[1]] == ["system", "user", "assistant", "tool"]
    assert fake.seen[1][2]["tool_calls"][0]["function"]["name"] == "search_items"
    assert fake.seen[1][3]["tool_call_id"] == "c1"
    # the question is in the audit trail, the conversation in the list
    from almlight.modules.audit.models import AuditEntry

    entry = db.execute(select(AuditEntry).where(AuditEntry.action == "assistant.asked")).scalar_one()
    assert entry.details["question"] == "How many requirements?"
    assert c.get(f"/projects/{project}/assistant")["threads"][0]["title"] == "How many requirements?"


def test_a_change_is_only_made_after_the_person_confirms(team, project, configured, monkeypatch, db):
    c = team["contributor"]
    fake = model(monkeypatch,
                 call("create_item", {"type": "system_requirement", "title": "Survive salt spray",
                                      "description": "The housing shall survive 480 h salt spray.",
                                      "fields": {"priority": "must"}}),
                 llm.Reply(content="I proposed the requirement."),
                 llm.Reply(content="Created as SYS-1."))
    tid = thread_of(c, project)
    out = c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "Add a salt spray requirement"})

    # the proposal carries an exact preview — and nothing exists yet
    assert len(out["pending"]) == 1
    proposal = out["pending"][0]
    assert proposal["summary"] == "Create System Requirement: “Survive salt spray”"
    assert proposal["preview"]["created"] == "SYS-1" and proposal["error"] is None
    assert c.get(f"/projects/{project}/items?q=salt")["total"] == 0
    assert fake.seen[-1][-1]["role"] == "user"  # the model has not seen a tool answer for the proposal yet

    # discarding leaves the project untouched and tells the model
    out = c.post(f"/projects/{project}/assistant/threads/{tid}/confirm", {"approve": False})
    assert c.get(f"/projects/{project}/items?q=salt")["total"] == 0
    assert out["pending"] == [] and json.loads(out["messages"][2]["content"])["not_executed"]
    assert out["messages"][-1]["content"] == "I proposed the requirement."

    # asking again and confirming applies it, with a normal version and the audit trail
    fake.replies = [call("create_item", {"type": "system_requirement", "title": "Survive salt spray",
                                         "fields": {"priority": "must"}}, cid="c2"),
                    llm.Reply(content="Created as SYS-1.")]
    c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "Do add it"})
    out = c.post(f"/projects/{project}/assistant/threads/{tid}/confirm", {"approve": True})
    assert out["pending"] == [] and out["messages"][-1]["content"] == "Created as SYS-1."
    created = c.get(f"/projects/{project}/items?q=salt")["items"]
    assert len(created) == 1 and created[0]["fields"]["priority"] == "must"
    key = created[0]["key"]
    versions = c.get(f"/projects/{project}/items/{key}/versions")
    assert versions[-1]["change_note"] == "Created by the assistant"
    from almlight.modules.audit.models import AuditEntry

    applied = db.execute(select(AuditEntry).where(AuditEntry.action == "assistant.applied")).scalar_one()
    assert applied.details["proposals"] == ["Create System Requirement: “Survive salt spray”"]
    assert db.execute(select(AuditEntry).where(AuditEntry.action == "item.created")).scalar_one().actor_name == "carla"


def test_it_edits_an_existing_item_and_shows_what_changes(team, project, configured, monkeypatch):
    c = team["contributor"]
    key = new_item(c, project, "system_requirement", "Measuring range", fields={"priority": "could"})["key"]
    model(monkeypatch,
          call("update_item", {"key": key, "title": "Measuring range 0-10 bar",
                               "fields": {"priority": "must"}, "reason": "Sharpened after the review"}),
          llm.Reply(content="Proposed."), llm.Reply(content="Done."))
    tid = thread_of(c, project)
    out = c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "Make the range a must"})
    preview = out["pending"][0]["preview"]
    assert preview["before"]["title"] == "Measuring range" and preview["after"]["title"] == "Measuring range 0-10 bar"
    assert preview["before"]["fields"]["priority"] == "could" and preview["after"]["fields"]["priority"] == "must"
    assert c.get(f"/projects/{project}/items/{key}")["title"] == "Measuring range"  # not yet

    c.post(f"/projects/{project}/assistant/threads/{tid}/confirm", {"approve": True})
    item = c.get(f"/projects/{project}/items/{key}")
    assert item["title"] == "Measuring range 0-10 bar" and item["version"] == "A.2"
    assert c.get(f"/projects/{project}/items/{key}/versions")[0]["change_note"] == "Sharpened after the review"


def test_readers_get_no_writing_tools_and_cannot_apply(team, project, configured, monkeypatch, make_user):
    v = team["viewer"]
    fake = model(monkeypatch, llm.Reply(content="You can only read here."))
    tid = thread_of(v, project)
    info = v.get(f"/projects/{project}/assistant")
    assert info["can_change"] is False and all(not t["writes"] for t in info["tools"])
    v.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "Create a requirement"})
    assert fake.tool_names == {"project_overview", "search_items", "get_item", "coverage", "impact", "history",
                               "documents", "plans", "bom", "risks", "revisions"}
    assert "only read" in fake.seen[0][0]["content"]

    # even if the model asks for a change, the tool refuses and the conversation goes on
    fake.replies = [call("create_item", {"type": "system_requirement", "title": "Nope"}),
                    llm.Reply(content="I cannot change anything.")]
    out = v.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "Please create it anyway"})
    assert out["pending"] == []
    assert "contributor" in json.loads(out["messages"][-2]["content"])["error"]
    assert v.get(f"/projects/{project}/items?q=Nope")["total"] == 0

    # conversations are private to the person who had them
    other, _ = make_user("contributor", project)
    other.get(f"/projects/{project}/assistant/threads/{tid}", expect=404)
    other.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "hi"}, expect=404)
    assert other.get(f"/projects/{project}/assistant")["threads"] == []


def test_a_failing_tool_does_not_break_the_conversation(team, project, configured, monkeypatch):
    c = team["contributor"]
    model(monkeypatch,
          call("get_item", {"key": "SYS-999"}),
          call("search_items", {"query_language": "state:::broken"}, cid="c2"),
          llm.Reply(content="I could not find it."))
    tid = thread_of(c, project)
    out = c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "What is SYS-999?"})
    assert "not found" in json.loads(out["messages"][2]["content"])["error"]
    assert out["messages"][2]["meta"]["ok"] is False
    assert json.loads(out["messages"][4]["content"])["error"]  # an unusable filter comes back as an error, not a crash
    assert out["messages"][-1]["content"] == "I could not find it."


def test_the_conversation_stops_instead_of_looping(team, project, configured, monkeypatch):
    c = team["contributor"]
    monkeypatch.setattr(get_settings(), "assistant_max_steps", 3)
    model(monkeypatch, *[call("project_overview", {}, cid=f"c{n}") for n in range(5)])
    tid = thread_of(c, project)
    out = c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "Loop please"})
    assert out["messages"][-1]["content"].startswith("I stopped after several steps")
    assert sum(1 for m in out["messages"] if m["role"] == "tool") == 3


def test_overview_and_coverage_give_the_model_the_project_model(team, project, configured, monkeypatch):
    c = team["contributor"]
    key = new_item(c, project, "system_requirement", "Measure pressure")["key"]
    model(monkeypatch, call("project_overview", {}), call("coverage", {"type": "system_requirement"}, cid="c2"),
          llm.Reply(content="One requirement, not verified."))
    tid = thread_of(c, project)
    out = c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "How is the coverage?"})
    overview = json.loads(out["messages"][2]["content"])
    types = {t["key"] for t in overview["item_types"]}
    assert {"system_requirement", "test_case"} <= types and overview["your_role"] == "contributor"
    req = next(t for t in overview["item_types"] if t["key"] == "system_requirement")
    assert "priority" in {f["key"] for f in req["fields"]} and "draft" in req["states"]
    assert overview["statistics"]["total_items"] == 1
    assert "priority" in overview["query_fields"] and "state" in overview["query_fields"]
    cov = json.loads(out["messages"][4]["content"])
    assert cov["total"] == 1 and cov["with_tests_pct"] == 0
    gap = cov["items_with_gaps"][0]
    assert gap == {"key": key, "title": "Measure pressure", "refined_by": 0, "satisfied_by": 0,
                   "test_cases": 0, "verification": "none"}


def test_it_finds_traceability_gaps_with_one_search(team, project, configured, monkeypatch):
    """"Which requirements have no test case" is a link filter — the query language has no field for it."""
    c = team["contributor"]
    covered = new_item(c, project, "system_requirement", "Measuring range")["key"]
    open_one = new_item(c, project, "system_requirement", "Vibration")["key"]
    test = new_item(c, project, "test_case", "Range test")["key"]
    c.post(f"/projects/{project}/links", {"type": "verifies", "source": test, "target": covered}, expect=201)
    fake = model(monkeypatch,
                 call("search_items", {"types": ["system_requirement"], "link_type": "verifies",
                                       "link_direction": "incoming", "has_link": False}),
                 llm.Reply(content=f"Only {open_one} has no test case."))
    tid = thread_of(c, project)
    out = c.post(f"/projects/{project}/assistant/threads/{tid}/messages",
                 {"text": "Which requirements have no test case?"})
    found = json.loads(out["messages"][2]["content"])
    assert [i["key"] for i in found["items"]] == [open_one] and found["total"] == 1
    # the answer says what was counted, so a total cannot be read as "all items"
    assert found["filter"] == {"types": ["system_requirement"], "link": "lacks incoming verifies"}

    # the other direction and an unknown link type are answered usefully, not with a crash
    fake.replies = [call("search_items", {"types": ["system_requirement"], "link_type": "verifies",
                                          "link_direction": "incoming", "has_link": True}, cid="c2"),
                    call("search_items", {"link_type": "nonsense", "has_link": False}, cid="c3"),
                    llm.Reply(content="done")]
    out = c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "And which ones have one?"})
    answers = {m["meta"]["call_id"]: json.loads(m["content"]) for m in out["messages"] if m["role"] == "tool"}
    assert [i["key"] for i in answers["c2"]["items"]] == [covered]
    assert "Unknown link type" in answers["c3"]["error"]


def test_conversations_are_listed_and_can_be_deleted(team, project, configured, monkeypatch, db):
    c = team["contributor"]
    model(monkeypatch, llm.Reply(content="Hello."), llm.Reply(content="Hello again."))
    first, second = thread_of(c, project), thread_of(c, project)
    c.post(f"/projects/{project}/assistant/threads/{first}/messages", {"text": "First question"})
    c.post(f"/projects/{project}/assistant/threads/{second}/messages", {"text": "Second question"})
    assert [t["title"] for t in c.get(f"/projects/{project}/assistant")["threads"]] == ["Second question",
                                                                                        "First question"]
    c.delete(f"/projects/{project}/assistant/threads/{first}")
    assert [t["title"] for t in c.get(f"/projects/{project}/assistant")["threads"]] == ["Second question"]
    from almlight.modules.assistant.models import AssistantMessage

    assert db.execute(select(AssistantMessage)).scalars().all() != []  # only the deleted thread's messages are gone
    c.get(f"/projects/{project}/assistant/threads/{first}", expect=404)


def test_the_model_answer_is_checked_before_it_is_used(team, project, configured, monkeypatch):
    """Everything the model sends is foreign input: broken arguments and odd answers must not break the loop."""
    c = team["contributor"]
    assert llm._parse_arguments('{"key": "SYS-1"}') == {"key": "SYS-1"}
    assert llm._parse_arguments("not json")["__invalid__"] == "not json"
    assert llm._parse_arguments("[1, 2]")["__invalid__"] == [1, 2]
    assert llm._parse_arguments(None) == {}
    model(monkeypatch, call("get_item", {"__invalid__": "SYS-1"}), llm.Reply(content=""))
    tid = thread_of(c, project)
    out = c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "?"})
    assert "item key" in json.loads(out["messages"][2]["content"])["error"]
    assert out["messages"][-1]["content"] == "…"  # an empty answer is still shown as a message


def test_nothing_to_confirm_and_long_questions_are_refused(team, project, configured, monkeypatch):
    c = team["contributor"]
    model(monkeypatch, llm.Reply(content="ok"))
    tid = thread_of(c, project)
    err = c.post(f"/projects/{project}/assistant/threads/{tid}/confirm", {"approve": True}, expect=422)
    assert "nothing waiting" in err["error"]["message"]
    c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "   "}, expect=422)
    c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "x" * 9000}, expect=422)


class FakeHttp:
    """Stands in for the Azure endpoint: answers a scripted list and records every request."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json))
        status, body = self.answers.pop(0) if self.answers else (200, {})
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))


CHAT_ANSWER = {"choices": [{"message": {"content": "", "tool_calls": [
    {"id": "c1", "type": "function", "function": {"name": "search_items", "arguments": '{"limit": 5}'}}]},
    "finish_reason": "tool_calls"}], "usage": {"total_tokens": 7}}
# what Azure says when a reasoning model is asked for tools on chat completions (seen on a real deployment)
NEEDS_RESPONSES = {"error": {"param": "reasoning_effort", "type": "invalid_request_error", "message":
                   "Function tools with reasoning_effort are not supported for this model in /v1/chat/completions."
                   " To use function tools, use /v1/responses or set reasoning_effort to 'none'."}}
RESPONSES_ANSWER = {"status": "completed", "output": [
    {"type": "reasoning", "summary": []},
    {"type": "function_call", "call_id": "call_abc", "name": "search_items", "arguments": '{"limit": 5}'}],
    "usage": {"total_tokens": 82}}


def test_a_classic_deployment_is_asked_on_chat_completions(configured, monkeypatch):
    http = FakeHttp((200, CHAT_ANSWER))
    monkeypatch.setattr(llm.httpx, "post", http)
    reply = llm.chat([{"role": "user", "content": "hi"}], [TOOL_SCHEMA])
    url, body = http.calls[0]
    assert url.endswith("/openai/deployments/gpt-test/chat/completions?api-version=2024-10-21")
    assert body["messages"][0]["content"] == "hi" and body["temperature"] == 0.1
    assert body["tools"][0]["function"]["name"] == "search_items" and body["tool_choice"] == "auto"
    assert reply.tool_calls[0].name == "search_items" and reply.tool_calls[0].arguments == {"limit": 5}


def test_a_reasoning_deployment_switches_to_the_responses_api(configured, monkeypatch):
    """A model that refuses tools on chat completions is asked again on the responses API — and stays there."""
    http = FakeHttp((400, NEEDS_RESPONSES), (200, RESPONSES_ANSWER), (200, {"status": "completed", "output": [
        {"type": "message", "content": [{"type": "output_text", "text": "Es gibt **8 Anforderungen**."}]}]}))
    monkeypatch.setattr(llm.httpx, "post", http)
    reply = llm.chat([{"role": "system", "content": "You are the assistant."},
                      {"role": "user", "content": "Wie viele?"}], [TOOL_SCHEMA])
    assert [u.split("/openai/")[1].split("?")[0] for u, _ in http.calls] == [
        "deployments/gpt-test/chat/completions", "responses"]
    url, body = http.calls[1]
    assert "api-version=2025-04-01-preview" in url
    assert body["model"] == "gpt-test" and body["store"] is False and "temperature" not in body
    assert body["input"] == [{"role": "system", "content": "You are the assistant."},
                             {"role": "user", "content": "Wie viele?"}]
    assert body["tools"][0] == {"type": "function", "name": "search_items", "description": "Find items",
                                "parameters": {"type": "object", "properties": {}}}
    assert reply.tool_calls[0].id == "call_abc" and reply.tool_calls[0].arguments == {"limit": 5}
    assert reply.usage == {"total_tokens": 82}

    # the next round goes straight to the responses API and carries the tool result in its shape
    reply = llm.chat([{"role": "user", "content": "Wie viele?"},
                      {"role": "assistant", "content": "", "tool_calls": [
                          {"id": "call_abc", "type": "function",
                           "function": {"name": "search_items", "arguments": '{"limit": 5}'}}]},
                      {"role": "tool", "tool_call_id": "call_abc", "content": '{"total": 8}'}], [TOOL_SCHEMA])
    assert len(http.calls) == 3 and http.calls[2][0].endswith("responses?api-version=2025-04-01-preview")
    assert http.calls[2][1]["input"][1:] == [
        {"type": "function_call", "call_id": "call_abc", "name": "search_items", "arguments": '{"limit": 5}'},
        {"type": "function_call_output", "call_id": "call_abc", "output": '{"total": 8}'}]
    assert reply.content == "Es gibt **8 Anforderungen**." and reply.tool_calls == []


def test_a_model_that_refuses_the_temperature_is_asked_again_without_it(configured, monkeypatch):
    http = FakeHttp((400, {"error": {"param": "temperature", "message": "Unsupported value: 'temperature'"}}),
                    (200, CHAT_ANSWER))
    monkeypatch.setattr(llm.httpx, "post", http)
    llm.chat([{"role": "user", "content": "hi"}], [TOOL_SCHEMA])
    assert "temperature" in http.calls[0][1] and "temperature" not in http.calls[1][1]


def test_the_surface_can_be_pinned_and_a_real_error_is_not_retried(configured, monkeypatch):
    monkeypatch.setattr(configured, "assistant_api", "responses")
    monkeypatch.setattr(configured, "assistant_reasoning_effort", "low")
    http = FakeHttp((400, NEEDS_RESPONSES))
    monkeypatch.setattr(llm.httpx, "post", http)
    with pytest.raises(ValidationFailed, match="answered with an error"):
        llm.chat([{"role": "user", "content": "hi"}], [TOOL_SCHEMA])
    assert len(http.calls) == 1 and http.calls[0][0].endswith("responses?api-version=2025-04-01-preview")
    assert http.calls[0][1]["reasoning"] == {"effort": "low"}


def test_what_the_model_sends_back_is_read_defensively(configured, monkeypatch):
    monkeypatch.setattr(configured, "assistant_api", "responses")
    monkeypatch.setattr(llm.httpx, "post", FakeHttp((200, {"output": [
        "nonsense", {"type": "message", "content": [{"type": "refusal", "text": "no"}]},
        {"type": "function_call", "name": "", "arguments": "{}"},
        {"type": "function_call", "call_id": "x", "name": "get_item", "arguments": "not json"}]})))
    reply = llm.chat([{"role": "user", "content": "hi"}])
    assert reply.content == "" and [c.name for c in reply.tool_calls] == ["get_item"]
    assert reply.tool_calls[0].arguments == {"__invalid__": "not json"}


TAGS = {"models": [{"name": "qwen3:8b"}, {"name": "qwen3:8b-40k"}, {"name": "llama3.2:1b"}]}


def with_ollama(monkeypatch, settings, tags=TAGS, allowed=""):
    monkeypatch.setattr(settings, "ollama_url", "http://ollama.invalid:11434")
    monkeypatch.setattr(settings, "ollama_models", allowed)
    monkeypatch.setattr(llm.httpx, "get", lambda url, **kw: httpx.Response(
        200, json=tags, request=httpx.Request("GET", url)))


def test_the_installation_offers_the_models_it_has(configured, monkeypatch):
    assert [m.id for m in llm.models()] == ["azure:gpt-test"]
    with_ollama(monkeypatch, configured)
    assert [m.id for m in llm.models()] == ["azure:gpt-test", "ollama:qwen3:8b", "ollama:qwen3:8b-40k",
                                            "ollama:llama3.2:1b"]
    assert [m.local for m in llm.models()] == [False, True, True, True]
    # the installation can name a default and can narrow the list
    monkeypatch.setattr(configured, "assistant_default_model", "ollama:qwen3:8b-40k")
    assert llm.models()[0].id == "ollama:qwen3:8b-40k" and llm.resolve(None).id == "ollama:qwen3:8b-40k"
    llm._OLLAMA_CACHE.update(at=0.0, models=[])
    with_ollama(monkeypatch, configured, allowed="qwen3:8b")
    assert [m.id for m in llm.models()] == ["azure:gpt-test", "ollama:qwen3:8b"]
    # a conversation whose model is gone falls back instead of failing
    assert llm.resolve("ollama:removed").id == "azure:gpt-test"


def test_a_local_model_server_that_is_off_does_not_break_the_panel(configured, monkeypatch, team, project):
    def boom(url, **kw):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(configured, "ollama_url", "http://ollama.invalid:11434")
    monkeypatch.setattr(llm.httpx, "get", boom)
    assert [m.id for m in llm.models()] == ["azure:gpt-test"]
    info = team["contributor"].get(f"/projects/{project}/assistant")
    assert info["enabled"] is True and [m["id"] for m in info["models"]] == ["azure:gpt-test"]


def test_a_conversation_keeps_the_model_it_was_started_with(team, project, configured, monkeypatch):
    c = team["contributor"]
    with_ollama(monkeypatch, configured)
    info = c.get(f"/projects/{project}/assistant")
    assert [m["label"] for m in info["models"]][:2] == ["gpt-test", "qwen3:8b"]
    assert info["models"][1]["local"] is True and info["models"][0]["provider"] == "azure"

    http = FakeHttp((200, {"choices": [{"message": {"content": "Vier Anforderungen."}, "finish_reason": "stop"}],
                           "usage": {"total_tokens": 20}}))
    monkeypatch.setattr(llm.httpx, "post", http)
    thread = c.post(f"/projects/{project}/assistant/threads", {"model": "ollama:qwen3:8b"}, expect=201)
    assert thread["model"] == "ollama:qwen3:8b" and thread["model_label"] == "qwen3:8b"
    out = c.post(f"/projects/{project}/assistant/threads/{thread['id']}/messages", {"text": "Wie viele?"})
    url, body = http.calls[0]
    assert url == "http://ollama.invalid:11434/v1/chat/completions"
    assert body["model"] == "qwen3:8b" and body["stream"] is False and body["messages"][0]["role"] == "system"
    assert out["messages"][-1]["content"] == "Vier Anforderungen."
    assert out["messages"][-1]["meta"]["model"] == "qwen3:8b"
    assert c.get(f"/projects/{project}/assistant")["threads"][0]["model"] == "ollama:qwen3:8b"
    # a model this installation does not have is refused when the conversation starts
    err = c.post(f"/projects/{project}/assistant/threads", {"model": "ollama:nope"}, expect=422)
    assert "not available" in err["error"]["message"]


def test_a_local_model_gets_shorter_tool_answers(team, project, configured, monkeypatch):
    """Local models have a small context, so a long answer is cut earlier than for the cloud model."""
    c = team["contributor"]
    with_ollama(monkeypatch, configured)
    long_text = "x" * 20_000
    monkeypatch.setitem(tools.BY_NAME, "search_items", tools.BY_NAME["search_items"])
    monkeypatch.setattr(tools.BY_NAME["search_items"], "run", lambda ctx, args: {"items": long_text})
    fake = model(monkeypatch, call("search_items", {}), llm.Reply(content="done"),
                 call("search_items", {}, cid="c2"), llm.Reply(content="done"))
    azure_thread = c.post(f"/projects/{project}/assistant/threads", expect=201)["id"]
    out = c.post(f"/projects/{project}/assistant/threads/{azure_thread}/messages", {"text": "?"})
    assert len(out["messages"][2]["content"]) > 19_000  # the cloud model sees it in full

    fake.replies = [call("search_items", {}, cid="c3"), llm.Reply(content="done")]
    local_thread = c.post(f"/projects/{project}/assistant/threads", {"model": "ollama:qwen3:8b"},
                          expect=201)["id"]
    out = c.post(f"/projects/{project}/assistant/threads/{local_thread}/messages", {"text": "?"})
    answer = json.loads(out["messages"][2]["content"])
    assert answer["truncated"] is True and len(answer["partial"]) == 8_000


def test_the_new_tools_read_documents_plans_bom_risks_and_code(db, admin, configured, monkeypatch):
    """Against the demo project, because these tools only pay off on a project that has all of it."""
    from almlight.seed.demo import seed_demo

    seed_demo(db)
    fake = model(monkeypatch, call("documents", {}), llm.Reply(content="."))
    tid = thread_of(admin, "DEMO")
    ask = lambda text: admin.post(f"/projects/DEMO/assistant/threads/{tid}/messages", {"text": text})  # noqa: E731
    first = lambda out: json.loads(next(m["content"] for m in out["messages"] if m["role"] == "tool"))  # noqa: E731

    docs = first(ask("Which documents are there?"))
    spec = next(d for d in docs["documents"] if "System Requirements Specification" in d["title"])

    fake.replies = [call("documents", {"key": spec["key"], "limit": 5}, cid="d2"), llm.Reply(content=".")]
    out = ask("Show me that one")
    content = json.loads([m for m in out["messages"] if m["role"] == "tool"][-1]["content"])
    assert content["document"] == spec["key"] and content["shown"] == 5 and content["entries"] > 5
    assert any(n.get("heading") for n in content["content"])
    assert any("shall" in (n.get("text") or "") for n in content["content"])

    fake.replies = [call("plans", {}, cid="p1"), llm.Reply(content=".")]
    plans = json.loads([m for m in ask("How are the plans doing?")["messages"] if m["role"] == "tool"][-1]["content"])
    release = next(p for p in plans["plans"] if p["title"].startswith("Release 1.0"))
    assert release["kind"] == "release" and release["status"] in ("on_track", "at_risk", "overdue", "done")
    assert release["total"] > 0 and 0 <= release["progress"] <= 1

    fake.replies = [call("risks", {}, cid="r1"), llm.Reply(content=".")]
    risks = json.loads([m for m in ask("What about the risks?")["messages"] if m["role"] == "tool"][-1]["content"])
    assert risks["summary"]["total"] == 4 and risks["summary"]["high_unmitigated"] == 1
    assert {r["level"] for r in risks["risks"]} <= {"high", "medium", "low", None}

    product = admin.get("/projects/DEMO/items?q=Smart%20pressure%20transmitter")["items"][0]["key"]
    fake.replies = [call("bom", {"key": product}, cid="b1"), llm.Reply(content=".")]
    bom = json.loads([m for m in ask("What is it made of?")["messages"] if m["role"] == "tool"][-1]["content"])
    assert bom["rows"] and any(r.get("find_number") for r in bom["rows"])
    oring = next(r for r in bom["rows"] if r["title"] == "O-ring 12x2 FKM")
    assert oring["total_quantity"] == 2 and oring["level"] >= 1

    fake.replies = [call("bom", {"key": oring["key"], "direction": "where_used"}, cid="b2"), llm.Reply(content=".")]
    used = json.loads([m for m in ask("Where is it used?")["messages"] if m["role"] == "tool"][-1]["content"])
    assert used["used_in"] and all(isinstance(p, str) for p in used["used_in"])

    # code: the demo repository's commits mention item keys, so an item has linked revisions
    fake.replies = [call("revisions", {}, cid="v1"), llm.Reply(content=".")]
    code = json.loads([m for m in ask("What happened in the code?")["messages"] if m["role"] == "tool"][-1]["content"])
    if code.get("repositories") and isinstance(code["repositories"][0], dict):  # git is installed in the image
        repo = code["repositories"][0]
        assert repo["repository"] == "sensor-firmware" and repo["commits"]
        linked = next(c for c in repo["commits"] if c["items"])
        fake.replies = [call("revisions", {"key": linked["items"][0]}, cid="v2"), llm.Reply(content=".")]
        item_code = json.loads([m for m in ask("And for that item?")["messages"] if m["role"] == "tool"][-1]["content"])
        assert item_code["revisions"] and item_code["revisions"][0]["commit"]


def test_a_diagram_reaches_the_model_as_its_size_not_as_its_canvas(db, admin, configured, monkeypatch):
    """A canvas is hundreds of coordinates; the model gets what the diagram shows, which also keeps it inside
    the context of a small local model."""
    from almlight.seed.demo import seed_demo

    seed_demo(db)
    diagram = admin.get("/projects/DEMO/diagrams")[0]
    fake = model(monkeypatch, call("get_item", {"key": diagram["key"]}), llm.Reply(content="."))
    tid = thread_of(admin, "DEMO")
    out = admin.post(f"/projects/DEMO/assistant/threads/{tid}/messages", {"text": "What is on that diagram?"})
    content = [m["content"] for m in out["messages"] if m["role"] == "tool"][-1]
    assert '"x":' not in content and "nodes" not in content
    assert "an architecture diagram with 10 elements and 9 relationships" in content
    assert len(content) < 2_000 and fake  # not a wall of coordinates


def sse(*events) -> httpx.Response:
    body = "".join(f"data: {json.dumps(e)}\n\n" if isinstance(e, dict) else f"data: {e}\n\n" for e in events)
    return httpx.Response(200, text=body + "data: [DONE]\n\n", request=httpx.Request("POST", "http://x"))


class FakeStream:
    """Stands in for httpx.stream: hands out scripted server-sent-events bodies."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, method, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json))
        response = self.responses.pop(0)

        class Ctx:
            def __enter__(self_inner):
                return response

            def __exit__(self_inner, *exc):
                return False

        return Ctx()


def test_the_answer_arrives_while_it_is_written(team, project, configured, monkeypatch):
    """Chat completions stream text in pieces and tool calls in fragments; both are put back together."""
    c = team["contributor"]
    with_ollama(monkeypatch, configured)
    stream = FakeStream(
        # the protocol sends the name once and the arguments in pieces
        sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "s1", "type": "function",
                                                    "function": {"name": "search_items", "arguments": '{"li'}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'mit": 3}'}}]}}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
        sse({"choices": [{"delta": {"content": "Es gibt "}}]},
            {"choices": [{"delta": {"content": "**3** Objekte."}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"total_tokens": 31}}))
    monkeypatch.setattr(llm.httpx, "stream", stream)
    tid = c.post(f"/projects/{project}/assistant/threads", {"model": "ollama:qwen3:8b"}, expect=201)["id"]
    resp = c.post(f"/projects/{project}/assistant/threads/{tid}/stream", {"text": "Wie viele?"})
    events = [json.loads(line[5:]) for line in resp.text.splitlines() if line.startswith("data:")]

    assert stream.calls[0][1]["stream"] is True
    assert [e["type"] for e in events] == ["tool", "delta", "delta", "done"]
    assert events[0] == {"type": "tool", "name": "search_items", "ok": True}
    assert [e["text"] for e in events[1:3]] == ["Es gibt ", "**3** Objekte."]
    done = events[-1]
    tool_answer = json.loads(next(m["content"] for m in done["messages"] if m["role"] == "tool"))
    assert tool_answer["shown"] <= 3  # the arguments {"limit": 3} were put back together from two pieces
    assert done["messages"][-1]["content"] == "Es gibt **3** Objekte." and done["pending"] == []
    assert done["messages"][-1]["meta"]["usage"] == {"total_tokens": 31}
    # and the finished conversation is the same when it is read again
    assert c.get(f"/projects/{project}/assistant/threads/{tid}")["messages"][-1]["content"] == \
        "Es gibt **3** Objekte."


def test_the_responses_api_streams_too(configured, monkeypatch):
    monkeypatch.setattr(configured, "assistant_api", "responses")
    final = {"status": "completed", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": "Fertig."}]}], "usage": {"total_tokens": 12}}
    monkeypatch.setattr(llm.httpx, "stream", FakeStream(sse(
        {"type": "response.created"},
        {"type": "response.output_text.delta", "delta": "Fer"},
        {"type": "response.output_text.delta", "delta": "tig."},
        {"type": "response.completed", "response": final})))
    out = list(llm.chat_stream([{"role": "user", "content": "hi"}]))
    assert [kind for kind, _ in out] == ["delta", "delta", "reply"]
    assert [v for k, v in out if k == "delta"] == ["Fer", "tig."]
    reply = out[-1][1]
    assert reply.content == "Fertig." and reply.usage == {"total_tokens": 12}


def test_a_failure_in_the_middle_of_a_stream_is_told_to_the_browser(team, project, configured, monkeypatch):
    c = team["contributor"]
    with_ollama(monkeypatch, configured)

    def refused(method, url, **kw):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(llm.httpx, "stream", refused)
    tid = c.post(f"/projects/{project}/assistant/threads", {"model": "ollama:qwen3:8b"}, expect=201)["id"]
    resp = c.post(f"/projects/{project}/assistant/threads/{tid}/stream", {"text": "Wie viele?"})
    events = [json.loads(line[5:]) for line in resp.text.splitlines() if line.startswith("data:")]
    assert events[-1]["type"] == "error" and "not reachable" in events[-1]["message"]
    # the question stays in the conversation, so the person sees what they asked: it is saved before the model is asked
    assert [m["role"] for m in c.get(f"/projects/{project}/assistant/threads/{tid}")["messages"]] == ["user"]


def test_a_proposal_also_arrives_through_the_stream(team, project, configured, monkeypatch):
    c = team["contributor"]
    fake = model(monkeypatch,
                 call("create_item", {"type": "system_requirement", "title": "Streamed"}),
                 llm.Reply(content="Vorgeschlagen."), llm.Reply(content="Angelegt."))
    tid = thread_of(c, project)
    resp = c.post(f"/projects/{project}/assistant/threads/{tid}/stream", {"text": "Lege etwas an"})
    events = [json.loads(line[5:]) for line in resp.text.splitlines() if line.startswith("data:")]
    assert [e["type"] for e in events] == ["pending", "done"]
    assert events[0]["count"] == 1 and events[-1]["pending"][0]["preview"]["created"]
    assert c.get(f"/projects/{project}/items?q=Streamed")["total"] == 0

    fake.replies = [llm.Reply(content="Angelegt.")]
    resp = c.post(f"/projects/{project}/assistant/threads/{tid}/confirm-stream", {"approve": True})
    events = [json.loads(line[5:]) for line in resp.text.splitlines() if line.startswith("data:")]
    assert events[0] == {"type": "applied", "count": 1}
    assert events[-1]["type"] == "done" and events[-1]["pending"] == []
    assert c.get(f"/projects/{project}/items?q=Streamed")["total"] == 1


# --- function orientation: evidence per configuration and functional chains ---------------------------------------


def _answer_of(out) -> dict:
    return json.loads([m for m in out["messages"] if m["role"] == "tool"][-1]["content"])


def test_evidence_and_chain_tools_exist_only_where_the_model_binds_them(admin, make_user, project, configured,
                                                                        monkeypatch):
    s = Product(admin, make_user)
    fake = model(monkeypatch, llm.Reply(content="Hello."))
    tid = thread_of(s.v, "RS")
    s.v.post(f"/projects/RS/assistant/threads/{tid}/messages", {"text": "What can you do?"})
    assert {"evidence_coverage", "functional_chain"} <= fake.tool_names  # a viewer may read them
    shown = [t["name"] for t in s.v.get("/projects/RS/assistant")["tools"]]
    assert "evidence_coverage" in shown and "functional_chain" in shown and "create_item" not in shown
    # the generic template binds neither: the model is not offered tools that could only answer "not available"
    generic = [t["name"] for t in admin.get(f"/projects/{project}/assistant")["tools"]]
    assert "evidence_coverage" not in generic and "functional_chain" not in generic
    assert tools.BY_NAME["evidence_coverage"].writes is False and tools.BY_NAME["functional_chain"].writes is False


def test_it_reads_the_evidence_status_of_a_configuration(admin, make_user, configured, monkeypatch):
    s = Product(admin, make_user)
    s.features()
    ok, draft, unscoped = s.req("Surge immunity"), s.req("Display emissions"), s.req("Fire behaviour")
    s.evidence("Lab report", ok, applicability="ECO")
    s.evidence("Display emissions, draft", draft, applicability="ECO", accepted=False)
    s.evidence("Fire behaviour memo", unscoped)  # accepted, but it does not say for which configuration
    eco = s.variant("Eco", "UNIT", "ECO")
    fake = model(monkeypatch, call("evidence_coverage", {"variant": eco}), llm.Reply(content="."))
    tid = thread_of(s.v, "RS")
    ask = lambda text: s.v.post(f"/projects/RS/assistant/threads/{tid}/messages", {"text": text})  # noqa: E731
    out = _answer_of(ask("How does Eco look?"))
    assert out["variant"]["key"] == eco and out["summary"]["available"] == 1 and out["summary"]["missing"] == 1
    assert out["summary"]["in_progress"] == 1 and out["summary"]["unscoped_evidence"] == 1
    rows = {r["key"]: r for r in out["not_available"]}  # only what still needs work
    assert set(rows) == {draft, unscoped} and ok not in rows
    assert rows[draft]["status"] == "in_progress" and rows[unscoped]["status"] == "missing"
    note = rows[unscoped]["evidence"][0]
    assert note["scope_not_stated"] is True and note["applicable"] is False
    assert out["not_shown"] == 0 and "legend" in out

    fake.replies = [call("evidence_coverage", {"features": ["UNIT", "ECO"]}, cid="e2"), llm.Reply(content=".")]
    adhoc = _answer_of(ask("And for an offer with UNIT and ECO?"))
    assert adhoc["variant"] is None and adhoc["summary"] == out["summary"]

    fake.replies = [call("evidence_coverage", {}, cid="e3"), llm.Reply(content=".")]
    listing = _answer_of(ask("Which configurations are there?"))
    assert [v["key"] for v in listing["variants"]] == [eco] and listing["variants"][0]["reuse_pct"] == 33

    # a selection is bounded like the REST API: 500 codes of 100 characters
    too_many = {"features": [f"F{i}" for i in range(501)]}
    fake.replies = [call("evidence_coverage", too_many, cid="e5"), llm.Reply(content=".")]
    assert "at most 500 feature codes" in _answer_of(ask("Everything"))["error"]
    fake.replies = [call("evidence_coverage", {"features": ["A" * 101]}, cid="e6"), llm.Reply(content=".")]
    assert "at most 500 feature codes of at most 100 characters" in _answer_of(ask("A long one"))["error"]
    fake.replies = [call("evidence_coverage", {"features": [f"F{i}" for i in range(500)]}, cid="e7"),
                    llm.Reply(content=".")]
    assert "error" not in _answer_of(ask("Exactly at the limit"))  # unknown codes are reported, not refused
    fake.replies = [call("evidence_coverage", {"variant": "VAR-99"}, cid="e4"), llm.Reply(content=".")]
    assert "not found" in _answer_of(ask("And VAR-99?"))["error"]  # the model learns, the conversation goes on


def test_it_reads_a_functional_chain_with_its_steps_and_gaps(admin, make_user, configured, monkeypatch):
    s = Product(admin, make_user)
    s.features()
    fn = s.item("function", "Provide comfort")
    se, iface = s.item("system_element", "Housing panel"), s.item("interface", "Housing-frame interface")
    chain = s.item("functional_chain", "Outdoor housing chain")
    s.link("delivers", chain, fn)
    s.link("involves", chain, se, step=2, role="transmits")
    s.link("involves", chain, iface, step=1, role="introduces the signal")
    req = s.item("system_requirement", "The housing closes with one hand")
    s.link("satisfies", fn, req)
    fake = model(monkeypatch, call("functional_chain", {}), llm.Reply(content="."))
    tid = thread_of(s.v, "RS")
    ask = lambda text: s.v.post(f"/projects/RS/assistant/threads/{tid}/messages", {"text": text})  # noqa: E731
    listing = _answer_of(ask("Which chains are there?"))
    assert listing["evidence_scope"] == "any"
    assert "not that it is valid for a particular configuration" in listing["note"]
    row = listing["chains"][0]
    assert row["key"] == chain and row["steps"] == 2 and row["requirements"] == 1 and row["gaps"] >= 2
    assert row["verification"] == "none" and row["evidence_status"] == "not_required"

    fake.replies = [call("functional_chain", {"key": chain}, cid="c2"), llm.Reply(content=".")]
    detail = _answer_of(ask("Tell me about it"))
    assert [(st["step"], st["key"]) for st in detail["steps"]] == [(1, iface), (2, se)]
    assert detail["steps"][0]["role"] == "introduces the signal" and detail["summary"]["requirements"] == 1
    assert "note" in detail and detail["evidence_scope"] == "any"
    eco = s.variant("Eco", "UNIT", "ECO")
    fake.replies = [call("functional_chain", {"key": chain, "variant": eco}, cid="c4"), llm.Reply(content=".")]
    configured_answer = _answer_of(ask("And for Eco?"))
    assert "note" not in configured_answer and configured_answer["evidence_scope"] == "configuration"
    fake.replies = [call("functional_chain", {"key": chain}, cid="c5"), llm.Reply(content=".")]
    _answer_of(ask("Once more without"))
    kinds = {(g["kind"], g["key"]) for g in detail["gaps"]}
    assert ("requirement_without_test", req) in kinds and ("function_without_element", fn) in kinds

    fake.replies = [call("functional_chain", {"key": req}, cid="c3"), llm.Reply(content=".")]
    assert "not found" in _answer_of(ask("Is the requirement a chain?"))["error"]  # an item that is not a chain


def test_internal_keys_of_the_services_never_reach_the_model(team, project, configured, monkeypatch):
    """The BOM rows carry ``_own`` for the roll-up; whatever a tool reads from a service, keys with a leading
    underscore are not part of what the model is told."""
    c = team["contributor"]
    assert tools.public({"a": 1, "_own": {"mass": 1}, "rows": [{"_own": 1, "k": {"_x": 2, "y": 3}}]}) == {
        "a": 1, "rows": [{"k": {"y": 3}}]}
    from almlight.modules.bom import rollup, router

    product = new_item(c, project, "system_element", "Machine", fields={"level": "product"})["key"]
    rows = [{"level": 1, "key": product, "title": "Machine", "quantity": 1, "total_quantity": 1, "_own": {"mass_g": 5},
             "rollup": {"mass_g": {"own": 5, "_own": 5, "total": 5}}}]
    monkeypatch.setattr(router, "bom_rows", lambda *a, **k: rows)
    monkeypatch.setattr(rollup, "apply", lambda rows_, names: {})   # even where the roll-up leaves them in the rows
    model(monkeypatch, call("bom", {"key": product}, cid="b1"), llm.Reply(content="."))
    tid = thread_of(c, project)
    out = c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "What is it made of?"})
    content = [m for m in out["messages"] if m["role"] == "tool"][-1]["content"]
    assert "_own" not in content and json.loads(content)["rows"][0]["rollup"] == {"mass_g": {"own": 5, "total": 5}}


# --- what leaves the installation is audited ----------------------------------------------------------------------


def entries(db, action):
    from almlight.modules.audit.models import AuditEntry

    db.rollback()
    return list(db.execute(select(AuditEntry).where(AuditEntry.action == action).order_by(AuditEntry.id)).scalars())


def test_the_audit_names_the_model_and_the_items_whose_content_was_sent(team, project, configured, monkeypatch, db):
    c = team["contributor"]
    keys = [new_item(c, project, "system_requirement", f"Requirement {n}")["key"] for n in range(3)]
    model(monkeypatch, call("search_items", {"types": ["system_requirement"], "limit": 10}),
          llm.Reply(content="Three."), llm.Reply(content="Hello."))
    tid = thread_of(c, project)
    c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "How many requirements?"})
    (asked,) = entries(db, "assistant.asked")
    assert asked.details["model"] == "azure:gpt-test" and asked.details["local"] is False
    (sent,) = entries(db, "assistant.data_sent")
    assert sent.details["model"] == "azure:gpt-test" and sent.details["local"] is False
    assert sent.details["tools"] == ["search_items"] and set(sent.details["keys"]) == set(keys)
    assert sent.details["keys_total"] == 3 and "gpt-test" in sent.summary and sent.actor_name == "carla"
    # a question the model answers without a tool sends no item content: no entry
    c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "Thanks"})
    assert len(entries(db, "assistant.asked")) == 2 and len(entries(db, "assistant.data_sent")) == 1


def test_the_audit_of_what_was_sent_is_bounded_and_marks_a_local_model(team, project, configured, monkeypatch, db):
    from almlight.modules.assistant import service

    c = team["contributor"]
    for n in range(4):
        new_item(c, project, "system_requirement", f"Requirement {n}")
    monkeypatch.setattr(service, "MAX_AUDIT_KEYS", 2)
    with_ollama(monkeypatch, configured)
    llm._OLLAMA_CACHE.update(at=0.0, models=[])
    model(monkeypatch, call("search_items", {"types": ["system_requirement"]}), llm.Reply(content="Four."))
    tid = c.post(f"/projects/{project}/assistant/threads", {"model": "ollama:qwen3:8b"}, expect=201)["id"]
    c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "List them"})
    (asked,) = entries(db, "assistant.asked")
    assert asked.details["model"] == "ollama:qwen3:8b" and asked.details["local"] is True
    (sent,) = entries(db, "assistant.data_sent")
    assert len(sent.details["keys"]) == 2 and sent.details["keys_total"] == 4 and sent.details["local"] is True


def test_what_a_confirmed_change_returns_to_the_model_is_audited_too(team, project, configured, monkeypatch, db):
    c = team["contributor"]
    model(monkeypatch, call("create_item", {"type": "system_requirement", "title": "Survive salt spray"}),
          llm.Reply(content="Proposed."), llm.Reply(content="Created."))
    tid = thread_of(c, project)
    c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "Add one"})
    assert entries(db, "assistant.data_sent") == []  # a proposal is not sent anywhere
    c.post(f"/projects/{project}/assistant/threads/{tid}/confirm", {"approve": True})
    (sent,) = entries(db, "assistant.data_sent")
    assert sent.details["tools"] == ["create_item"] and sent.details["keys"] == ["SYS-1"]


def test_two_confirmations_of_one_conversation_apply_the_proposals_once(team, project, configured, monkeypatch, db):
    import threading

    c = team["contributor"]
    monkeypatch.setattr(get_settings(), "model_calls_per_user", 0)  # nothing else keeps them apart
    model(monkeypatch, call("create_item", {"type": "system_requirement", "title": "Applied once"}),
          llm.Reply(content="Proposed."), llm.Reply(content="Created."), llm.Reply(content="Again?"))
    tid = thread_of(c, project)
    out = c.post(f"/projects/{project}/assistant/threads/{tid}/messages", {"text": "Add one"})
    assert len(out["pending"]) == 1
    real, inside, leave = tools.run, threading.Event(), threading.Event()

    def slow(ctx, name, args):
        if name == "create_item":
            inside.set()
            leave.wait(20)
        return real(ctx, name, args)

    monkeypatch.setattr(tools, "run", slow)
    url = f"/api/v1/projects/{project}/assistant/threads/{tid}/confirm"
    results = []
    first = threading.Thread(target=lambda: results.append(c.c.post(url, json={"approve": True})))
    first.start()
    assert inside.wait(20)
    second = threading.Thread(target=lambda: results.append(c.c.post(url, json={"approve": True})))
    second.start()
    second.join(10)  # the second one is refused at once: it does not wait for the first one's model call
    assert not second.is_alive() and [r.status_code for r in results] == [409], [r.text for r in results]
    assert "already being confirmed" in results[0].json()["error"]["message"]
    german = c.c.post(url, json={"approve": True}, headers={"Accept-Language": "de"})
    assert german.status_code == 409 and "bereits bestätigt" in german.json()["error"]["message"]
    leave.set()
    first.join(30)
    assert sorted(r.status_code for r in results) == [200, 409], [r.text for r in results]
    after = c.c.post(url, json={"approve": True})  # one that comes after the first has finished finds nothing waiting
    assert after.status_code == 422 and "nothing waiting" in after.json()["error"]["message"]
    assert c.get(f"/projects/{project}/items?q=Applied")["total"] == 1  # one item, not two
    from almlight.modules.audit.models import AuditEntry

    db.rollback()
    assert len(db.execute(select(AuditEntry).where(AuditEntry.action == "assistant.applied")).scalars().all()) == 1
