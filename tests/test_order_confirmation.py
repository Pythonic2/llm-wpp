from datetime import timedelta
from unittest.mock import patch

import pytest
from django.urls import reverse
from django.utils import timezone

from saas.models import BusinessUnit, CatalogItem, Message, Order
from saas.order_confirmation import PROPOSAL_KEY
from saas.tasks import analyze_conversation, answer_inbound_message

pytestmark = pytest.mark.django_db


@pytest.fixture
def order_flow(tenant_data):
    prefix = "saas.tasks"
    with (
        patch(f"{prefix}.conversation_ai_lock") as lock,
        patch(f"{prefix}.answer_with_rag", return_value="Como posso ajudar?"),
        patch(f"{prefix}.select_media_for_question", return_value=None),
        patch(f"{prefix}.send_whatsapp_text", side_effect=(f"wamid.order-out-{i}" for i in range(20))) as send,
        patch(f"{prefix}.notify_pending_order.delay") as notify,
        patch("saas.order_confirmation.suggest_order_lines") as suggest,
    ):
        lock.return_value.acquire.return_value = True

        def associate(company_id, messages, candidates):
            return [
                {"catalog_item_id": item["id"], "evidence_message_id": item["evidence_ids"][0], "quantity": "2"}
                for item in candidates
            ]

        def receive(text, **kwargs):
            return Message.objects.create(
                company=tenant_data["company"], conversation=tenant_data["conversation"],
                external_id=f"wamid.order-in-{Message.objects.count()}", direction=Message.Direction.INBOUND,
                text=text, ai_status=Message.AIStatus.QUEUED, **kwargs,
            )

        def process(inbound):
            answer_inbound_message.run(inbound.pk)
            return Message.objects.get(response_to=inbound)

        suggest.side_effect = associate
        unit = tenant_data["company"].business_units.get(is_default=True)
        product = CatalogItem.objects.create(company=tenant_data["company"], business_unit=unit, name="Chopeira")
        service = CatalogItem.objects.create(
            company=tenant_data["company"], business_unit=unit, name="Instalação",
            kind=CatalogItem.Kind.SERVICE,
        )
        yield receive, process, product, service, send, notify, suggest


def test_order_confirmation_records_items_and_preserves_original_context_on_review(
    order_flow, tenant_data, client, django_capture_on_commit_callbacks,
):
    receive, process, product, service, _, notify, _ = order_flow
    source = receive("Quero comprar 2 chopeiras e contratar instalação", sent_at=timezone.now())
    prompt = process(source)
    assert "Podemos seguir com seu pedido" in prompt.text
    assert "Instalação" in prompt.text and "Chopeira" in prompt.text
    assert not Order.objects.exists()
    notify.assert_not_called()

    confirmation = receive("Sim, pode seguir com meu pedido!", raw_payload={"context": {"id": prompt.external_id}})
    with django_capture_on_commit_callbacks(execute=True):
        acknowledgment = process(confirmation)
        answer_inbound_message.run(confirmation.pk)
    assert "equipe conferir" in acknowledgment.text
    order = Order.objects.get()
    assert order.status == Order.Status.PENDING
    assert order.source_message == source
    assert order.total is None and order.approved_by is None
    assert {item["catalog_item_id"] for item in order.items} == {str(product.pk), str(service.pk)}
    assert all(not item["reviewed"] and item["unit_price"] is None for item in order.items)
    assert order.request_context["messages"] == [{"message_id": source.pk, "text": source.text}]
    assert order.request_context["question"]["text"] == prompt.text
    assert order.request_context["reply"]["text"] == confirmation.text
    notify.assert_called_once_with(str(order.pk))

    detail = reverse("api-order-detail", args=[order.company_id, order.pk])
    decision = reverse("api-order-decision", args=[order.company_id, order.pk, "approve"])
    client.force_login(tenant_data["other"])
    assert client.get(detail).status_code == 404
    client.force_login(tenant_data["user"])
    assert client.post(decision).status_code == 400
    replacement = CatalogItem.objects.create(
        company=order.company, business_unit=order.business_unit, name="Locação", kind=CatalogItem.Kind.SERVICE,
    )
    response = client.patch(detail, {
        "items": [{**order.items[0], "catalog_item_id": str(replacement.pk), "quantity": "1",
                   "unit_price": "50", "reviewed": True}],
        "payment_provider": "mercado_pago", "payment_method": "pix",
    }, content_type="application/json")
    assert response.status_code == 200, response.json()
    assert response.json()["items"][0]["name"] == "Locação"
    assert response.json()["items"][0]["source"] == "human"
    assert response.json()["request_context"] == order.request_context
    assert response.json()["status"] == Order.Status.PENDING
    assert client.post(decision).status_code == 200


