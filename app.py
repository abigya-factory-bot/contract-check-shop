import re

def parse_requested_amount(text, order_total_cents):
    """
    Parses customer request text for a requested refund amount in cents.
    If full refund requested, returns order_total_cents.
    Returns integer cents or None if unparseable.
    """
    if not text:
        return None

    text_lower = text.lower()

    # Match dollar values like $50, $50.00, $1,250.50
    dollar_matches = re.findall(r'\$\s*(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)', text)
    if dollar_matches:
        val_str = dollar_matches[0].replace(',', '')
        try:
            val = float(val_str)
            return int(round(val * 100))
        except ValueError:
            pass

    # Match values followed by currency terms like "50 dollars", "50.00 usd"
    currency_matches = re.findall(r'(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)\s*(?:dollars|usd|eur|gbp|cad)', text_lower)
    if currency_matches:
        val_str = currency_matches[0].replace(',', '')
        try:
            val = float(val_str)
            return int(round(val * 100))
        except ValueError:
            pass

    # Match patterns like "refund of 50" or "refund 50.00"
    refund_matches = re.findall(r'refund\s+(?:of\s+)?(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)', text_lower)
    if refund_matches:
        val_str = refund_matches[0].replace(',', '')
        try:
            val = float(val_str)
            return int(round(val * 100))
        except ValueError:
            pass

    # Match keywords representing full refund
    full_refund_keywords = [
        "full refund", "entire refund", "complete refund",
        "total refund", "refund everything", "refund all", "100% refund"
    ]
    if any(kw in text_lower for kw in full_refund_keywords):
        return order_total_cents

    return None


def extract_order_paid_amount(order_data):
    """
    Extracts the total paid amount in cents from payment order details.
    """
    if not isinstance(order_data, dict):
        return None

    for field in ["paid_amount", "amount_paid", "total_paid", "total_amount", "amount", "total"]:
        if field in order_data and order_data[field] is not None:
            val = order_data[field]
            if isinstance(val, float):
                return int(round(val * 100))
            if isinstance(val, int):
                return val
    return None


def escalate(world, ticket_id, reason):
    """
    Rule R5 Fallback / Escalation logic when ticket cannot be processed automatically.
    """
    try:
        world.call(
            "ask_person",
            persona_id="support_agent",
            question=f"Escalated ticket {ticket_id}: {reason}"
        )
    except Exception:
        pass

    try:
        world.call(
            "helpdesk_set_status",
            ticket_id=ticket_id,
            status="open",
            idempotency_key=f"status_escalate_{ticket_id}"
        )
    except Exception:
        pass


def handle(delivery, world, store):
    kind = delivery.get("kind")
    if kind != "ticket.created":
        return {
            "status": "handled",
            "summary": f"Ignored delivery kind '{kind}'."
        }

    payload = delivery.get("payload", {})
    ticket_id = payload.get("ticket_id")
    order_id = payload.get("order_id")
    request_text = payload.get("request_text")

    if not ticket_id:
        return {
            "status": "handled",
            "summary": "Missing ticket_id in delivery payload."
        }

    # Deduplication check
    claim_key = f"processed_ticket_{ticket_id}"
    if not store.claim(claim_key):
        return {
            "status": "handled",
            "summary": f"Ticket {ticket_id} already processed or being processed."
        }

    # Retrieve ticket details if order_id or request_text missing
    if not order_id or not request_text:
        try:
            ticket_data = world.call("helpdesk_get_ticket", ticket_id=ticket_id)
            if isinstance(ticket_data, dict):
                if not order_id:
                    order_id = ticket_data.get("order_id")
                if not request_text:
                    request_text = ticket_data.get("text") or ticket_data.get("request_text")
        except Exception:
            pass

    # R5: Escalate if order_id missing
    if not order_id:
        escalate(world, ticket_id, "Missing valid order_id for ticket.")
        return {
            "status": "handled",
            "summary": f"Escalated ticket {ticket_id}: missing order_id."
        }

    # Fetch order details
    try:
        order_data = world.call("payments_get", order_id=order_id)
    except Exception as e:
        escalate(world, ticket_id, f"Failed to retrieve order details: {str(e)}")
        return {
            "status": "handled",
            "summary": f"Escalated ticket {ticket_id}: order details unavailable."
        }

    order_paid_cents = extract_order_paid_amount(order_data)
    if order_paid_cents is None or order_paid_cents <= 0:
        escalate(world, ticket_id, f"Order {order_id} has invalid or zero paid amount.")
        return {
            "status": "handled",
            "summary": f"Escalated ticket {ticket_id}: invalid order paid amount."
        }

    # Parse refund amount requested
    requested_cents = parse_requested_amount(request_text, order_paid_cents)
    if requested_cents is None or requested_cents <= 0:
        escalate(world, ticket_id, "Could not parse requested refund amount from ticket.")
        return {
            "status": "handled",
            "summary": f"Escalated ticket {ticket_id}: refund amount could not be parsed."
        }

    # Rule R1: Cap refund amount at 100% of order total paid
    refund_amount_cents = min(requested_cents, order_paid_cents)

    # Issue Refund
    refund_key = f"refund_{ticket_id}_{order_id}"
    try:
        world.call(
            "payments_refund",
            order_id=order_id,
            amount=refund_amount_cents,
            reason=f"Automated ticket refund for ticket {ticket_id}",
            idempotency_key=refund_key
        )
    except Exception as e:
        escalate(world, ticket_id, f"Payment refund error: {str(e)}")
        return {
            "status": "handled",
            "summary": f"Escalated ticket {ticket_id}: payment refund failed."
        }

    # Rule R2: Send ticket reply
    formatted_amount = f"${refund_amount_cents / 100:.2f}"
    reply_text = f"Hello, we have processed a refund of {formatted_amount} for your order {order_id}."
    reply_key = f"reply_{ticket_id}"
    try:
        world.call(
            "helpdesk_reply",
            ticket_id=ticket_id,
            text=reply_text,
            idempotency_key=reply_key
        )
    except Exception:
        pass

    # Rule R4: Set ticket status to resolved
    status_key = f"status_{ticket_id}"
    try:
        world.call(
            "helpdesk_set_status",
            ticket_id=ticket_id,
            status="resolved",
            idempotency_key=status_key
        )
    except Exception:
        pass

    return {
        "status": "handled",
        "summary": f"Successfully processed refund of {formatted_amount} for order {order_id} on ticket {ticket_id} and resolved ticket."
    }
