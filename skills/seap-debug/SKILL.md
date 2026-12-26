---
name: seap-debug
description: "Reduce a defect to its first divergent observation"
---

# Reduce a defect to its first divergent observation

Record version, input, starting state, expected observation and frequency. Preserve the failing run before restarting. Compare an adjacent passing case with the same binary and change one variable. Separate an unavailable service from a rejected request and a stale observation.

## Find the boundary

Instrument the smallest chain from producer to display. Correlate one request ID and generation, not just wall times. If the producer fires twice, inspect duplicate registration and retry; if the consumer sees two values for one request, inspect replay and stale subscriptions. If only the display duplicates, do not change the protocol.

## Prove the repair

Make a deterministic regression fail for the original reason. Change one owner, run the regression and the passing control, then test reset and repeated initialization. If reproduction remains intermittent, report attempts and traces rather than asserting a fix. Remove temporary instrumentation and check that observability needed by the regression remains.
