import re

REFUND_REPLY = ("We’ve refunded {amount} to your original payment method for order {order_id}. "
                "Please allow 5–10 business days for it to appear. Your ticket is now solved.")

CREDIT_REPLY = ("We’ve issued {amount} in store credit for order {order_id}. "
                "Your ticket is now solved.")

NON_REFUND = ("replacement", "replace", "exchange", "return label", "discount",
              "coupon", "warranty", "repair")

SKIP_REFUND_KEYS = ("id", "count", "status", "policy", "reason", "method", "currency",
                    "date", "time", "type", "note", "code", "url", "link", "at")


def _money(cents):
    try:
        return "$%.2f" % (int(cents) / 100.0)
    except Exception:
        return str(cents)


def _amt(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, str):
        v = v.replace(",", "").replace("$", "").strip()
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


def _paid(order):
    for k in ("amount_paid", "paid_amount", "total_paid", "paid", "amount_total",
              "total_amount", "grand_total", "total", "amount"):
        if order.get(k) is not None:
            v = _amt(order[k])
            if v is not None:
                return v
    for k, v in order.items():
        kl = str(k).lower()
        if "refund" in kl:
            continue
        if "paid" in kl or "total" in kl or "amount" in kl:
            a = _amt(v)
            if a is not None:
                return a
    return 0


def _entry_amount(x):
    if isinstance(x, dict):
        for k in ("amount", "amount_cents", "value", "total", "cents", "refunded"):
            if x.get(k) is not None:
                a = _amt(x[k])
                if a is not None:
                    return a
        s = 0
        for k, v in x.items():
            kl = str(k).lower()
            if any(b in kl for b in ("id", "count", "status", "date", "time", "type")):
                continue
            a = _amt(v)
            if a is not None:
                s += a
        return s
    return _amt(x)


def _refunded(order):
    total = 0
    found = False
    for k, v in order.items():
        kl = str(k).lower()
        if "refund" not in kl:
            continue
        if any(b in kl for b in SKIP_REFUND_KEYS):
            continue
        if isinstance(v, list):
            for x in v:
                a = _entry_amount(x)
                if a is not None:
                    total += a
                    found = True
        elif isinstance(v, dict):
            a = _entry_amount(v)
            if a is not None:
                total += a
                found = True
        else:
            a = _amt(v)
            if a is not None:
                total += a
                found = True
    return total if found else 0


def _classify(res):
    if not isinstance(res, dict):
        return "ok"
    vals = " ".join(str(v) for v in res.values()).lower()
    if res.get("duplicate") is True or "duplicate" in vals or "idempotency" in vals:
        return "duplicate"
    if res.get("ok") is False or res.get("success") is False:
        return "fail"
    if res.get("error") or res.get("errors") or res.get("failure"):
        return "fail"
    st = str(res.get("status") or res.get("result") or "").lower()
    if st in ("failed", "failure", "error", "declined", "rejected", "denied",
              "canceled", "cancelled"):
        return "fail"
    return "ok"


def _call_once(world, tool, oid, amount, key, reason):
    for attempt in (0, 1):
        try:
            res = world.call(tool, order_id=oid, amount=amount, reason=reason,
                             idempotency_key=key)
        except Exception as e:
            msg = str(e).lower()
            if "duplicate" in msg or "idempot" in msg:
                return True
            if attempt == 1:
                return False
            continue
        c = _classify(res)
        if c in ("ok", "duplicate"):
            return True
        if attempt == 1:
            return False
    return False


def _post_approvals(world, store, tid, oid, amount, refund_key):
    pkey = "refund-post:%s:%s:%d" % (tid, oid, amount)
    if not store.claim("fx:" + pkey):
        return True
    text = ("Refund issued: ticket_id=%s order_id=%s amount=%s idempotency_key=%s"
            % (tid, oid, _money(amount), refund_key))
    for attempt in (0, 1):
        try:
            res = world.call("teamchat_post", channel="approvals", text=text,
                             idempotency_key=pkey)
        except Exception as e:
            msg = str(e).lower()
            if "duplicate" in msg or "idempot" in msg:
                return True
            if attempt == 1:
                return False
            continue
        c = _classify(res)
        if c in ("ok", "duplicate"):
            return True
        if attempt == 1:
            return False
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


def _ask(world, store, tid, reason):
    k = "ask:%s:%s" % (tid, reason)
    if store.claim(k):
        try:
            world.call("ask_person", persona_id="support",
                       question="Ticket %s needs a human: %s" % (tid, reason))
        except Exception:
            pass


def _handoff(world, store, tid, reason, text=None):
    if text is None:
        text = ("We need a little more information before we can help with this one. "
                "A teammate is reviewing your ticket and will follow up shortly.")
    _reply_status(world, store, tid, text, "pending", "handoff:" + reason)
    _ask(world, store, tid, reason)
    store.set("done:" + tid, True)
    return {"status": "handled", "summary": ("handoff: " + reason)[:500]}


def _looks_refundish(txt):
    t = (txt or "").lower()
    return ("refund" in t) or ("money back" in t) or ("store credit" in t) or ("credit" in t)


