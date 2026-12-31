"""Worker handoffs and coordinator-side routing through the existing trusted host."""
from pipeline.coordination import Identity
from pipeline.next_step import decide


def handoff(event, route, mode):
    if mode not in ('worker', 'managed', 'unsupported'):
        raise ValueError('Unknown host mode')
    if not route['wait_reason']:
        return {'operation': 'NO_TRANSITION'}
    if mode == 'unsupported' or route['action'] in ('REVALIDATE', 'AWAIT_DECISION'):
        return {'operation': 'KEEP_HOLD'}
    if route['action'] == 'WAIT_DEPENDENCY':
        return {'operation': 'CHECK_PARENT_EDGE'}
    if mode == 'managed':
        return {'operation': 'REQUEST_AUTHENTICATED_PARK'}
    ident = event['identity']
    reason = (f"SEAP/1 {route['action']} owner={route['owner']} run={ident['run']} "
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
