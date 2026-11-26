from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from saas.services import (
    _compact_conversation_context,
    _compact_rag_context,
    _generation_config,
    _log_gemini_usage,
    analyze_sales_conversation,
    answer_with_rag,
    greeting_response,
    send_whatsapp_text,
    split_text,
)

def test_split_text(): assert len(split_text("Uma frase. " * 100, size=100, overlap=20)) > 1

def test_greeting_response_recognizes_simple_greetings():
    assert greeting_response("Oi!") == "Olá! Tudo bem? Como posso ajudar você hoje?"
    assert greeting_response("BOA TARDE") == "Olá! Tudo bem? Como posso ajudar você hoje?"
    assert greeting_response("Olá, quero saber o prazo") is None


def test_customer_generation_config_limits_output_and_thinking(settings):
    settings.GEMINI_CHAT_MODEL = "gemini-3.1-flash-lite"
    settings.GEMINI_THINKING_LEVEL = "minimal"
    config = _generation_config(200)
    assert config.max_output_tokens == 200
    assert config.thinking_config.thinking_level.value == "MINIMAL"


def test_generation_config_omits_thinking_for_incompatible_model(settings):
    settings.GEMINI_CHAT_MODEL = "gemini-2.5-flash"
    settings.GEMINI_THINKING_LEVEL = "minimal"
    config = _generation_config(200)
    assert config.max_output_tokens == 200
    assert config.thinking_config is None


def test_usage_log_handles_metadata_and_configurable_cost(caplog, settings):
    settings.GEMINI_CHAT_MODEL = "gemini-test"
    settings.GEMINI_INPUT_COST_PER_MILLION = 1
    settings.GEMINI_OUTPUT_COST_PER_MILLION = 2
    settings.GEMINI_THINKING_COST_PER_MILLION = 3
    response = SimpleNamespace(usage_metadata=SimpleNamespace(
        prompt_token_count=100,
        candidates_token_count=20,
        thoughts_token_count=10,
        total_token_count=130,
    ))
    with caplog.at_level("INFO", logger="saas.services"):
        _log_gemini_usage(response, 0.25, "test")
    assert "input_tokens=100" in caplog.text
    assert "thinking_tokens=10" in caplog.text
    assert "estimated_cost_usd=0.00017000" in caplog.text


def test_usage_log_handles_missing_metadata(caplog, settings):
    settings.GEMINI_INPUT_COST_PER_MILLION = 0
    settings.GEMINI_OUTPUT_COST_PER_MILLION = 0
    settings.GEMINI_THINKING_COST_PER_MILLION = 0
    with caplog.at_level("INFO", logger="saas.services"):
        _log_gemini_usage(SimpleNamespace(), 0.1, "test")
    assert "total_tokens=0" in caplog.text


@patch("saas.models.Message.objects.filter")
@patch("saas.models.Conversation.objects.select_related")
def test_conversation_context_uses_recent_messages_and_sales_summary(
    select_related, message_filter, settings
):
    settings.GEMINI_HISTORY_MAX_MESSAGES = 2
    conversation = SimpleNamespace(
        contact=SimpleNamespace(name="Ana"),
        lead_stage="proposta",
        analysis_summary="Busca implantação neste mês.",
        objections=["Prazo"],
        buying_signals=["Pediu proposta"],
    )
    select_related.return_value.get.return_value = conversation
    messages = [
        SimpleNamespace(direction="out", text="Consigo enviar hoje."),
        SimpleNamespace(direction="in", text="Qual é o prazo?"),
    ]
    queryset = message_filter.return_value.exclude.return_value.exclude.return_value
    queryset.order_by.return_value.__getitem__.return_value = list(reversed(messages))

    summary, history = _compact_conversation_context(10, current_message_id=99)

    assert "Nome: Ana" in summary
    assert "Pediu proposta" in summary
    assert history == "ATENDENTE: Consigo enviar hoje.\nCLIENTE: Qual é o prazo?"
    queryset.order_by.return_value.__getitem__.assert_called_once_with(slice(None, 2, None))