@pytest.mark.parametrize("text", [
    "Quanto custa uma chopeira?", "Quero saber o preço da chopeira", "Quero um orçamento para chopeira",
    "Não quero comprar chopeira", "Quero contratar", "Sim",
])
def test_non_requests_never_get_order_proposals(order_flow, text):
    receive, process, _, _, _, notify, _ = order_flow
    outgoing = process(receive(text))
    assert PROPOSAL_KEY not in outgoing.raw_payload
    assert not Order.objects.exists()
    notify.assert_not_called()


def test_lead_analysis_cannot_create_order_even_when_it_detects_purchase(order_flow):
    receive, _, product, _, _, notify, _ = order_flow
    source = receive("Quero comprar uma chopeira")
    with patch("saas.tasks.analyze_sales_conversation", return_value={
        "temperature": "hot", "score": 90, "summary": "Solicitou chopeira",
        "buying_signals": [], "objections": [], "recommended_action": "Revisar",
        "order_requested": True, "order_source_message_id": source.pk,
        "order": {"items": [{"name": product.name}]},
    }):
        analyze_conversation.run(source.conversation_id)
    assert not Order.objects.exists()
    notify.assert_not_called()


@pytest.mark.parametrize("case", ["negative", "conditional", "question", "other_quote", "interrupted", "expired", "failed", "stale", "inactive"])
def test_non_matching_or_invalid_acceptance_does_not_create_order(order_flow, case):
    receive, process, item, _, _, notify, _ = order_flow
    prompt = process(receive("Quero comprar uma chopeira"))
    text, kwargs = "Sim", {}
    if case == "negative":
        text = "Não quero mais"
    elif case == "conditional":
        text = "Sim, se tiver desconto"
    elif case == "question":
        text = "Sim?"
    elif case == "other_quote":
        kwargs["raw_payload"] = {"context": {"id": "wamid.other-question"}}
    elif case == "interrupted":
        process(receive("Qual é a cor?"))
    elif case == "expired":
        Message.objects.filter(pk=prompt.pk).update(sent_at=timezone.now() - timedelta(hours=25))
    elif case == "failed":
        Message.objects.filter(pk=prompt.pk).update(status=Message.Status.FAILED)
    elif case == "stale":
        kwargs["sent_at"] = prompt.sent_at - timedelta(minutes=1)
    elif case == "inactive":
        CatalogItem.objects.filter(pk=item.pk).update(is_active=False)
    process(receive(text, **kwargs))
    assert not Order.objects.exists()
    notify.assert_not_called()


def test_correction_requires_new_confirmation_with_updated_item(order_flow):
    receive, process, _, service, _, _, suggest = order_flow
    first = process(receive("Quero comprar uma chopeira"))
    correction = receive("Na verdade, prefiro instalação")
    suggest.side_effect = None
    suggest.return_value = [{"catalog_item_id": str(service.pk), "evidence_message_id": correction.pk, "quantity": None}]
    revised = process(correction)
    assert "Instalação" in revised.text and "Chopeira" not in revised.text
    assert not Order.objects.exists()
    process(receive("Confirmo", raw_payload={"context": {"id": revised.external_id}}))
    order = Order.objects.get()
    assert order.items[0]["name"] == "Instalação"
    assert [message["message_id"] for message in order.request_context["messages"]] == [first.response_to_id, correction.pk]


