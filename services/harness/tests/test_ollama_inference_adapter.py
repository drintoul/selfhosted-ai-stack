import asyncio
import json

import httpx
import pytest

from harness.adapters.ollama import OllamaInferenceAdapter, OllamaInferenceError
from harness.contracts.v1.inference import EmbeddingRequest, InferenceMessage, InferenceRequest, ModelRole

ROLE_MODELS = {
    ModelRole.ROUTER: "test-router-model",
    ModelRole.SYNTHESIZER: "test-synthesizer-model",
    ModelRole.EMBEDDINGS: "test-embeddings-model",
}
CORRELATION_ID = "corr-test-0001"


def make_adapter(handler, *, max_retries=0):
    requests = []
    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="http://ollama.test")
    adapter = OllamaInferenceAdapter(
        base_url="http://ollama.test",
        role_models=ROLE_MODELS,
        embedding_num_threads=8,
        timeout=httpx.Timeout(1.0),
        max_retries=max_retries,
        retry_backoff_ms=0,
        correlation_id_header="X-Correlation-ID",
        client=client,
    )
    return adapter, client, requests


def chat_response(model="test-router-model", content="ok"):
    return {
        "model": model,
        "message": {"role": "assistant", "content": content},
        "prompt_eval_count": 3,
        "eval_count": 2,
    }


def chat_request(role=ModelRole.ROUTER):
    return InferenceRequest(
        role=role,
        messages=[InferenceMessage(role="user", content="test prompt")],
        max_tokens=32,
        temperature=0.25,
        correlation_id=CORRELATION_ID,
    )


def run_generate(adapter, request):
    return asyncio.run(adapter.generate(request))


def run_embed(adapter, request):
    return asyncio.run(adapter.embed(request))


def test_generate_posts_chat_request_with_role_model_and_correlation_header():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=chat_response())

    adapter, _, _ = make_adapter(handler)
    response = run_generate(adapter, chat_request())

    assert response.content == "ok"
    assert response.prompt_tokens == 3
    assert response.completion_tokens == 2
    assert response.correlation_id == CORRELATION_ID
    assert len(seen) == 1
    outbound = seen[0]
    assert outbound.url.path == "/api/chat"
    assert outbound.headers["X-Correlation-ID"] == CORRELATION_ID
    payload = json.loads(outbound.content)
    assert payload["model"] == "test-router-model"
    assert payload["stream"] is False
    assert payload["think"] is False
    assert payload["options"] == {"temperature": 0.25, "num_predict": 32}
    assert payload["messages"] == [{"role": "user", "content": "test prompt"}]


@pytest.mark.parametrize(
    ("role", "expected_model"),
    [
        (ModelRole.ROUTER, "test-router-model"),
        (ModelRole.SYNTHESIZER, "test-synthesizer-model"),
    ],
)
def test_generate_uses_configured_alias_for_each_chat_role(role, expected_model):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=chat_response(model=expected_model))

    adapter, _, _ = make_adapter(handler)
    run_generate(adapter, chat_request(role=role))
    assert json.loads(seen[0].content)["model"] == expected_model


def test_embed_posts_inputs_and_parses_embeddings():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"model": "test-embeddings-model", "embeddings": [[0.1, 0.2], [0.3, 0.4]]})

    adapter, _, _ = make_adapter(handler)
    response = run_embed(
        adapter,
        EmbeddingRequest(inputs=["first", "second"], correlation_id=CORRELATION_ID),
    )

    assert response.embeddings == [[0.1, 0.2], [0.3, 0.4]]
    assert response.correlation_id == CORRELATION_ID
    assert seen[0].url.path == "/api/embed"
    assert json.loads(seen[0].content) == {
        "model": "test-embeddings-model",
        "input": ["first", "second"],
        "options": {"num_thread": 8},
    }


def test_retryable_status_is_retried_within_bound():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(500, json={"error": "temporary"})
        return httpx.Response(200, json=chat_response())

    adapter, _, _ = make_adapter(handler, max_retries=1)
    response = run_generate(adapter, chat_request())
    assert response.content == "ok"
    assert calls == 2


def test_retry_exhaustion_raises_after_bounded_attempts():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(500, json={"error": "still failing"})

    adapter, _, _ = make_adapter(handler, max_retries=1)
    with pytest.raises(OllamaInferenceError, match="HTTP 500"):
        run_generate(adapter, chat_request())
    assert calls == 2


def test_transport_error_is_retried():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("connection failed", request=request)
        return httpx.Response(200, json=chat_response())

    adapter, _, _ = make_adapter(handler, max_retries=1)
    response = run_generate(adapter, chat_request())
    assert response.content == "ok"
    assert calls == 2


def test_deterministic_client_error_is_not_retried():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(400, json={"error": "bad request"})

    adapter, _, _ = make_adapter(handler, max_retries=3)
    with pytest.raises(OllamaInferenceError, match="HTTP 400"):
        run_generate(adapter, chat_request())
    assert calls == 1


def test_malformed_json_raises_adapter_error():
    def handler(request):
        return httpx.Response(200, content=b"not-json")

    adapter, _, _ = make_adapter(handler)
    with pytest.raises(OllamaInferenceError, match="malformed JSON"):
        run_generate(adapter, chat_request())


def test_missing_chat_token_count_raises_adapter_error():
    def handler(request):
        data = chat_response()
        del data["prompt_eval_count"]
        return httpx.Response(200, json=data)

    adapter, _, _ = make_adapter(handler)
    with pytest.raises(OllamaInferenceError, match="prompt_eval_count"):
        run_generate(adapter, chat_request())


def test_missing_chat_content_raises_adapter_error():
    def handler(request):
        return httpx.Response(200, json={"model": "test-router-model", "prompt_eval_count": 1, "eval_count": 1})

    adapter, _, _ = make_adapter(handler)
    with pytest.raises(OllamaInferenceError, match="message.content"):
        run_generate(adapter, chat_request())


def test_missing_embeddings_raises_adapter_error():
    def handler(request):
        return httpx.Response(200, json={"model": "test-embeddings-model"})

    adapter, _, _ = make_adapter(handler)
    with pytest.raises(OllamaInferenceError, match="embeddings"):
        run_embed(adapter, EmbeddingRequest(inputs=["test"], correlation_id=CORRELATION_ID))


def test_unsafe_correlation_id_is_rejected_before_http_request():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=chat_response())

    adapter, _, _ = make_adapter(handler)
    request = InferenceRequest(
        role=ModelRole.ROUTER,
        messages=[InferenceMessage(role="user", content="test prompt")],
        max_tokens=32,
        temperature=0,
        correlation_id="unsafe\nheader",
    )
    with pytest.raises(OllamaInferenceError, match="correlation ID"):
        run_generate(adapter, request)
    assert calls == 0


def test_incomplete_role_mapping_is_rejected():
    with pytest.raises(ValueError, match="exactly"):
        OllamaInferenceAdapter(
            base_url="http://ollama.test",
            role_models={ModelRole.ROUTER: "test-router-model"},
            embedding_num_threads=8,
            timeout=httpx.Timeout(1.0),
            max_retries=0,
            retry_backoff_ms=0,
            correlation_id_header="X-Correlation-ID",
        )