def test_rag_context_limits_and_deduplicates_chunks(settings):
    settings.GEMINI_RAG_CHUNK_MAX_CHARS = 20
    chunks = [
        SimpleNamespace(content="Informação repetida e muito extensa"),
        SimpleNamespace(content="Informação repetida e muito extensa"),
        SimpleNamespace(content="Outra informação"),
    ]
    context = _compact_rag_context(chunks)
    assert context.count("Informação repetida") == 1
    assert "Outra informação" in context

@patch("saas.services.retrieve_context")
@patch("saas.services.gemini_client")
@pytest.mark.django_db
def test_greeting_uses_company_instructions_without_querying_knowledge_base(client_factory, retrieve, tenant_data):
    client = Mock()
    client.models.generate_content.return_value.text = "Olá! Como posso ajudar?"
    client_factory.return_value = client

    assert answer_with_rag(tenant_data["company"].pk, "Olá!") == "Olá! Como posso ajudar?"
    retrieve.assert_not_called()
    prompt = client.models.generate_content.call_args.kwargs["contents"]
    assert tenant_data["company"].ai_instructions in prompt

@patch("saas.services.retrieve_context")
@patch("saas.services.gemini_client")
@pytest.mark.django_db
def test_rag_uses_retrieved_context(client_factory, retrieve, settings, tenant_data):
    tenant_data["company"].ai_instructions = "Atenda como uma confeiteira alegre e objetiva."
    tenant_data["company"].save(update_fields=["ai_instructions"])
    retrieve.return_value = [SimpleNamespace(content="A política permite troca em 7 dias.")]
    client = Mock(); client.models.generate_content.return_value.text = "A troca pode ser feita em 7 dias."
    client_factory.return_value = client
    assert answer_with_rag(tenant_data["company"].pk, "Qual o prazo?") == "A troca pode ser feita em 7 dias."
    prompt = client.models.generate_content.call_args.kwargs["contents"]
    config = client.models.generate_content.call_args.kwargs["config"]
    assert "A política permite troca em 7 dias." in prompt
    assert "Atenda como uma confeiteira alegre e objetiva." in prompt
    assert "REGRAS OBRIGATÓRIAS DO SISTEMA" in prompt
    assert "use exclusivamente <contexto_confiavel> e os dados comerciais de <catalogo_publico>" in prompt
    assert config.max_output_tokens == settings.GEMINI_MAX_OUTPUT_TOKENS

@patch("saas.services.retrieve_context")
@patch("saas.services.gemini_client")
@pytest.mark.django_db
def test_rag_removes_context_introduction_from_answer(client_factory, retrieve, settings, tenant_data):
    retrieve.return_value = [SimpleNamespace(content="A empresa oferece consultoria e suporte.")]
    client = Mock()
    client.models.generate_content.return_value.text = (
        "Com base no contexto, os principais serviços oferecidos pela empresa são consultoria e suporte."
    )
    client_factory.return_value = client

    assert answer_with_rag(tenant_data["company"].pk, "Quais serviços vocês oferecem?") == (
        "Os principais serviços oferecidos pela empresa são consultoria e suporte."
    )


@patch("saas.models.Message.objects.filter")
@patch("saas.models.Conversation.objects.select_related")
@patch("saas.services.gemini_client")
def test_sales_analysis_keeps_gemini_client_alive(client_factory, select_related, message_filter, settings):
    conversation = SimpleNamespace(
        pk=7,
        contact=SimpleNamespace(name="Cliente"),
        analysis_summary="",
        buying_signals=[],
        objections=[],
    )
    select_related.return_value.get.return_value = conversation
    message_filter.return_value.exclude.return_value.order_by.return_value.__getitem__.return_value = []
    client = Mock()
    client.models.generate_content.return_value.text = (
        '{"temperature":"warm","score":60,"summary":"Tem interesse.",'
        '"buying_signals":["Perguntou sobre a solução"],"objections":[],'
        '"recommended_action":"Entender o prazo."}'
    )
    client_factory.return_value = client

    result = analyze_sales_conversation(conversation.pk)

    assert result["temperature"] == "warm"
    client.models.generate_content.assert_called_once()
    config = client.models.generate_content.call_args.kwargs["config"]
    assert config.max_output_tokens == settings.GEMINI_ANALYSIS_MAX_OUTPUT_TOKENS
    assert config.response_mime_type == "application/json"
    assert result["order_source_message_id"] is None


