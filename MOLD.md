# Mold: Automated Ticket Refund App

An automated workflow application that reads customer refund requests from support tickets, issues refunds up to the total amount paid on the original order, and notifies the customer via support ticket reply.

## Rules
- **R1**: Refund the exact amount requested by the customer on the ticket, up to a maximum of 100% of the total amount paid on the order (cap at total order value).  
  _source: sam/shop-owner; reason: Explicitly confirmed across multiple interview responses by the shop owner._
- **R2**: Send a ticket reply to the customer informing them of the refund amount processed.  
  _source: client request; reason: Core requirement specified in client request and confirmed in interviews._
- **R3** **(DEFAULT, to confirm)**: Include an idempotency_key on all payments_refund and helpdesk_reply calls to prevent duplicate transactions or replies.  
  _source: default; reason: Standard safe API integration practice to handle duplicate events or gateway retries._
- **R4** **(DEFAULT, to confirm)**: Set ticket status to resolved after successfully processing the refund and sending customer notification.  
  _source: default; reason: Standard helpdesk ticket lifecycle completion._
- **R5** **(DEFAULT, to confirm)**: Escalate ticket to a human agent if the refund amount cannot be parsed or if order details are unavailable.  
  _source: default; reason: Safety fallback when automated logic cannot determine requested amount or order validity._

## delivery_kinds
```json
[
 {
  "kind": "ticket.created",
  "payload": "ticket_id, order_id, request_text",
  "behaviour": "Fetch order details, parse requested refund amount, refund up to total paid amount, reply to ticket, and set ticket status to resolved."
 }
]
```

## approvals
```json
{
 "limit": null,
 "channel": null,
 "boundary": "above or at-or-above",
 "notes": "No manual approval threshold configured; automatically refund up to the order paid amount."
}
```

## hand_off_to_person
```json
[
 "Tickets where requested refund amount cannot be determined or parsed",
 "Tickets missing a valid associated order_id or failing order lookup"
]
```

## reply_style
```json
"Clear, professional, and concise. Must state the processed refund amount and reference the order."
```

## scheduled_jobs
```json
[]
```

## systems_notes
```json
[
 "Use idempotency keys for payments_refund and helpdesk_reply.",
 "Retry payment gateway errors with exponential backoff before escalating."
]
```

## decisions
```json
[
 {
  "decision": "Automatically cap refund amount at order total paid rather than escalating.",
  "reason": "Confirmed by shop owner: 'Refund what the customer asks for, up to what they paid.'"
 }
]
```
