import json


def get_total_paid(payment_info):
    if payment_info is None:
        return None
    if isinstance(payment_info, (int, float)):
        return int(payment_info)
    if isinstance(payment_info, dict):
        for key in ["amount", "total", "total_paid", "amount_paid", "payment_total", "original_total"]:
            if key in payment_info and isinstance(payment_info[key], (int, float)):
                return int(payment_info[key])
    return None


def escalate_to_person(world, ticket_id, reason):
    try:
        world.call(
            "ask_person",
            persona_id="support",
            question=f"Ticket {ticket_id} requires human intervention: {reason}"
        )
    except Exception:
        pass

    if ticket_id:
        try:
            world.call(
                "helpdesk_set_status",
                ticket_id=ticket_id,
                status="escalated",
                idempotency_key=f"escalate-{ticket_id}"
            )
        except Exception:
            try:
                world.call(
                    "helpdesk_set_status",
                    ticket_id=ticket_id,
                    status="open",
                    idempotency_key=f"escalate-{ticket_id}"
                )
            except Exception:
                pass


def handle(delivery, world, store):
    kind = delivery.get("kind")
    if kind != "ticket.created":
        return {
            "status": "handled",
            "summary": f"Ignored delivery kind '{kind}' as it does not require processing."
        }

    payload = delivery.get("payload", {})
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except Exception:
            payload = {}

    ticket_id = payload.get("ticket_id")
    order_id = payload.get("order_id")
    requested_amount = payload.get("requested_amount")

    if not ticket_id:
        return {
            "status": "handled",
            "summary": "Delivery payload missing ticket_id."
        }

    # R9: Check if ticket contains a valid order_id
    if not order_id:
        escalate_to_person(world, ticket_id, "Missing valid order_id in ticket payload.")
        return {
            "status": "handled",
            "summary": f"Ticket {ticket_id} missing order_id; escalated to human agent."
        }

    # R2 & R9: Call payments_get prior to payments_refund to verify total paid
    try:
        payment_info = world.call("payments_get", order_id=order_id)
    except Exception as e:
        escalate_to_person(world, ticket_id, f"payments_get failed for order_id {order_id}: {e}")
        return {
            "status": "handled",
            "summary": f"payments_get failed for order {order_id}; escalated to human agent."
        }

    total_paid = get_total_paid(payment_info)
    if total_paid is None:
        escalate_to_person(world, ticket_id, f"Could not determine total paid for order {order_id}.")
        return {
            "status": "handled",
            "summary": f"Could not determine total paid for order {order_id}; escalated to human agent."
        }

    # R1, R3, R4: Calculate refund amount capped at original total payment amount
    if requested_amount is not None:
        try:
            req_amt = int(requested_amount)
            refund_amount = min(req_amt, total_paid)
        except (ValueError, TypeError):
            refund_amount = total_paid
    else:
        refund_amount = total_paid

    refund_amount = max(0, refund_amount)

    try:
        # R7 & R8: Issue refund with deterministic idempotency key and reason
        world.call(
            "payments_refund",
            order_id=order_id,
            amount=refund_amount,
            reason=f"Customer request via ticket {ticket_id}",
            idempotency_key=f"refund-{ticket_id}"
        )

        # R5 & R7: Send customer reply confirmation
        world.call(
            "helpdesk_reply",
            ticket_id=ticket_id,
            text=f"Your refund of {refund_amount} has been processed.",
            idempotency_key=f"reply-{ticket_id}"
        )

        # R6 & R7: Update ticket status to closed
        world.call(
            "helpdesk_set_status",
            ticket_id=ticket_id,
            status="closed",
            idempotency_key=f"status-{ticket_id}"
        )
    except Exception as e:
        escalate_to_person(world, ticket_id, f"Execution failed during refund processing: {e}")
        return {
            "status": "handled",
            "summary": f"Error processing ticket {ticket_id}: {e}; escalated to human agent."
        }

    return {
        "status": "handled",
        "summary": f"Successfully processed refund of {refund_amount} for ticket {ticket_id} and closed ticket."
    }


def poll(world, store):
    pass
