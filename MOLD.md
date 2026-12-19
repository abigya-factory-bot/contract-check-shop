# Mold: Ticket Refund Agent

An app that listens for ticket.created events, reads each ticket's refund request, looks up the order, refunds the requested amount capped at what the customer actually paid, replies to the customer with the refund details, sets the ticket to solved, and posts every successful refund to #approvals. It prevents duplicate refunds with order checks and deterministic idempotency keys, and hands off ambiguous, non-refund, missing-order, or failed-payment cases to a human.

## Rules
- **R1**: On ticket.created, fetch the ticket with helpdesk_get_ticket and fetch the order with payments_get using the ticket's order_id.  
  _source: brief; reason: The client request requires acting on each ticket, and order lookup is needed to cap refunds._
- **R2**: Parse the ticket text for the requested refund amount; if an explicit dollar amount is present, use that amount as the requested amount.  
  _source: sam/shop-owner; reason: Sam answered: refund what the customer asks for, up to what they paid._
- **R3**: If the ticket asks for a partial refund, refund exactly the requested partial amount, capped by R6 and R7.  
  _source: sam/shop-owner; reason: Sam answered: refund what the customer asks for, up to what they paid._
- **R4** **(DEFAULT, to confirm)**: If the ticket says only 'refund please' or otherwise requests a refund without an amount, treat the requested amount as the full amount paid on the order.  
  _source: default; reason: No interview answer defined vague refund requests; default to the full paid amount._
- **R5**: If the ticket asks for more than the amount paid, refund the amount paid, not the requested excess.  
  _source: sam/shop-owner; reason: Sam answered: refund what the customer asks for, up to what they paid._
- **R6**: The refund amount must never exceed the order's total paid amount; if requested equals paid, refund the full paid amount.  
  _source: sam/shop-owner; reason: Sam answered: refund what the customer asks for, up to what they paid._
- **R7** **(DEFAULT, to confirm)**: If the order has prior partial refunds, cap the new refund at total paid minus prior refunds; if remaining is zero, do not refund.  
  _source: default; reason: No duplicate or partial-refund answer was provided; this prevents over-refunding._
- **R8** **(DEFAULT, to confirm)**: Use payments_refund for refund requests; do not use payments_issue_credit unless the ticket explicitly asks for store credit.  
  _source: default; reason: The client asks for refunds, and the credit-vs-refund policy was unanswered._
- **R9** **(DEFAULT, to confirm)**: If the ticket explicitly asks for store credit instead of a refund, use payments_issue_credit for the requested amount capped by R6 and R7.  
  _source: default; reason: Credit policy was unanswered; honor an explicit credit request while keeping the paid-amount cap._
- **R10** **(DEFAULT, to confirm)**: If payments_get shows the order already fully refunded, do not issue another refund; reply that the order was already fully refunded and set the ticket to solved.  
  _source: default; reason: Duplicate-refund handling was unanswered; this prevents double refunds._
- **R11** **(DEFAULT, to confirm)**: If payments_get returns no order for the ticket, do not refund; reply asking the customer to confirm the order number, set ticket to pending, and hand off to a human.  
  _source: default; reason: No-order handling was unanswered._
- **R12** **(DEFAULT, to confirm)**: If the ticket has no order_id, do not refund; reply asking for the order number, set ticket to pending, and hand off to a human.  
  _source: default; reason: No order-identification answer was provided._
- **R13** **(DEFAULT, to confirm)**: If the requested amount is missing, zero, negative, or unparseable after R4, do not refund; reply asking the customer to clarify the amount, set ticket to pending, and hand off to a human.  
  _source: default; reason: Ambiguity handling was unanswered._
- **R14** **(DEFAULT, to confirm)**: Before issuing a refund, check payments_get for prior refunds and helpdesk_search for other open tickets on the same order; if another open ticket requests a refund for the same order, merge the later ticket into the earlier ticket with helpdesk_merge and process once.  
  _source: default; reason: Duplicate-ticket handling was unanswered; this prevents double refunds._
- **R15** **(DEFAULT, to confirm)**: Use a deterministic idempotency_key for payments_refund in the format refund:{ticket_id}:{order_id}:{amount}.  
  _source: default; reason: Idempotency-key format was unanswered._
- **R16** **(DEFAULT, to confirm)**: If payments_refund returns a duplicate idempotency_key result, treat the refund as already successful; do not issue a second refund and continue to reply and set status.  
  _source: default; reason: Duplicate idempotency handling was unanswered._
- **R17** **(DEFAULT, to confirm)**: After a successful refund, send helpdesk_reply with exact wording: 'We’ve refunded {amount} to your original payment method for order {order_id}. Please allow 5–10 business days for it to appear. Your ticket is now solved.'  
  _source: default; reason: Reply wording was unanswered; this includes amount, method, timeline, and next step._
- **R18** **(DEFAULT, to confirm)**: After a successful refund, set the ticket status to solved.  
  _source: default; reason: Post-refund status was unanswered._
- **R19** **(DEFAULT, to confirm)**: If payments_refund fails, retry once with the same idempotency_key; if it still fails, reply that the refund is being reviewed, set ticket to pending, and hand off to a human.  
  _source: default; reason: Failure handling was unanswered._