def _merge_dup(world, store, tid, tk, oid):
    """R14: if another open ticket exists for the same order, merge the later
    ticket into the earlier one and process once."""
    try:
        res = world.call("helpdesk_search", query=oid) or {}
    except Exception:
        return tid
    ids = res.get("ticket_ids") if isinstance(res, dict) else res
    cands = []
    for other in (ids or []):
        other = str(other)
        if other == tid:
            continue
        try:
            ot = world.call("helpdesk_get_ticket", ticket_id=other) or {}
        except Exception:
            ot = {}
        ost = str(ot.get("status") or "").lower()
        if ost in ("solved", "closed"):
            continue
        cands.append((other, ot))
    if not cands:
        return tid
    other, ot = cands[0]
    for c in cands[1:]:
        a = str(c[1].get("created_at") or "")
        b = str(ot.get("created_at") or "")
        if a and b and a < b:
            other, ot = c
    a_ct = str(tk.get("created_at") or "")
    b_ct = str(ot.get("created_at") or "")
    if a_ct and b_ct and a_ct < b_ct:
        earlier, later = tid, other
    else:
        earlier, later = other, tid
    mkey = "merge:%s:%s" % (later, earlier)
    if store.claim(mkey):
        try:
            world.call("helpdesk_merge", ticket_id=later, into_ticket_id=earlier,
                       idempotency_key=mkey)
        except Exception as e:
            msg = str(e).lower()
            if "duplicate" not in msg and "idempot" not in msg:
                return None
    return earlier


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
        return _handoff(world, store, tid, "ticket fetch failed")

    text = " ".join([str(tk.get("text") or ""), str(p.get("message") or "")]).strip()
    low = text.lower()
    oid = p.get("order_id") or tk.get("order_id")

    if not oid:
        return _handoff(world, store, tid, "no order_id",
                        "We couldn’t find an order number on this ticket, so we can’t process a refund yet (R12). "
                        "Please reply with your order number and a teammate will pick it up right away.")
    oid = str(oid)

    try:
        order = world.call("payments_get", order_id=oid)
    except Exception:
        return _handoff(world, store, tid, "payments_get failed")

    if not order or order.get("found") is False:
        return _handoff(world, store, tid, "order not found",
                        "We couldn’t find an order matching that number, so we can’t issue a refund yet (R11). "
                        "Please confirm your order number and a teammate will follow up.")

    paid = _paid(order)
    refunded = _refunded(order)
    remaining = paid - refunded

    if paid <= 0:
        return _handoff(world, store, tid, "zero paid",
                        "We couldn’t find a payment on order %s, so there’s nothing to refund (R26). "
                        "A teammate will follow up with you shortly." % oid)

    if remaining <= 0:
        _reply_status(world, store, tid,
                      "Order %s is already fully refunded, so there is nothing further to refund (R10). "
                      "Your ticket is now solved." % oid,
                      "solved", "alreadyrefunded")
        store.set("done:" + tid, True)
        return {"status": "handled", "summary": "already fully refunded " + oid}

    credit = "store credit" in low
    if not credit and any(k in low for k in NON_REFUND):
        return _handoff(world, store, tid, "non-refund remedy",
                        "This request isn’t something we can handle as a refund (R20). "
                        "A teammate will review your ticket and follow up with the right option.")

    req = _parse_amount_cents(text)
    if req is None:
        req = _amt(p.get("requested_amount"))
    if req is None:
        req = paid
    if req <= 0:
        return _handoff(world, store, tid, "bad amount",
                        "We couldn’t work out a valid refund amount from your message (R13). "
                        "Please reply with the amount you’d like refunded and a teammate will follow up.")

    amount = min(req, remaining)

    proc_tid = _merge_dup(world, store, tid, tk, oid)
    if proc_tid is None:
        return _handoff(world, store, tid, "merge failed")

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
        return _handoff(world, store, tid, "refund failed",
                        "We couldn’t complete your refund just now, so it’s being reviewed by a teammate (R19). "
                        "Your ticket is pending and we’ll follow up shortly.")

    post_ok = True
    if not credit:
        post_ok = _post_approvals(world, store, proc_tid, oid, amount, key)

    if credit:
        _reply_status(world, store, proc_tid,
                      CREDIT_REPLY.format(amount=_money(amount), order_id=oid),
                      "solved", "credited")
    else:
        _reply_status(world, store, proc_tid,
                      REFUND_REPLY.format(amount=_money(amount), order_id=oid),
                      "solved", "refunded")

    if not post_ok:
        _ask(world, store, proc_tid, "approvals post failed")

    store.set("done:" + tid, True)
    store.set("done:" + proc_tid, True)
    return {"status": "handled", "summary": "refunded %s on %s" % (_money(amount), oid)}


def handle(delivery, world, store):
    kind = delivery.get("kind", "")
    payload = delivery.get("payload") or {}
    if kind == "ticket.created":
        return _ticket(world, store, payload)
    if kind == "approval.decided":
        return {"status": "handled", "summary": "no approvals configured"}
    return {"status": "handled", "summary": "ignored " + str(kind)}
