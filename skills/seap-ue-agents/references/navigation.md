# AI navigation and perception

For an idle agent verify possession, stimulus affiliation, last sensed location and target lifetime before pathfinding. Project the destination using the pawn's nav agent dimensions. Compare direct move with an EQS candidate using the same filter: distinguish no points, unreachable points and a partial path. Check dynamic tile support in the target build. Block the route mid-move; expect bounded replanning and release of any reserved interaction slot.
