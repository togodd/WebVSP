"""Independent analytical oracles over raw native receipts, no production imports.

python agent/evals/verify_m2_truth.py RAW.json REPORT.json
Bounds reflect discretization/finite-wing theory, not aircraft validation.
"""
from __future__ import annotations
import hashlib
import json
import math
from pathlib import Path
import sys


def verify(source):
    checks=[]
    def compare(name,actual,expected,tolerance,method):
        error=abs(actual-expected)/max(abs(expected),1e-12)
        checks.append(dict(name=name,actual=actual,expected=expected,relative_error=error,
                           tolerance=tolerance,passed=error<=tolerance,method=method))
    sphere=source['sphere']; scalar=lambda fields,key:fields[key][-1]
    compare('sphere_wetted_area',scalar(sphere['comp'],'Total_Wet_Area'),4*math.pi,.01,'Analytic sphere r=1: 4*pi*r^2')
    compare('sphere_volume',scalar(sphere['comp'],'Total_Wet_Vol'),4*math.pi/3,.01,'Analytic sphere r=1: 4*pi*r^3/3')
    mass=8*math.pi/3
    compare('sphere_mass',scalar(sphere['mass'],'Total_Mass'),mass,.01,'Volume * explicit solid density 2 kg/m^3')
    for axis in ('Ixx','Iyy','Izz'):
        compare('sphere_'+axis,scalar(sphere['mass'],'Total_'+axis),.4*mass,.01,'Solid sphere centroid inertia 2*m*r^2/5')
    compare('sphere_cg_x',sphere['mass']['Total_CG'][0][0],1.,1e-6,'Sphere default center (1,0,0)')
    p=source['parasite']; res=p['Comp_Re']; cf=p['Comp_Cf']; swet=p['Comp_Swet']
    usable=[(r,c,a) for r,c,a in zip(res,cf,swet) if r>0 and a>0]
    if not usable:raise ValueError('Missing positive flat plate Reynolds/wetted-area rows')
    for i,(re,actual,_) in enumerate(usable):
        compare('laminar_plate_cf_'+str(i),actual,1.32824/math.sqrt(re),1e-6,'Blasius mean flat-plate coefficient')
    expected_cd=sum(1.32824/math.sqrt(re)*area for re,_,area in usable)/8.
    compare('laminar_plate_total_cd',scalar(p,'Total_CD_Total'),expected_cd,.002,'Cf * native wetted area / explicit Sref=8; FF=Q=1')
    rows=sorted(source['wing_sweep'],key=lambda row:scalar(row,'FC_AoA_'))
    alpha=[scalar(row,'FC_AoA_') for row in rows]
    if alpha!=[-1.,0.,1.]:raise ValueError('Independent alpha coverage mismatch')
    slope=(scalar(rows[-1],'CLtot')-scalar(rows[0],'CLtot'))/math.radians(2)
    compare('finite_wing_lift_slope',slope,2*math.pi*8/(8+2),.15,'Finite-wing lift-line estimate a=2*pi*AR/(AR+2), rectangular AR=8, low Mach; 15% theory bound')
    stability=source['wing_stability']
    if len(stability)!=1:raise ValueError('Missing unique zero-alpha stability result')
    compare('stab_vs_alpha_difference',scalar(stability[0],'CL_Alpha'),slope,.01,'Independent +/-1 deg sweep vs native -stab CL_Alpha per radian')
    moment_slope=(scalar(rows[-1],'CMytot')-scalar(rows[0],'CMytot'))/math.radians(2)
    compare('stab_moment_vs_alpha_difference',scalar(stability[0],'CMy_Alpha'),moment_slope,.01,'Native -stab CMy_Alpha vs independent +/-1 degree moment difference')
    for row in [*rows,*source['stability_convergence']]:
        if scalar(row,'log10( MaxResidual )')>-2:raise ValueError('Native truth point is not converged')
    sh=source['sears_haack']; length=sh['length']; radius=sh['radius']
    volume=3*math.pi**2*radius**2*length/16
    expected=128*volume**2/(math.pi*length**4)
    compare('sears_haack_wave_drag',scalar(sh['wave'],'CDWave'),expected,.08,
            'Classical slender-body Sears-Haack D/q=128*V^2/(pi*L^4); Sref=1; native 41-station approximation at Mach1.5')
    refinement=[{'slices':r['slices'],'cd':scalar(r['wave'],'CDWave'),'relative_error':abs(scalar(r['wave'],'CDWave')-expected)/expected} for r in sh.get('wave_refinement',[])]
    return {'wave_slice_sensitivity':refinement,'warnings':['High slice counts amplify tessellation/area-fit noise; 81 slices exceeds the 8% analytic bound. Use resolution sensitivity checks, not more slices alone.'] if any(r['relative_error']>.08 for r in refinement) else [],'checks':checks,'passed':all(c['passed'] for c in checks),'solver_launches':source['solver_launches'],
            'scope':'Independent equations over raw native results; not independent CLI parity or transonic/viscous validation.',
            'independent_judge':None}


if __name__=='__main__':
    raw=Path(sys.argv[1]).read_bytes()
    report=verify(json.loads(raw));report['raw_sha256']=hashlib.sha256(raw).hexdigest()
    Path(sys.argv[2]).write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report))
    if not report['passed']:sys.exit(1)
