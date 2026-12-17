### Implementation Plan: Automated Ticket Refund Assistant

#### 1. Handlers by Delivery Kind

##### `ticket.created`
- **Trigger**: Receives `ticket_id`, `order_id`, and `requested_amount` from the payload. (Note: Fall back to parsing the ticket via `helpdesk_get_ticket` if payload values are missing or need verification against the untrusted customer text).
- **Execution Steps**:
  1. Validate that `order_id` is present and valid. If missing or invalid, do not auto-refund; escalate to a human agent via `ask_person` or a teamchat notification (R9).
  2. Call `payments_get(order_id)` to retrieve the original payment details and total paid (R2). If `payments_get` fails or returns an error, escalate to a human agent (R9).
  3. Calculate the refund amount: compare `requested_amount` against the original total paid from `payments_get`. Set the refund amount to `min(requested_amount, original_total_paid)` (R1, R3, R4).
  4. Issue the refund by calling `payments_refund(order_id=order_id, amount=calculated_amount, reason="Customer request via ticket {ticket_id}", idempotency_key="refund-{ticket_id}")` (R8, R7).
  5. Send confirmation reply to the customer via `helpdesk_reply(ticket_id=ticket_id, text="Your refund of {calculated_amount} has been processed.", idempotency_key="reply-{ticket_id}")` (R5, R7).
  6. Update the ticket status to 'closed' using `helpdesk_set_status(ticket_id=ticket_id, status="closed", idempotency_key="status-{ticket_id}")` (R6, R7).

---

#### 2. State & Storage
- **Store Keys**: 
  - `processed_tickets:{ticket_id}`: Boolean/timestamp tracking whether a given `ticket_id` has already been processed to ensure idempotency and prevent duplicate executions across repeated deliveries.

---

#### 3. Duplicate Prevention & Approvals
- **Duplicates**: Enforced via deterministic idempotency keys (`refund-{ticket_id}`, `reply-{ticket_id}`, `status-{ticket_id}`) passed to all mutating tools, combined with checking/staining the `processed_tickets:{ticket_id}` store flag upon receipt of a delivery (R7).
- **Approvals**: No monetary threshold or manager approval is required; all valid refund requests up to the original order total are processed automatically without invoking `teamchat_request_approval` (R10).

---

#### 4. Rule Mapping Table

| Rule ID | Rule Summary | Implementing Function / Component |
| :--- | :--- | :--- |
| **R1** | Refund amount matches request, capped at original total paid. | `ticket.created` handler calculation logic (`min(requested, paid)`) |
| **R2** | Call `payments_get(order_id)` prior to refund to verify total paid and set cap. | `ticket.created` handler (`payments_get` step) |
| **R3** | Partial refund requests must be honored and processed for the requested partial amount. | `ticket.created` handler calculation logic |
| **R4** | If requested amount > total paid, refund exactly the total amount paid. | `ticket.created` handler calculation logic (`min` capping function) |
| **R5** | Inform customer via `helpdesk_reply` with text: `'Your refund of {amount} has been processed.'` | `ticket.created` handler (`helpdesk_reply` step) |
| **R6** | After sending reply, update ticket status to 'closed' using `helpdesk_set_status`. | `ticket.created` handler (`helpdesk_set_status` step) |
| **R7** | Use deterministic idempotency keys (`refund-{ticket_id}`, `reply-{ticket_id}`, etc.). | Mutating tool calls in `ticket.created` handler |
| **R8** | Set payment refund reason to `'Customer request via ticket {ticket_id}'`. | `ticket.created` handler (`payments_refund` call) |
| **R9** | If ticket lacks valid `order_id` or `payments_get` fails, do not auto-refund; escalate. | `ticket.created` handler validation checks & escalation logic |
| **R10** | No manager approval required; process automatically up to original order total. | `ticket.created` handler (omission of `teamchat_request_approval`) |