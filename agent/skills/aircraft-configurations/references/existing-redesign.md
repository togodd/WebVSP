# Existing Model Redesign

## Freeze and Inspect

Freeze the source model and preserve its declared units. Inspect geometry types, hierarchy, symmetry, exact parameter IDs, sections, and VSPAERO settings.

## Modify

Use a small declarative edit for a targeted parameter change. Use isolated Python for coordinated topology work. Read back every changed driver and dependent dimension.

## Compare

Bind baseline and modified analyses to their actual snapshots. Use common reference dimensions, CG assumptions, density, speed, Mach, beta, and geometry sets. A changed reference invalidates direct coefficient comparison.

## Save

Save a new candidate by default. Overwrite or live application requires explicit user intent and the normal approval path.
