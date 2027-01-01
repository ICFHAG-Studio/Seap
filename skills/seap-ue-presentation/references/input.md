# Enhanced Input: duplicate fire or lost control

Trace one physical key through local player, active mapping contexts, modifiers, action type, triggers and callback. Log player, pawn, component, action value and trigger event per frame. Separate a missing mapping from a widget consuming input. Confirm trigger semantics and context rebuild options against the installed Enhanced Input plugin.

Choose Started for onset, not proof of a completed hold. For confirmed fire use a one-shot trigger or guard Triggered against repeats. For continuous movement consume the current axis while triggered. Clear accumulated state on Completed, Canceled and explicit control loss; a removed binding may never see release.

Put persistent contexts on the local player, temporary vehicle or menu overrides above overlapping gameplay mappings only where intended. Check consumption and focus; priority alone does not guarantee exclusivity. Track who installed each context and binding handle. On possession or input component replacement detach old handlers, release owned contexts, reset held actions and attach once when the new local owner is ready. Never clear another system's mappings. Decide whether a held key must be released before reactivation.

Test early release versus hold, open a modal while pressed, swap pawns twice and regain focus. Expect no old-pawn events, one discrete action per deliberate press, continuous input only under control and an unaffected second local player.
