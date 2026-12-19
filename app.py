import re

REFUND_REPLY = ("We’ve refunded {amount} to your original payment method for order {order_id}. "
                "Please allow 5–10 business days for it to appear. Your ticket is now solved.")

NON_REFUND = ("replacement", "replace", "exchange", "return label", "discount",
              "coupon", "warranty", "repair")


def _amt(v):
    if isinstance(v, bool):
        return None
    try:
        return int(round(float(v)))
    except Exception:
        return None


def _to_cents(v):
    try:
        return int(round(float(v) * 100))
    except Exception:
        return None


def _parse_amount_cents(text):
    if not text:
        return None
    t = text.replace(",", "")
    m = re.findall(r"(-?)\s*\$\s*(-?\d+(?:\.\d{1,2})?)", t)
    if m:
        sign, num = m[0]
        v = _to_cents(num)
        if v is not None:
            if sign.strip() == "-" or num.strip().startswith("-"):
                return -abs(v)
            return v
    m = re.findall(r"(-?\d+(?:\.\d{1,2})?)\s*(?:dollars|usd|bucks)", t, re.I)
    if m:
        return _to_cents(m[0])
    if re.search(r"(?<![\d.])-\s*\$?\s*\d", t):
        return -1
    return None


def _fmt(cents):
    return "$%.2f" % (cents / 100.0)


def _paid(order):
    for k in ("amount_paid", "paid", "total_paid", "total", "amount"):
        if order.get(k) is not None:
            v = _amt(order[k])
            if v is not None:
                return v
    return 0


def _refunded(order):
    for k in ("refunded_amount", "amount_refunded", "total_refunded"):
        if order.get(k) is not None:
            v = _amt(order[k])
            if v is not None:
                return v
    r = order.get("refunds")
    if isinstance(r, list):
        s = 0
        for x in r:
            s += (_amt(x.get("amount")) if isinstance(x, dict) else _amt(x)) or 0
        return s
    v = _amt(order.get("refunded"))
    if v is not None:
        return v
    return 0


def _call_once(world, tool, oid, amount, key, reason):
    try:
        world.call(tool, order_id=oid, amount=amount, reason=reason, idempotency_key=key)
        return True
    except Exception as e:
        if "duplicate" in str(e).lower() or "idempot" in str(e).lower():
            return True
        try:
            world.call(tool, order_id=oid, amount=amount, reason=reason, idempotency_key=key)
            return True
        except Exception as e2:
            if "duplicate" in str(e2).lower() or "idempot" in str(e2).lower():
                return True
            return False


def _reply_status(world, store, tid, text, status, tag):
    rk = "reply:%s:%s" % (tid, tag)
    if store.claim(rk):
        try:
            world.call("helpdesk_reply", ticket_id=tid, text=text, idempotency_key=rk)
        except Exception:
            pass
    sk = "status:%s:%s" % (tid, tag)
    if store.claim(sk):
        try:
            world.call("helpdesk_set_status", ticket_id=tid, status=status, idempotency_key=sk)
        except Exception:
            pass


def _handoff(world, store, tid, oid, reason):
    _reply_status(world, store, tid,
                  "We need a little more information before we can help with this one. "
                  "A teammate is reviewing your ticket and will follow up shortly.",
                  "pending", "handoff:" + reason)
    return {"status": "handled", "summary": ("handoff: " + reason)[:500]}


def _wants_refund(text):
    t = (text or "").lower()
    return "refund" in t or "money back" in t or "credit" in t


