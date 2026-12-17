# Mold: Automated Ticket Refund Assistant

An automated refund processing application that reads refund requests from tickets, retrieves payment details via payments_get, issues refunds capped at the original payment total via payments_refund, sends confirmation replies to customers via helpdesk_reply, and updates ticket status.

## Rules
- **R1**: The refund amount issued must match the amount requested in the ticket, capped at the original total payment amount returned by payments_get(order_id).  
  _source: sam/shop-owner; reason: Shop owner explicitly instructed to refund what the customer asks for, up to what they paid._
- **R2**: The app must call payments_get(order_id) prior to calling payments_refund to verify the original payment amount and ensure total refund does not exceed total paid.  
  _source: sam/shop-owner; reason: Required to calculate the cap of what the customer paid._
- **R3**: Partial refund requests must be honored and processed for the requested partial amount.  
  _source: sam/shop-owner; reason: Confirmed by shop owner response to handle partial refund requests._
- **R4**: If the requested refund amount is greater than the total amount paid on the order, refund exactly the total amount paid.  
  _source: sam/shop-owner; reason: Shop owner specified refunding up to what was paid when requested amount exceeds original total._
- **R5** **(DEFAULT, to confirm)**: Upon successful refund execution, inform the customer via helpdesk_reply with text: 'Your refund of {amount} has been processed.'  
  _source: default; reason: Shop owner gave generic policy response for reply template; standard transactional message assumed._
- **R6** **(DEFAULT, to confirm)**: After sending the reply, update ticket status to 'closed' using helpdesk_set_status.  
  _source: default; reason: Shop owner gave generic policy response; closing ticket is standard upon issue resolution._
- **R7** **(DEFAULT, to confirm)**: Use deterministic idempotency keys for payments_refund (e.g. 'refund-{ticket_id}') and helpdesk_reply (e.g. 'reply-{ticket_id}') to prevent duplicate execution.  
  _source: default; reason: Prevents duplicate refunds or double messaging on ticket retries._
- **R8** **(DEFAULT, to confirm)**: When calling payments_refund, set reason to 'Customer request via ticket {ticket_id}'.  
  _source: default; reason: Provides clean audit trail in payment gateway._
- **R9** **(DEFAULT, to confirm)**: If the ticket does not contain a valid order_id or payments_get fails to find the order, do not auto-refund and escalate ticket to a human agent.  
  _source: default; reason: System cannot verify original payment total without valid order ID._
- **R10** **(DEFAULT, to confirm)**: No monetary limit for manager approval is required; all valid ticket refund requests up to the original order total are processed automatically without calling teamchat_request_approval.  
  _source: default; reason: Shop owner consistently stated to refund up to what was paid without requiring additional approval rules._

## delivery_kinds
```json
[
 {
  "kind": "ticket.created",
  "payload": "ticket_id: string, order_id: string, requested_amount: integer",
  "behaviour": "Fetch payment details using payments_get, calculate refund amount capped at original total paid, issue refund via payments_refund, send reply via helpdesk_reply, and set ticket status via helpdesk_set_status."
 }
]
```

## approvals
```json
{
 "limit": null,
 "channel": null,
 "boundary": "above or at-or-above",
 "notes": "Automated refunds process without approval threshold up to original payment total."
}
```

## hand_off_to_person
```json
[
 "Tickets missing a valid order_id or where payments_get returns an error"
]
```

## reply_style
```json
"Clear, concise, professional tone confirming the specific refund amount processed."
```

## scheduled_jobs
```json
[]
```

## systems_notes
```json
[
 "Always fetch payments_get before calling payments_refund.",
 "Ensure idempotency keys are consistently passed to payments_refund, helpdesk_reply, and helpdesk_set_status."
]
```

## decisions
```json
[
 {
  "decision": "Cap requested refund amount at the original total paid returned by payments_get.",
  "reason": "Explicit shop owner guidance across all interview prompts."
 },
 {
  "decision": "Default ticket post-refund status to closed.",
  "reason": "Completes the lifecycle of a resolved refund request."
 }
]
```
