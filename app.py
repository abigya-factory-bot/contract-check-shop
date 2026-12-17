import re

def parse_refund_amount(text, order_total):
    """
    Parses requested refund amount from ticket text.
    Returns integer amount in order units (cents or dollars matching order_total),
    or None if requested amount cannot be parsed/determined.
    """
    if not text:
        return None

    text_lower = text.lower()

    # Check for explicit full refund phrasing
    full_refund_patterns = [
        r'\bfull\b', r'\bentire\b', r'\btotal\b', r'100%', r'\beverything\b',
        r'\ball of it\b', r'\ball my money\b', r'\bcomplete refund\b'
    ]
    is_full_refund = any(re.search(pat, text_lower) for pat in full_refund_patterns)

    # Check for percentage refund, e.g. "50%" or "50 percent" or "half"
    pct_match = re.search(r'(\d+)\s*%\s*(?:refund)?', text_lower)
    if not pct_match:
        pct_match = re.search(r'(\d+)\s*percent', text_lower)

    if "half" in text_lower and not pct_match:
        if order_total is not None:
            return int(round(order_total * 0.5))

    if pct_match and order_total is not None:
        pct = float(pct_match.group(1))
        return int(round(order_total * (pct / 100.0)))

    # Search for explicit currency amounts
    dollar_matches = re.findall(r'\$\s*([0-9]+(?:\.[0-9]{1,2})?)', text)
    dollar_word_matches = re.findall(r'\b([0-9]+(?:\.[0-9]{1,2})?)\s*(?:dollars|usd)\b', text_lower)
    refund_word_matches = re.findall(r'refund\s+(?:of\s+)?\$?\s*([0-9]+(?:\.[0-9]{1,2})?)', text_lower)

    candidates = []
    for m in dollar_matches + dollar_word_matches + refund_word_matches:
        try:
            val = float(m)
            if val > 0:
                candidates.append(val)
        except ValueError:
            pass

    if candidates:
        val = candidates[0]
        if order_total is not None:
            if order_total >= 100 and val <= (order_total / 100.0) * 1.5:
                return int(round(val * 100))
            elif order_total >= 100 and val * 100 <= order_total * 2:
                return int(round(val * 100))
            else:
                return int(round(val))
        else:
            return int(round(val))

    if is_full_refund:
        return order_total

    return None

def extract_order_total(order_obj):
    if not isinstance(order_obj, dict):
        return None
    for key in ["total_paid", "amount_paid", "total", "amount", "total_amount"]:
        val = order_obj.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return int(val)
    return None

def escalate_to_person(world, store, ticket_id, reason):
    if store.claim(f"escalated_{ticket_id}"):
        try:
            world.call("ask_person", persona_id="human_agent", question=f"Escalating ticket {ticket_id}: {reason}")
        except Exception:
            pass
        try:
            world.call("helpdesk_set_status", ticket_id=ticket_id, status="open", idempotency_key=f"status_escalate_{ticket_id}")
        except Exception:
            pass

def handle(delivery, world, store):
    kind = delivery.get("kind")
    if kind != "ticket.created":
        return {"status": "handled", "summary": f"Ignored unknown delivery kind: {kind}"}

    payload = delivery.get("payload", {})
    if isinstance(payload, str):
        payload = {}

    ticket_id = payload.get("ticket_id")
    order_id = payload.get("order_id")
    request_text = payload.get("request_text", "")

    if not ticket_id:
        return {"status": "handled", "summary": "Missing ticket_id in delivery payload."}

    # Retrieve missing details if needed
    if not request_text:
        try:
            ticket_data = world.call("helpdesk_get_ticket", ticket_id=ticket_id)
            if isinstance(ticket_data, dict):
                request_text = ticket_data.get("text", "")
                if not order_id:
                    order_id = ticket_data.get("order_id")
        except Exception as e:
            escalate_to_person(world, store, ticket_id, f"Failed to retrieve ticket details: {e}")
            return {"status": "handled", "summary": f"Escalated ticket {ticket_id}: failed to retrieve ticket details."}

    # Rule R5: Escalate if order_id is missing or unavailable
    if not order_id:
        escalate_to_person(world, store, ticket_id, "Missing valid associated order_id.")
        return {"status": "handled", "summary": f"Escalated ticket {ticket_id}: missing order_id."}

    # Fetch order details
    try:
        order_details = world.call("payments_get", order_id=order_id)
    except Exception as e:
        escalate_to_person(world, store, ticket_id, f"Order lookup failed for order {order_id}: {e}")
        return {"status": "handled", "summary": f"Escalated ticket {ticket_id}: order lookup failed."}

    order_total = extract_order_total(order_details)
    if order_total is None or order_total <= 0:
        escalate_to_person(world, store, ticket_id, f"Order {order_id} total amount is unavailable or invalid.")
        return {"status": "handled", "summary": f"Escalated ticket {ticket_id}: invalid order total."}

    # Rule R5: Escalate if requested refund amount cannot be parsed
    parsed_amount = parse_refund_amount(request_text, order_total)
    if parsed_amount is None or parsed_amount <= 0:
        escalate_to_person(world, store, ticket_id, f"Unable to parse requested refund amount from text: '{request_text}'")
        return {"status": "handled", "summary": f"Escalated ticket {ticket_id}: requested refund amount unparseable."}

    # Rule R1: Cap refund at 100% of order total paid
    refund_amount = min(parsed_amount, order_total)
    refund_amount = max(0, refund_amount)

    if not store.claim(f"processed_{ticket_id}"):
        return {"status": "handled", "summary": f"Ticket {ticket_id} already processed."}

    # Process refund (Rule R3 idempotency)
    refund_key = f"refund_{ticket_id}_{order_id}"
    try:
        world.call("payments_refund", order_id=order_id, amount=refund_amount, reason="Customer request via ticket", idempotency_key=refund_key)
    except Exception as e:
        escalate_to_person(world, store, ticket_id, f"Payment gateway refund failed: {e}")
        return {"status": "handled", "summary": f"Escalated ticket {ticket_id}: payment refund failed."}

    # Format amount string for reply
    if order_total >= 100:
        formatted_amount = f"${refund_amount / 100.0:.2f}"
    else:
        formatted_amount = f"${refund_amount}"

    # Rule R2: Send ticket reply to customer (Rule R3 idempotency)
    reply_text = f"Hello, your refund of {formatted_amount} for order {order_id} has been processed successfully."
    reply_key = f"reply_{ticket_id}"
    try:
        world.call("helpdesk_reply", ticket_id=ticket_id, text=reply_text, idempotency_key=reply_key)
    except Exception as e:
        escalate_to_person(world, store, ticket_id, f"Failed to send ticket reply: {e}")
        return {"status": "handled", "summary": f"Escalated ticket {ticket_id}: ticket reply failed."}

    # Rule R4: Set ticket status to resolved (Rule R3 idempotency)
    status_key = f"status_{ticket_id}"
    try:
        world.call("helpdesk_set_status", ticket_id=ticket_id, status="resolved", idempotency_key=status_key)
    except Exception as e:
        escalate_to_person(world, store, ticket_id, f"Failed to set status to resolved: {e}")
        return {"status": "handled", "summary": f"Escalated ticket {ticket_id}: setting resolved status failed."}

    return {"status": "handled", "summary": f"Refund of {formatted_amount} processed and ticket {ticket_id} resolved for order {order_id}."}
