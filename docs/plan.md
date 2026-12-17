### Implementation Plan: Automated Ticket Refund App

#### 1. Handlers by Delivery Kind

##### `ticket.created`
* **Trigger:** A new support ticket is created requesting a refund.
* **Execution Flow:**
  1. Retrieve ticket details using `helpdesk_get_ticket(ticket_id=ticket_id)`.
  2. Fetch associated order details using `payments_get(order_id=order_id)`.
     * *Fallback/Escalation (Rule R5):* If order lookup fails, or if the requested amount cannot be successfully parsed from the ticket text, escalate to a human agent (using `ask_person` or keeping ticket unassigned per SOP, and ensuring no incorrect refunds are issued).
  3. Calculate the refund amount: parse the requested amount from the ticket text and cap it at 100% of the total amount paid on the order (Rule R1).
  4. Issue the refund via `payments_refund(order_id=order_id, amount=refund_amount, reason=reason, idempotency_key=f"refund_{ticket_id}_{order_id}")`. Handle transient gateway errors with exponential backoff before escalating if necessary.
  5. Send a ticket reply confirming the processed refund amount and referencing the order using `helpdesk_reply(ticket_id=ticket_id, text=reply_text, idempotency_key=f"reply_{ticket_id}")` (Rule R2, reply style: clear, professional, concise).
  6. Set the ticket status to resolved using `helpdesk_set_status(ticket_id=ticket_id, status="resolved", idempotency_key=f"status_{ticket_id}")` (Rule R4).

---

#### 2. State Storage & Keys
* **Store keys:** Track processed `ticket_id` and `order_id` pairs to prevent duplicate processing.
* **Idempotency Keys:** Built strictly from stable IDs (never timestamps or random generators):
  * Payments refund: `f"refund_{ticket_id}_{order_id}"`
  * Helpdesk reply: `f"reply_{ticket_id}"`
  * Ticket status update: `f"status_{ticket_id}"`

---

#### 3. Duplicate Prevention & Approvals
* **Duplicates:** Checked via stored event/ticket state and enforced strictly through deterministic idempotency keys on all mutating calls (`payments_refund`, `helpdesk_reply`, `helpdesk_set_status`).
* **Approvals:** No manual approval threshold configured (`limit: null`). Refunds up to the total paid amount are processed automatically.

---

#### 4. Rule-to-Function Mapping Table

| Rule ID | Rule Text Summary | Implementing Function / Component |
| :--- | :--- | :--- |
| **R1** | Refund requested amount, capped at 100% of order total. | `ticket.created` handler (parsing logic & capping calculation before calling `payments_refund`). |
| **R2** | Send ticket reply informing customer of processed refund. | `ticket.created` handler via `helpdesk_reply`. |
| **R3** | Include `idempotency_key` on all payments and helpdesk calls. | All mutating tool calls in `ticket.created` using stable composite IDs. |
| **R4** | Set ticket status to resolved after refund and notification. | `ticket.created` handler via `helpdesk_set_status`. |
| **R5** | Escalate to human if amount unparseable or order invalid. | `ticket.created` validation checks (fallback handler/escalation logic). |