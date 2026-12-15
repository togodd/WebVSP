/** Engineering deck panes, SVG charts, constraints, performance, envelopes, fidelity (EN). */
export const DECK_EN = {
  // Bottom Engineering Deck chrome
  'deck.ariaLabel': 'Engineering deck',
  'deck.resizeAria': 'Resize engineering deck',
  'deck.collapse': 'Collapse deck',
  'deck.expand': 'Expand deck',

  // Model-Coupled Aero & Performance Deck
  'aeroDeck.geomsUnit': 'parts',
  'aeroDeck.statusEmpty': 'No model',
  'aeroDeck.statusSynced': 'Synced to model',
  'aeroDeck.candidatePolar': 'Frozen candidate {sha} · preview',
  'aeroDeck.statusStale': 'Model changed · recalc needed',
  'aeroDeck.flightConditions': 'Flight conditions',
  'aeroDeck.fieldClass': 'Aircraft class',
  'aeroDeck.fieldPropulsion': 'Propulsion',
  'aeroDeck.fieldVCruise': 'Cruise speed',
  'aeroDeck.fieldHCruise': 'Cruise alt',
  'aeroDeck.fieldPower': 'Installed power',
  'aeroDeck.class.ga': 'General Aviation',
  'aeroDeck.class.uav': 'UAV',
  'aeroDeck.class.evtol': 'eVTOL / Tiltrotor',
  'aeroDeck.class.transport': 'Transport / Jet',
  'aeroDeck.class.supersonic': 'Supersonic',
  'aeroDeck.class.glider': 'Glider',
  'aeroDeck.class.helicopter': 'Helicopter',
  'aeroDeck.prop.electric': 'Electric',
  'aeroDeck.prop.fuel': 'Fuel',
  'aeroDeck.prop.hybrid': 'Hybrid',
  'aeroDeck.prop.unpowered': 'Unpowered',
  'aeroDeck.computing': 'Computing…',
  'aeroDeck.computeFromModel': 'Compute from model',
  'aeroDeck.emptyModelHint': 'Create or open a 3D aircraft model first; aerodynamic polar and performance envelopes will link directly to it.',
  'aeroDeck.cardAero': 'Aerodynamic Polar & Stability',
  'aeroDeck.showConvergence': 'Convergence',
  'aeroDeck.hideConvergence': 'Hide convergence',
  'aeroDeck.kpiMaxLd': 'Max L/D',
  'aeroDeck.kpiSm': 'Static Margin',
  'aeroDeck.noPolarHint': 'Run an aerodynamic sweep via AI Copilot or Analysis → VSPAERO to display the live drag polar.',
  'aeroDeck.cardPerformance': 'Performance Envelope',
  'aeroDeck.staleDataNote': 'From earlier snapshot — click Compute to refresh',
  'aeroDeck.noPerfHint': 'Click "Compute from model" above to derive payload-range, climb, and flight envelopes directly from the active aircraft.',
  'aeroDeck.kpiBestGlide': 'Best L/D',
  'aeroDeck.kpiMinSink': 'Min sink',
  'aeroDeck.kpiHoverPower': 'Hover OGE',
  'aeroDeck.kpiRange': 'Harmonic range',
  'aeroDeck.kpiFerry': 'Ferry range',
  'aeroDeck.kpiClimb': 'SL climb rate',
  'aeroDeck.kpiCeiling': 'Service ceiling',
  'aeroDeck.chartPayloadRange': 'Payload – Range',
  'aeroDeck.chartClimbCeiling': 'Climb & Ceiling',
  'aeroDeck.chartFlightEnvelope': 'Flight Envelope',

  // Shared deck form/action chrome

  // Closure Checklist & Vehicle Profile Strip

  // Vehicle classes & propulsion labels

  // Fidelity Disclosure Card
  'fidelity.level.l1Empirical': 'L1 · Empirical',
  'fidelity.level.l2Conceptual': 'L2 · Conceptual',
  'fidelity.level.l2Surrogate': 'L2 · Surrogate',
  'fidelity.level.l3Inviscid': 'L3 · Inviscid VLM/Panel',
  'fidelity.level.l3Linearized4dof': 'L3 · Linearized 4-DOF',
  'fidelity.validityHint': 'Validity & Limits ▾',
  'fidelity.method': 'Method: ',
  'fidelity.validRegime': 'Valid Regime: ',
  'fidelity.assumptions': 'Assumptions: ',
  'fidelity.limitations': 'Limitations: ',
  'fidelity.reference': 'Ref: ',

  // Provenance Tags

  // Constraints & Polar Pane + Drawers

  // Spec metrics & editors

  // Design Tree Pane

  // Envelopes & Modes Pane + Tool Drawers


  // Performance Form & Pane

  // SVG Charts
} as const
