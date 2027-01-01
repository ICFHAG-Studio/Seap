"""Worker handoffs and coordinator-side routing through the existing trusted host."""
from pipeline.coordination import Identity
from pipeline.next_step import decide


def technical_wait(event, route, observation):
    """Validate a trusted caller's snapshot; this preview cannot authenticate it."""
    resolver = 'orchestrator' if route['action'] == 'PREPARE_TEST' else route['owner']
    request = dict(identity=event['identity'], resolver=resolver, condition=route['condition'],
                   evidence=route['evidence'], action=route['action'])

    def hold(reason):
        return dict(operation='KEEP_HOLD', reason=reason, request=request, block_allowed=False)

    if not isinstance(observation, dict) or observation.get('identity') != event['identity']:
        return hold('VERIFY_LIVE_IDENTITY')
    for field in ('running', 'ready_origin', 'non_goal', 'policy_allows', 'schedule_available',
                  'resources_accounted', 'worker_owned', 'unmanaged'):
        if observation.get(field) is not True:
            return hold('VERIFY_' + field.upper())
    receipt = observation.get('receipt')
    if not isinstance(receipt, dict) or receipt.get('request') != request:
        return hold('DELIVER_REQUEST')
    if receipt.get('channel') not in ('independent_run', 'direct_ack'):
        return hold('CONFIRM_RECEIPT')
    ref = receipt.get('reference')
    if not isinstance(ref, str) or not ref.strip() or receipt.get('accepted') is not True:
        return hold('CONFIRM_RECEIPT')
    if receipt['channel'] == 'independent_run':
        parents = observation.get('parents')
        target = receipt.get('task')
        if not isinstance(parents, dict) or not isinstance(target, str) or not target.strip():
            return hold('VERIFY_GRAPH')
        # Require a complete, acyclic prerequisite closure, not just the direct edge.
        pending, done = set(), set()

        stack = [(target, False)]
        while stack:
            node, leaving = stack.pop()
            if leaving:
                pending.remove(node)
                done.add(node)
                continue
            if not isinstance(node, str) or not node.strip() or node in pending or node == event['identity']['task']:
                return hold('ROUTE_INDEPENDENTLY')
            if node in done:
                continue
            edges = parents.get(node)
            if not isinstance(edges, list):
                return hold('ROUTE_INDEPENDENTLY')
            pending.add(node)
            stack.append((node, True))
            stack.extend((parent, False) for parent in edges)
    return {'resolver': resolver}


def handoff(event, route, mode, observation=None):
    if mode not in ('worker', 'managed', 'unsupported'):
        raise ValueError('Unknown host mode')
    if not route['wait_reason']:
        return {'operation': 'NO_TRANSITION'}
    resolver = route['owner']
    if mode != 'managed' and route['action'] in (
            'PREPARE_TEST', 'PREPARE_ENVIRONMENT', 'REQUEST_TECHNICAL_DECISION', 'ESCALATE'):
        result = technical_wait(event, route, observation if mode == 'worker' else None)
        if mode == 'unsupported':
            result['reason'] = 'VERIFY_HOST_SUPPORT_OR_RECORD_MANUAL_DELIVERY'
        if 'operation' in result:
            return result
        resolver = result['resolver']
    if mode == 'unsupported' or route['action'] in ('REVALIDATE', 'AWAIT_DECISION'):
        return {'operation': 'KEEP_HOLD'}
    if route['action'] == 'WAIT_DEPENDENCY':
        return {'operation': 'CHECK_PARENT_EDGE'}
    if mode == 'managed':
        return {'operation': 'REQUEST_AUTHENTICATED_PARK'}
    ident = event['identity']
    reason = (f"SEAP/1 {route['action']} owner={resolver} run={ident['run']} "
              f"pair={ident['commit']}/{ident['tree']} check={route['check']} "
              f"progress={route['passed']}/{route['total']} condition={route['condition']} "
              f"evidence={route['evidence']}")
    return dict(operation='kanban_schedule', args=dict(task_id=ident['task'], reason=reason))


def park_checkpoint(host, reference, event, history=()):
    """An authorized controller may park one authenticated order, never wake or dispatch.

    The policy's immutable park record (not the checkpoint) supplies all authority.
    Require the caller to bind its authenticated topic to this exact criterion.
    """
    from .bridge import ParkOrder, ParkResult
    route = decide(event, history)
    if handoff(event, route, 'managed')['operation'] != 'REQUEST_AUTHENTICATED_PARK':
        return ParkResult('DENIED')
    order = host.policy.park_order(reference)
    if (not isinstance(order, ParkOrder) or order.identity != Identity(**event['identity'])
            or order.reason != route['wait_reason'] or order.topic != route['check']
            or (order.resource is not None and route['action'] != 'WAIT_RESOURCE')):
        return ParkResult('DENIED')
    return host.park(reference, expected_order=order)
