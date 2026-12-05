# Evidence fidelity

Use Ambiance and SI units for preliminary atmosphere and loading calculations.
Use native `vsp_analyze` receipts for geometry, coefficients and stability derivatives
of a specific frozen model. Specify flow, reference dimensions and moment center.
Check conventions and residuals before combining evidence or deriving margins.

Use `vsp_analyze(snapshot_ref=..., polar_path="/work/model.polar")` to import traditional
VSPAERO output. The matching setup and .vsp3 identify the case. The optional .history
supplies native residuals. Controlled comparison requires attributable solver build provenance.
