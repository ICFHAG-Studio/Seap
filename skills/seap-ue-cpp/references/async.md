# Thread handoff

For stalls or sporadic destruction crashes mark the calling thread and draw the wait graph. Snapshot immutable inputs on the owning thread. Use worker tasks for independent computation, not unsafe object access. Post results back without a circular wait; compare generation and lifetime before applying. Check cancellation guarantees of the installed scheduler. Force unload just before completion and replay twice; require bounded shutdown and no stale writes.

- Trace enqueue, worker start/end, game-thread dispatch and application using one request ID. A future becoming ready or running a `Then` callback does not guarantee game-thread execution. Hop explicitly, resolve the weak `UObject` reference on the game thread, and compare the world and request generation before applying.
- A game-thread `Get()` or `Wait()` can stall or deadlock if the task needs that thread to finish. Use prerequisites or a nonblocking handoff; `ParallelFor` itself blocks the caller. Avoid waiting while holding a lock needed by the worker or completion.
- Compare the same work synchronously as a control. Then supersede a slow request, let the old result complete last, and repeat across teardown. Mark cancellation as cooperative unless the local API guarantees otherwise. Captured data must outlive queued work, even when application of its result is canceled.
