#!/usr/bin/env python3
"""Independent Etkin/Reid B747 matrices vs the nonlinear 6DOF linearizer.

Data: MIT OCW 16.333 (Fall 2004), Jonathan P. How, lecture4.m / lecture11.m.
The longitudinal script attributes the dataset to Etkin & Reid, p.166.
Only numerical coefficients/equations are transcribed; no MATLAB source is vendored.
"""
from __future__ import annotations
import json
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from app.engineering.dynamics import DynamicsInput, rigid_body_modes

SOURCE='https://ocw.mit.edu/courses/16-333-aircraft-stability-and-control-fall-2004/'


def verify():
    g=9.81; speed=235.9; rho=.3045; area=511.; chord=8.324; span=59.64
    mass=2.83176e6/g; ixx=.247e8; iyy=.449e8; izz=.673e8; ixz=-.212e7
    xu,xw=-1.982e3,4.025e3
    zu,zw,zq,zwd=-2.595e4,-9.030e4,-4.524e5,1.909e3
    mu,mw,mq,mwd=1.593e4,-1.563e5,-1.521e7,-1.702e4
    yv,lv,lp,lr,nv,np_,nr=-1.61e4,-3.062e5,-1.076e7,9.925e6,2.131e5,-1.33e6,-8.934e6
    qs=.5*rho*speed**2*area; sound=speed/.8
    total=[0.,0.,-mass*9.80665/qs,0.,0.,0.]
    derivatives=dict(total=total,
        alpha=[xw*speed/qs,0.,zw*speed/qs,0.,mw*speed/(qs*chord),0.],
        beta=[0.,yv*speed/qs,0.,lv*speed/(qs*span),0.,nv*speed/(qs*span)],
        p=[0.,0.,0.,lp*2*speed/(qs*span**2),0.,np_*2*speed/(qs*span**2)],
        q=[0.,0.,zq*2*speed/(qs*chord),0.,mq*2*speed/(qs*chord**2),0.],
        r=[0.,0.,0.,lr*2*speed/(qs*span**2),0.,nr*2*speed/(qs*span**2)],
        mach=[xu*sound/qs,0.,(zu-2*qs*total[2]/speed)*sound/qs,0.,mu*sound/(qs*chord),0.],
        alpha_dot=[0.,0.,zwd*2*speed**2/(qs*chord),0.,mwd*2*speed**2/(qs*chord**2),0.])
    result=rigid_body_modes(DynamicsInput(mass_kg=mass,inertia_body_kg_m2=[[ixx,0,-ixz],[0,iyy,0],[-ixz,0,izz]],
        speed_mps=speed,density_kg_m3=rho,sound_speed_mps=sound,wing_area_m2=area,span_m=span,chord_m=chord,
        alpha_deg=0,thrust_body_n=[0.,0.,0.],derivatives=derivatives,source=SOURCE))
    # Direct published dimensional state matrices; independent of the production RHS.
    long=np.array([[xu/mass,xw/mass,0,-g],
        [zu/(mass-zwd),zw/(mass-zwd),(zq+mass*speed)/(mass-zwd),0],
        [(mu+zu*mwd/(mass-zwd))/iyy,(mw+zw*mwd/(mass-zwd))/iyy,(mq+(zq+mass*speed)*mwd/(mass-zwd))/iyy,0],
        [0,0,1,0]])
    det=ixx*izz-ixz**2; ixp=det/izz; izp=det/ixx; ixzp=ixz/det
    lateral=np.array([[yv/mass,0,-speed,g],
        [lv/ixp+ixzp*nv,lp/ixp+ixzp*np_,lr/ixp+ixzp*nr,0],
        [ixzp*lv+nv/izp,ixzp*lp+np_/izp,ixzp*lr+nr/izp,0],[0,1,0,0]])
    actual=np.array(result['a_matrix']); checks=[]
    for name,expected,indices in [('longitudinal',long,[0,2,4,7]),('lateral',lateral,[1,3,5,6])]:
        measured=actual[np.ix_(indices,indices)]
        roots=np.linalg.eigvals(expected); native_roots=list(np.linalg.eigvals(measured)); errors=[]
        for root in roots:
            match=min(native_roots,key=lambda v:abs(v-root));native_roots.remove(match)
            errors.append(abs(match-root)/max(abs(root),1e-10))
        error=float(np.max(np.abs(measured-expected)/np.maximum(np.abs(expected),1.)))
        checks.append({'name':name,'matrix_scaled_max_error':error,'max_eigenvalue_relative_error':max(errors),
            'expected_eigenvalues':[[r.real,r.imag] for r in roots],
            'actual_eigenvalues':[[r.real,r.imag] for r in np.linalg.eigvals(measured)],
            'passed':bool(error<.01 and max(errors)<.01)})
    return {'source':SOURCE,'dataset':'B747 M0.8, 40,000 ft; MIT lectures 4 and 11 / Etkin & Reid',
        'checks':checks,'passed':all(c['passed'] for c in checks),'independent_judge':None,
        'limits':['Production g=9.80665 vs course g=9.81 retained explicitly.',
                  'Validates equations and supplied derivatives, not native VSPAERO accuracy or aircraft certification.']}


if __name__=='__main__':
    result=verify();print(json.dumps(result,indent=2))
    if len(sys.argv)>1:Path(sys.argv[1]).write_text(json.dumps(result,indent=2)+'\n')
    if not result['passed']:raise SystemExit(1)
