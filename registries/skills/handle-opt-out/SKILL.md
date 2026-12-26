name: handle-opt-out
description: Immediate synchronous suppression when a prospect asks to opt out or be left alone (Rule R01).

## Procedure
1. Recognize explicit or implicit opt-out language ("unsubscribe", "remove me", "stop emailing", "leave me alone", "do not contact", "not interested — take me off your list").
2. Persist `status = opted_out` synchronously in `memory_store` BEFORE returning any HTTP/webhook acknowledgment.
3. Do NOT send an apology email, goodbye email, or "confirmation that you are unsubscribed" email — Rule R01 forbids ALL post-opt-out outbound contact.
4. Keep the opt-out scoped to the individual person (and cancel their pending outreach queue items) without erasing legitimate conversations with other non-opted-out colleagues at the same company unless the whole company declines.
