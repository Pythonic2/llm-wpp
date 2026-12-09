"""Publish invalidations only after persistence succeeds."""

from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .events import queue_change
from .models import Conversation, ConversationReadState, MerchantCheckout, Message, Order, Sale, SalePayment


@receiver(post_save, sender=Order)
@receiver(post_delete, sender=Order)
def order_changed(sender, instance, **kwargs):
    fields = kwargs.get("update_fields")
    if fields is not None and not ({"status", "items", "total", "summary", "notes"} & fields):
        return
    queue_change(company_id=instance.company_id, kind="order")


@receiver(post_save, sender=Sale)
@receiver(post_delete, sender=Sale)
def sale_changed(sender, instance, **kwargs):
    queue_change(company_id=instance.company_id, kind="sale")


@receiver(post_save, sender=SalePayment)
def sale_payment_changed(sender, instance, **kwargs):
    queue_change(company_id=instance.sale.company_id, kind="sale")


@receiver(post_save, sender=MerchantCheckout)
def merchant_checkout_changed(sender, instance, **kwargs):
    queue_change(company_id=instance.order.company_id, kind="order")


@receiver(post_save, sender=Message)
def message_changed(sender, instance, created, update_fields, **kwargs):
    if not created and update_fields is not None and not (
        {"text", "status", "transcription", "attachment", "attachment_error", "ai_status"} & update_fields
    ):
        return
    queue_change(
        company_id=instance.company_id, kind="message",
        conversation_id=instance.conversation_id, direction=instance.direction,
    )


@receiver(post_save, sender=Conversation)
def conversation_changed(sender, instance, created, update_fields, **kwargs):
    if not created and update_fields is not None and not (
        {"ai_paused", "status", "assigned_to", "last_message_at", "lead_temperature"} & update_fields
    ):
        return
    queue_change(company_id=instance.company_id, kind="conversation")


@receiver(post_save, sender=ConversationReadState)
def read_state_changed(sender, instance, created, update_fields, **kwargs):
    if not created and (update_fields is None or "last_read_message_id" in update_fields):
        queue_change(company_id=instance.conversation.company_id, user_id=instance.user_id, kind="read")