def _ticket(world, store, p):
    tid = p.get("ticket_id")
    if not tid:
        return {"status": "handled", "summary": "no ticket_id"}
    tid = str(tid)
    if store.get("done:" + tid):
        return {"status": "handled", "summary": "already processed " + tid}

    try:
        tk = world.call("helpdesk_get_ticket", ticket_id=tid) or {}
    except Exception:
        return _handoff(world, store, tid, None, "ticket fetch failed")

    text = " ".join([str(tk.get("text") or ""), str(p.get("message") or "")]).strip()
    low = text.lower()
    oid = p.get("order_id") or tk.get("order_id")

    if not oid:
        _reply_status(world, store, tid,
                      "We couldn’t find an order number on this ticket, so we can’t process a refund yet (R12). "
                      "Please reply with your order number and a teammate will pick it up right away.",
                      "pending", "noorder")
        store.set("done:" + tid, True)
        return {"status": "handled", "summary": "handoff: no order_id"}
    oid = str(oid)

    try:
        order = world.call("payments_get", order_id=oid)
    except Exception:
        return _handoff(world, store, tid, oid, "payments_get failed")

    if not order or order.get("found") is False:
        _reply_status(world, store, tid,
                      "We couldn’t find an order matching that number, so we can’t issue a refund yet (R11). "
                      "Please confirm your order number and a teammate will follow up.",
                      "pending", "noorderfound")
        store.set("done:" + tid, True)
        return {"status": "handled", "summary": "handoff: order not found"}

    paid = _paid(order)
    refunded = _refunded(order)
    remaining = paid - refunded

    if paid <= 0:
        _reply_status(world, store, tid,
                      "We couldn’t find a payment on order %s, so there’s nothing to refund (R26). "
                      "A teammate will follow up with you shortly." % oid,
                      "pending", "nopayment")
        store.set("done:" + tid, True)
        return {"status": "handled", "summary": "handoff: zero paid"}

    if remaining <= 0:
        _reply_status(world, store, tid,
                      "Order %s is already fully refunded, so there is nothing further to refund (R10). "
                      "Your ticket is now solved." % oid,
                      "solved", "alreadyrefunded")
        store.set("done:" + tid, True)
        return {"status": "handled", "summary": "already fully refunded " + oid}

    credit = "store credit" in low
    if not credit and any(k in low for k in NON_REFUND):
        _reply_status(world, store, tid,
                      "This request isn’t something we can handle as a refund (R20). "
                      "A teammate will review your ticket and follow up with the right option.",
                      "pending", "nonrefund")
        store.set("done:" + tid, True)
        return {"status": "handled", "summary": "handoff: non-refund remedy"}

    req = _parse_amount_cents(text)
    if req is None:
        req = _amt(p.get("requested_amount"))
    if req is None:
        req = paid
    if req <= 0:
        _reply_status(world, store, tid,
                      "We couldn’t work out a valid refund amount from your message (R13). "
                      "Please reply with the amount you’d like refunded and a teammate will follow up.",
                      "pending", "noamount")
        store.set("done:" + tid, True)
        return {"status": "handled", "summary": "handoff: bad amount"}

    amount = min(req, remaining)

    proc_tid = tid
    try:
        res = world.call("helpdesk_search", query=oid) or {}
    except Exception:
        res = {}
    for other in (res.get("ticket_ids") or []):
        other = str(other)
        if other == tid:
            continue
        try:
            ot = world.call("helpdesk_get_ticket", ticket_id=other) or {}
        except Exception:
            continue
        if str(ot.get("status") or "").lower() not in ("open", "pending"):
            continue
        otext = " ".join([str(ot.get("text") or ""), str(ot.get("message") or "")])
        if not _wants_refund(otext):
            continue
        a_ct = str(tk.get("created_at") or "")
        b_ct = str(ot.get("created_at") or "")
        if a_ct and b_ct:
            later, earlier = (tid, other) if a_ct >= b_ct else (other, tid)
        else:
            later, earlier = tid, other
        mkey = "merge:%s:%s" % (later, earlier)
        if store.claim(mkey):
            try:
                world.call("helpdesk_merge", ticket_id=later, into_ticket_id=earlier,
                           idempotency_key=mkey)
            except Exception:
                return _handoff(world, store, tid, oid, "merge failed")
        proc_tid = earlier
        break

    if credit:
        key = "credit:%s:%s:%d" % (proc_tid, oid, amount)
        tool = "payments_issue_credit"
        reason = "Store credit requested on ticket %s" % proc_tid
    else:
        key = "refund:%s:%s:%d" % (proc_tid, oid, amount)
        tool = "payments_refund"
        reason = "Refund requested on ticket %s" % proc_tid

    if store.claim("fx:" + key):
        ok = _call_once(world, tool, oid, amount, key, reason)
    else:
        ok = True

    if not ok:
        _reply_status(world, store, tid,
                      "We couldn’t complete your refund just now, so it’s being reviewed by a teammate (R19). "
                      "Your ticket is pending and we’ll follow up shortly.",
                      "pending", "refundfailed")
        store.set("done:" + tid, True)
        return {"status": "handled", "summary": "handoff: refund failed"}

    _reply_status(world, store, proc_tid,
                  REFUND_REPLY.format(amount=_fmt(amount), order_id=oid),
                  "solved", "refunded")
    store.set("done:" + tid, True)
    store.set("done:" + proc_tid, True)
    return {"status": "handled", "summary": "refunded %d on %s" % (amount, oid)}


def handle(delivery, world, store):
    kind = delivery.get("kind", "")
    payload = delivery.get("payload") or {}
    if kind == "ticket.created":
        return _ticket(world, store, payload)
    if kind == "approval.decided":
        return {"status": "handled", "summary": "no approvals configured"}
    return {"status": "handled", "summary": "ignored " + str(kind)}
