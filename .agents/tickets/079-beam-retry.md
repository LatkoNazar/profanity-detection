---
id: 079-beam-retry
status: in-progress
blocked_by: []
---
# Retry exhausted constrained CTC searches

Retry width 16 once at width 32 only if no legal final prefixes survive.
Keep valid blank winners, ordinary results, n-best limits and other widths unchanged.
Verify through public decoder tests and replay the frozen E077 case 535.
