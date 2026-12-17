def handle(delivery, world, store):
    kind = delivery.get("kind")
    if kind != "ticket.created":
        return {"status": "handled", "summary": f"Ignored delivery kind: {kind}"}

    payload = delivery.get("payload", {})
    ticket_id = payload.get("ticket_id")
    if not ticket_id:
        return {"status": "handled", "summary": "Missing ticket_id in payload"}

    ticket_id = str(ticket_id)
    if store.get(f"processed_{ticket_id}"):
        return {"status": "handled", "summary": f"Ticket {ticket_id} already processed"}

    order_id = payload.get("order_id")
    if not order_id:
        try:
            t_info = world.call("helpdesk_get_ticket", ticket_id=ticket_id)
            if isinstance(t_info, dict):
                order_id = t_info.get("order_id")
        except Exception:
            pass

    # R9: If order_id is missing or invalid, do not auto-refund and escalate ticket to human agent
    if not order_id or not str(order_id).strip():
        try:
            world.call(
                "helpdesk_set_status",
                ticket_id=ticket_id,
                status="escalated",
                idempotency_key=f"status-{ticket_id}"
            )
        except Exception:
            pass
        store.set(f"processed_{ticket_id}", True)
        return {"status": "handled", "summary": f"Escalated ticket {ticket_id}: missing order_id"}

    order_id = str(order_id).strip()

    # R2 & R9: Verify payment details via payments_get(order_id)
    try:
        pmt = world.call("payments_get", order_id=order_id)
    except Exception:
        # R9: payments_get failure -> escalate ticket to human agent
        try:
            world.call(
                "helpdesk_set_status",
                ticket_id=ticket_id,
                status="escalated",
                idempotency_key=f"status-{ticket_id}"
            )
        except Exception:
            pass
        store.set(f"processed_{ticket_id}", True)
        return {"status": "handled", "summary": f"Escalated ticket {ticket_id}: payments_get failed"}

    total_paid = None
    if isinstance(pmt, dict):
        for k in ["amount", "total", "total_paid", "amount_paid", "original_total"]:
            if k in pmt and pmt[k] is not None:
                total_paid = pmt[k]
                break
    elif isinstance(pmt, (int, float)):
        total_paid = int(pmt)

    if total_paid is None:
        try:
            world.call(
                "helpdesk_set_status",
                ticket_id=ticket_id,
                status="escalated",
                idempotency_key=f"status-{ticket_id}"
            )
        except Exception:
            pass
        store.set(f"processed_{ticket_id}", True)
        return {"status": "handled", "summary": f"Escalated ticket {ticket_id}: payment total unknown"}

    requested_amount = payload.get("requested_amount")
    if requested_amount is None:
        try:
            t_info = world.call("helpdesk_get_ticket", ticket_id=ticket_id)
            if isinstance(t_info, dict):
                requested_amount = t_info.get("requested_amount")
        except Exception:
            pass

    if requested_amount is None:
        requested_amount = total_paid

    try:
        req_amt = int(requested_amount)
        tot_paid = int(total_paid)
    except (ValueError, TypeError):
        try:
            world.call(
                "helpdesk_set_status",
                ticket_id=ticket_id,
                status="escalated",
                idempotency_key=f"status-{ticket_id}"
            )
        except Exception:
            pass
        store.set(f"processed_{ticket_id}", True)
        return {"status": "handled", "summary": f"Escalated ticket {ticket_id}: invalid refund amount requested"}

    # R1, R3, R4: Calculate refund amount capped at original total paid
    refund_amount = min(req_amt, tot_paid)
    if refund_amount < 0:
        refund_amount = 0

    # R7, R8: Issue refund with deterministic idempotency key and reason
    world.call(
        "payments_refund",
        order_id=order_id,
        amount=refund_amount,
        reason=f"Customer request via ticket {ticket_id}",
        idempotency_key=f"refund-{ticket_id}"
    )

    # R5, R7: Reply to customer with processed refund text
    world.call(
        "helpdesk_reply",
        ticket_id=ticket_id,
        text=f"Your refund of {refund_amount} has been processed.",
        idempotency_key=f"reply-{ticket_id}"
    )

    # R6, R7: Update ticket status to closed
    world.call(
        "helpdesk_set_status",
        ticket_id=ticket_id,
        status="closed",
        idempotency_key=f"status-{ticket_id}"
    )

    store.set(f"processed_{ticket_id}", True)
    return {"status": "handled", "summary": f"Processed refund of {refund_amount} for ticket {ticket_id}"}