@patch("saas.models.Message.objects.filter")
@patch("saas.models.Conversation.objects.select_related")
@patch("saas.services.gemini_client")
def test_sales_analysis_requires_valid_order_source_id(client_factory, select_related, message_filter):
    select_related.return_value.get.return_value = SimpleNamespace(
        pk=7, company_id="company-test", contact=SimpleNamespace(name="Cliente"),
        analysis_summary="", buying_signals=[], objections=[],
    )
    message_filter.return_value.exclude.return_value.order_by.return_value.__getitem__.return_value = [
        SimpleNamespace(pk=42, direction="in", text="Quero um leite")
    ]
    client = Mock()
    client.models.generate_content.return_value.text = (
        '{"temperature":"hot","score":90,"summary":"Pedido de leite.",'
        '"buying_signals":[],"objections":[],"recommended_action":"Revisar pedido.",'
        '"order_requested":true,"order_source_message_id":42,"order":{"items":[]}}'
    )
    client_factory.return_value = client

    result = analyze_sales_conversation(7)

    assert result["order_source_message_id"] == 42
    prompt = client.models.generate_content.call_args.kwargs["contents"]
    assert "CLIENTE [ID 42]: Quero um leite" in prompt
    client.models.generate_content.return_value.text = (
        '{"temperature":"hot","score":90,"summary":"Pedido de leite.",'
        '"buying_signals":[],"objections":[],"recommended_action":"Revisar pedido.",'
        '"order_requested":true,"order_source_message_id":"42","order":{"items":[]}}'
    )
    assert analyze_sales_conversation(7)["order_source_message_id"] is None

@patch("saas.services.httpx.post")
def test_whatsapp_sender_uses_cloud_api(post, settings):
    settings.WHATSAPP_ACCESS_TOKEN = "token"
    response = Mock(); response.json.return_value = {"messages": [{"id": "wamid.out"}]}; post.return_value = response
    assert send_whatsapp_text(SimpleNamespace(phone_number_id="test-number"), "5511999", "Resposta") == "wamid.out"
    assert post.call_args.kwargs["json"]["messaging_product"] == "whatsapp"
    response.raise_for_status.assert_called_once()

@patch("saas.services.httpx.post")
def test_whatsapp_sender_normalizes_brazilian_mobile_before_sending(post, settings):
    settings.WHATSAPP_ACCESS_TOKEN = "token"
    accepted = Mock(status_code=200)
    accepted.json.return_value = {"messages": [{"id": "wamid.out"}]}
    post.return_value = accepted

    assert send_whatsapp_text(SimpleNamespace(phone_number_id="test-number"), "558398413751", "Resposta") == "wamid.out"
    assert post.call_count == 1
    assert post.call_args.kwargs["json"]["to"] == "5583998413751"


@patch("saas.services.httpx.get")
@patch("saas.services.access_token_for_number", return_value="test-token")
def test_template_list_rejects_unapproved_or_variable_templates(token, get):
    from saas.services import list_static_utility_templates

    get.return_value.json.return_value = {"data": [
        {"name": "pedido_pronto", "language": "pt_BR", "status": "APPROVED", "category": "UTILITY",
         "components": [{"type": "BODY", "text": "Seu pedido está pronto."}]},
        {"name": "pedido_variavel", "language": "pt_BR", "status": "APPROVED", "category": "UTILITY",
         "components": [{"type": "BODY", "text": "Olá {{1}}"}]},
        {"name": "promocao", "language": "pt_BR", "status": "APPROVED", "category": "MARKETING",
         "components": [{"type": "BODY", "text": "Promoção"}]},
    ]}
    number = SimpleNamespace(business_account_id="123")
    assert list_static_utility_templates(number) == [
        {"name": "pedido_pronto", "language": "pt_BR", "body": "Seu pedido está pronto."},
    ]