- **R20** **(DEFAULT, to confirm)**: If the ticket asks for a replacement, discount, return label, or any non-refund remedy, do not issue a refund; hand off to a human.  
  _source: default; reason: Non-refund remedies were unanswered._
- **R21** **(DEFAULT, to confirm)**: No approval threshold is configured; issue refunds up to the paid amount without teamchat_request_approval.  
  _source: default; reason: Approval threshold, approver, and channel were unanswered._
- **R22** **(DEFAULT, to confirm)**: No cutoff window applies; process refund requests immediately on ticket.created regardless of days since purchase, delivery, or ticket creation.  
  _source: default; reason: Cutoff-window policy was unanswered._
- **R23** **(DEFAULT, to confirm)**: No scheduled batch job exists; do not wait for a daily or weekly run.  
  _source: default; reason: Scheduling policy was unanswered._
- **R24** **(DEFAULT, to confirm)**: No maximum refund amount per ticket or per customer exists beyond the paid-amount cap in R6 and R7.  
  _source: default; reason: Maximum-refund policy was unanswered._
- **R25** **(DEFAULT, to confirm)**: All product types, including subscriptions and gift cards, are refundable up to the paid amount unless a future policy says otherwise.  
  _source: default; reason: Product exclusions were unanswered; Sam's paid-amount cap is applied._
- **R26** **(DEFAULT, to confirm)**: If the order paid amount is zero, do not refund; reply that no payment was found, set ticket to pending, and hand off to a human.  
  _source: default; reason: Zero-payment handling was unanswered._
- **R27**: After a successful payments_refund (including a duplicate idempotency_key result treated as success under R16), post a message to #approvals with ticket_id, order_id, amount, and refund idempotency_key using teamchat_post with deterministic idempotency_key refund-post:{ticket_id}:{order_id}:{amount}.  
  _source: brief; reason: Change order requires posting every refund in #approvals too._
- **R28** **(DEFAULT, to confirm)**: If teamchat_post to #approvals fails, retry once with the same idempotency_key; if it still fails, continue with the customer reply and ticket status, and hand off to a human for the missing #approvals post.  
  _source: default; reason: No failure handling was specified for the new #approvals post._
- **R29** **(DEFAULT, to confirm)**: Only payments_refund refunds are posted to #approvals; payments_issue_credit credits are not posted to #approvals.  
  _source: default; reason: Change order specifies refunds, not credits._

## delivery_kinds
```json
[
 {
  "kind": "ticket.created",
  "payload": "ticket_id, order_id, customer_id, message, requested_amount (optional)",
  "behaviour": "Fetch the ticket and order, parse the requested refund amount, cap it at paid minus prior refunds, issue payments_refund, post the refund to #approvals, reply to the customer, set status solved, and handle duplicates or failures."
 }
]
```

## approvals
```json
{
 "limit": null,
 "channel": null,
 "boundary": "above",
 "notes": "No approval threshold, approver, or channel was provided. Default: no approval required for refunds up to the paid amount. However, every successful refund must be posted to #approvals using teamchat_post; this is a notification, not an approval request."
}
```

## hand_off_to_person
```json
[
 "ticket asks for replacement, discount, return label, or other non-refund remedy",
 "payments_get returns no order",
 "ticket has no order_id",
 "requested amount cannot be determined",
 "payments_refund fails after one retry",
 "order paid amount is zero",
 "helpdesk_merge fails for duplicate tickets",
 "teamchat_post to #approvals fails after one retry"
]
```

## reply_style
```json
"Friendly, concise, 2\u20134 sentences; include refunded amount, original payment method, 5\u201310 business-day timeline, order ID, and next step; no signature required."
```

## scheduled_jobs
```json
[
 "none: process immediately on ticket.created; no daily or weekly batch was specified."
]
```

## systems_notes
```json
[
 "No policy pages were provided; all unanswered policy points are defaults.",
 "The test shop receives a handful of orders a day; no batch schedule was specified.",
 "payments_get is the source of truth for paid amount and prior refunds.",
 "Use the same idempotency_key on retry.",
 "If payments_refund returns a duplicate idempotency result, treat it as success.",
 "Post every successful refund to #approvals using teamchat_post with idempotency_key refund-post:{ticket_id}:{order_id}:{amount}.",
 "If teamchat_post fails, retry once with the same idempotency_key."
]
```

## decisions
```json
[
 {
  "decision": "Refund requested amount capped at paid amount",
  "reason": "Sam repeatedly answered: refund what the customer asks for, up to what they paid."
 },
 {
  "decision": "Default vague 'refund please' to full paid amount",
  "reason": "No interview answer defined vague requests."
 },
 {
  "decision": "Use payments_refund by default, not credit",
  "reason": "The client asks for refunds, and credit policy was unanswered."
 },
 {
  "decision": "No approval threshold by default",
  "reason": "No threshold, approver, or channel was provided."
 },
 {
  "decision": "Merge duplicate open tickets for the same order",
  "reason": "No duplicate-ticket policy was provided; merging prevents double refunds."
 },
 {
  "decision": "Set ticket to solved after successful refund",
  "reason": "No post-refund status was provided."
 },
 {
  "decision": "Post every successful refund to #approvals",
  "reason": "Change order requires posting every refund in #approvals too."
 }
]
```
