import re


def get_order_paid_amount(order_data):
    if not isinstance(order_data, dict):
        return None
    for key in ["amount_paid", "paid_amount", "total_paid", "amount", "total", "price", "paid"]:
        val = order_data.get(key)
        if val is not None:
            if isinstance(val, float):
                return int(round(val * 100))
            elif isinstance(val, int) and val > 0:
                return val
            elif isinstance(val, dict) and "amount" in val:
                return get_order_paid_amount(val)
    return None


def parse_requested_amount(text, order_total_cents):
    if not text or not isinstance(text, str):
        return None

    text_lower = text.lower()

    refund_keywords = ["refund", "reimburse", "return", "money back", "credit"]
    if not any(kw in text_lower for kw in refund_keywords):
        return None

    refund_patterns = [
        r"refund\s+(?:of\s+)?\$\s*(\d+(?:\.\d{1,2})?)\b",
        r"\$\s*(\d+(?:\.\d{1,2})?)\s+refund\b",
        r"(\d+(?:\.\d{1,2})?)\s*(?:dollars|usd)\s+refund\b",
        r"refund\s+(?:of\s+)?(\d+(?:\.\d{1,2})?)\s*(?:dollars|usd)\b",
        r"refund\s+(?:of\s+)?(\d+(?:\.\d{1,2})?)\b",
    ]
    for pat in refund_patterns:
        match = re.search(pat, text_lower)
        if match:
            val_str = match.group(1)
            try:
                val = float(val_str)
                cents = int(round(val * 100))
                if cents > 0:
                    return cents
            except ValueError:
                pass

    full_refund_indicators = [
        "full refund",
        "total refund",
        "entire refund",
        "complete refund",
        "refund all",
        "refund everything",
        "100% refund",
        "refund 100%",
        "refund my order",
        "refund the order",
        "refund this order",
        "refund order",
        "full amount",
    ]
    if any(ind in text_lower for ind in full_refund_indicators):
        return order_total_cents

    dollar_matches = re.findall(
        r"\$\s*(\d+(?:\.\d{1,2})?)|(\d+(?:\.\d{1,2})?)\s*(?:dollars|usd)", text_lower
    )
    amounts = []
    for m in dollar_matches:
        val_str = m[0] or m[1]
        if val_str:
            try:
                val = float(val_str)
                cents = int(round(val * 100))
                if cents > 0:
                    amounts.append(cents)
            except ValueError:
                pass

    if len(amounts) == 1:
        return amounts[0]
    elif len(amounts) > 1:
        return amounts[-1]

    general_refund_phrases = [
        "want a refund",
        "like a refund",
        "request a refund",
        "requesting a refund",
        "process a refund",
        "issue a refund",
        "please refund",
        "refund me",
        "need a refund",
        "ask for a refund",
        "refund",
    ]
    if any(phrase in text_lower for phrase in general_refund_phrases):
        return order_total_cents

    return None


def escalate_ticket(world, store, ticket_id, reason):
    escalation_key = f"escalated_{ticket_id}"
    if store.claim(escalation_key):
        try:
            world.call(
                "helpdesk_set_status",
                ticket_id=ticket_id,
                status="escalated",
                idempotency_key=f"status_escalated_{ticket_id}",
            )
        except Exception:
            pass
        try:
            world.call(
                "ask_person",
                persona_id="human_agent",
                question=f"Escalated ticket {ticket_id}: {reason}",
            )
        except Exception:
            pass


def handle(delivery, world, store):
    kind = delivery.get("kind")
    payload = delivery.get("payload", {})

    if kind != "ticket.created":
        return {
            "status": "handled",
            "summary": f"Ignored delivery kind '{kind}'",
        }

    ticket_id = payload.get("ticket_id")
    order_id = payload.get("order_id")
    request_text = payload.get("request_text") or payload.get("text")

    if not ticket_id:
        return {
            "status": "handled",
            "summary": "Ticket created event missing ticket_id",
        }

    ticket_data = None
    try:
        ticket_data = world.call("helpdesk_get_ticket", ticket_id=ticket_id)
    except Exception:
        pass

    if isinstance(ticket_data, dict):
        if not request_text:
            request_text = (
                ticket_data.get("text")
                or ticket_data.get("summary")
                or ticket_data.get("description")
            )
        if not order_id:
            order_id = ticket_data.get("order_id")

    if not order_id:
        escalate_ticket(world, store, ticket_id, "Missing valid associated order_id")
        return {
            "status": "handled",
            "summary": f"Escalated ticket {ticket_id}: missing order_id",
        }

    try:
        order_data = world.call("payments_get", order_id=order_id)
    except Exception as e:
        escalate_ticket(world, store, ticket_id, f"Order lookup failed for order {order_id}: {e}")
        return {
            "status": "handled",
            "summary": f"Escalated ticket {ticket_id}: order lookup failed",
        }

    order_total = get_order_paid_amount(order_data)
    if not order_total or order_total <= 0:
        escalate_ticket(world, store, ticket_id, f"Invalid order total for order {order_id}")
        return {
            "status": "handled",
            "summary": f"Escalated ticket {ticket_id}: order details unavailable",
        }

    requested_amount = None
    if isinstance(payload.get("requested_amount"), (int, float)):
        req_val = payload["requested_amount"]
        requested_amount = int(round(req_val * 100)) if isinstance(req_val, float) else req_val
    elif isinstance(payload.get("amount"), (int, float)):
        req_val = payload["amount"]
        requested_amount = int(round(req_val * 100)) if isinstance(req_val, float) else req_val

    if requested_amount is None:
        requested_amount = parse_requested_amount(request_text, order_total)

    if requested_amount is None or requested_amount <= 0:
        escalate_ticket(
            world,
            store,
            ticket_id,
            "Requested refund amount could not be parsed or determined",
        )
        return {
            "status": "handled",
            "summary": f"Escalated ticket {ticket_id}: requested refund amount unparseable",
        }

    refund_amount = min(requested_amount, order_total)

    refund_claim_key = f"processed_refund_{ticket_id}"
    if store.claim(refund_claim_key):
        try:
            world.call(
                "payments_refund",
                order_id=order_id,
                amount=refund_amount,
                reason=f"Automated refund for ticket {ticket_id}",
                idempotency_key=f"refund_{ticket_id}_{order_id}",
            )
        except Exception as e:
            escalate_ticket(
                world, store, ticket_id, f"Payment refund tool call failed: {e}"
            )
            return {
                "status": "handled",
                "summary": f"Escalated ticket {ticket_id}: payment refund failed",
            }

        reply_text = (
            f"Hello, we have processed a refund of ${refund_amount / 100:.2f} "
            f"for your order {order_id}. Thank you for contacting support."
        )
        try:
            world.call(
                "helpdesk_reply",
                ticket_id=ticket_id,
                text=reply_text,
                idempotency_key=f"reply_{ticket_id}",
            )
        except Exception:
            pass

        try:
            world.call(
                "helpdesk_set_status",
                ticket_id=ticket_id,
                status="resolved",
                idempotency_key=f"status_{ticket_id}",
            )
        except Exception:
            pass

    return {
        "status": "handled",
        "summary": (
            f"Successfully processed refund of ${refund_amount / 100:.2f} "
            f"for order {order_id} on ticket {ticket_id}"
        ),
    }
