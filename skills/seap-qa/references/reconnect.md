# Distinguish reconnection from a fresh join

Start an authoritative session with an owner and observer. Change one durable value and one temporary effect. Record an application identity that survives transport replacement. Disconnect the owner, change the durable value again and reconnect. Wait for authoritative readiness with a deadline.

Check the new connection receives the latest state, not a stale snapshot. Confirm the observer sees one logical player, the prior avatar no longer accepts input and one action produces one authoritative effect. Do not compare raw object addresses across processes.

Repeat with a new player as a control. If only the fresh join ran, report reconnect NOT RUN. If the fixture cannot reconnect because the required server is absent, report BLOCKED. If the supported reconnect completes with duplicate effects, capture both event traces and report FAIL. Preserve server and client logs under the same run identifier.
