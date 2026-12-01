# Mission Closure

## MTOW Iteration

Build a mass ledger with these distinct terms:

1. Installed empty mass or an explicitly sourced empty-mass relation.
2. Payload.
3. Additional systems.
4. Energy storage at the start of the mission.
5. Fuel remaining after each fuel-burning segment.
6. Reserve energy or fuel.

For electric aircraft, battery mass remains in the aircraft until the mission ends. For fuel-burning aircraft, update fuel mass after every segment and recompute the next segment with the current mass.

Stop only when the total mass is stable within the declared tolerance and every segment is feasible.

## Segment Evidence

A wing segment needs a declared polar method. Use one of:

- A bound native total-drag polar with matching snapshot, reference dimensions, density, speed, Mach, and convergence.
- A decomposition that adds parasite, wake-induced, and applicable wave drag exactly once.

Do not add induced drag again when it is already included in the total-drag method. Do not use a wave-drag area rule outside its supersonic applicability.

## Propulsion

Each propulsion group must state:

- Kind and energy source.
- Efficiency definition.
- Rated shaft power or thrust.
- Density and Mach lapse.
- Fuel consumption method if applicable.
- Exact source or concept assumption.

Use total installed capability, not per-unit capability, when the mission segment references a group.

## Delivery

Report closure mass, start and end energy, reserve, segment feasibility, binding constraints, and the most influential assumption. If closure fails, show the gap and the variable that would need to change. Do not silently relax a hard requirement.