def test_ai_can_associate_item_from_a_second_customer_message(order_flow):
    receive, process, item, _, _, _, suggest = order_flow
    source = receive("Quero fazer um pedido")
    first_reply = process(source)
    assert PROPOSAL_KEY not in first_reply.raw_payload
    details = receive("A chopeira", sent_at=timezone.now())
    process(details)
    process(receive("Pode encaminhar"))
    order = Order.objects.get()
    assert order.source_message_id == source.pk
    assert order.items[0]["catalog_item_id"] == str(item.pk)
    suggest.assert_called_once()


def test_request_can_refer_to_an_item_the_customer_already_mentioned(order_flow):
    receive, process, _, service, _, _, _ = order_flow
    inquiry = receive("Vocês fazem instalação?")
    assert PROPOSAL_KEY not in process(inquiry).raw_payload
    source = receive("Quero contratar")
    assert service.name in process(source).text
    process(receive("Confirmo"))
    order = Order.objects.get()
    assert order.source_message_id == source.pk
    assert order.items[0]["evidence_text"] == inquiry.text


@pytest.mark.parametrize("case", ["other_company", "other_unit", "duplicate_name", "foreign_message", "duplicate_item"])
def test_catalog_association_rejects_invalid_items_and_evidence(order_flow, tenant_data, case):
    receive, process, product, _, _, _, suggest = order_flow
    source = receive("Quero comprar uma chopeira")
    item_id, evidence_id = str(product.pk), source.pk
    if case in {"other_company", "other_unit", "duplicate_name"}:
        company = tenant_data["company_b"] if case == "other_company" else tenant_data["company"]
        unit = company.business_units.get(is_default=True)
        if case == "other_unit":
            unit = BusinessUnit.objects.create(company=company, name="Filial", slug="filial")
        item_id = str(CatalogItem.objects.create(company=company, business_unit=unit, name="Chopeira", sku="other").pk)
    if case == "foreign_message":
        evidence_id = source.pk + 1000
    line = {"catalog_item_id": item_id, "evidence_message_id": evidence_id, "quantity": "1"}
    suggest.side_effect = None
    suggest.return_value = [line, line] if case == "duplicate_item" else [line]
    assert PROPOSAL_KEY not in process(source).raw_payload
    assert not Order.objects.exists()


def test_existing_pending_order_blocks_new_proposal_until_human_decision(order_flow):
    receive, process, _, _, _, _, _ = order_flow
    process(receive("Quero contratar instalação"))
    process(receive("Sim"))
    order = Order.objects.get()
    assert PROPOSAL_KEY not in process(receive("Quero comprar uma chopeira")).raw_payload
    order.status = Order.Status.REJECTED
    order.decided_at = timezone.now()
    order.save(update_fields=["status", "decided_at"])

    process(receive("Sim"))
    assert Order.objects.count() == 1
    process(receive("Quero comprar uma chopeira"))
    process(receive("Confirmo"))
    assert Order.objects.count() == 2


def test_failed_send_never_leaves_a_confirmable_question(order_flow):
    receive, process, _, _, send, _, _ = order_flow
    source = receive("Quero uma chopeira")
    send.side_effect = [TimeoutError("envio incerto"), "wamid.normal-reply"]
    with pytest.raises(TimeoutError):
        answer_inbound_message.run(source.pk)
    assert Message.objects.get(response_to=source).status == Message.Status.FAILED
    process(receive("Pode seguir"))
    assert not Order.objects.exists()


def test_existing_customer_message_prevents_stale_question(order_flow):
    receive, _, _, _, _, _, _ = order_flow
    source = receive("Quero uma chopeira")
    receive("Não quero mais")
    answer_inbound_message.run(source.pk)
    assert not Message.objects.filter(response_to=source).exists()
    assert not Order.objects.exists()


@pytest.mark.parametrize(("follow_up", "creates_order"), [("Obrigado!", True), ("Não quero mais", False)])
def test_queued_acceptance_is_invalidated_only_by_a_pending_change(order_flow, follow_up, creates_order):
    receive, process, _, _, _, _, _ = order_flow
    process(receive("Quero uma chopeira"))
    acceptance = receive("Sim")
    receive(follow_up)
    process(acceptance)
    assert Order.objects.exists() is creates_order
