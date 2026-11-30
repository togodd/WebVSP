"""Rigid-body small-disturbance modes from explicit body-axis derivatives.

State: u,v,w [m/s], p,q,r [rad/s], phi,theta,psi [rad]. Body axes are
forward/right/down. Position integrators are omitted. No unsteady alpha-dot,
propulsion derivatives, aeroelasticity or control law are inferred.
"""
from __future__ import annotations
import math
from typing import Annotated, Literal
import numpy as np
from pydantic import Field, model_validator
from .mission import Input, Positive

Vector6 = Annotated[list[float], Field(min_length=6,max_length=6)]
Vector3 = Annotated[list[float], Field(min_length=3,max_length=3)]

STATES = ['u','v','w','p','q','r','phi','theta','psi']


class Derivatives(Input):
    total: Vector6
    alpha: Vector6
    beta: Vector6
    p: Vector6
    q: Vector6
    r: Vector6
    mach: Vector6
    alpha_dot: Vector6 = Field(default_factory=lambda:[0.]*6)


class DynamicsInput(Input):
    mass_kg: Positive
    inertia_body_kg_m2: Annotated[list[Vector3], Field(min_length=3,max_length=3)]
    speed_mps: Positive
    density_kg_m3: Positive
    sound_speed_mps: Positive
    wing_area_m2: Positive
    span_m: Positive
    chord_m: Positive
    alpha_deg: float = Field(ge=-30,le=30)
    flight_path_deg: float = Field(default=0,ge=-20,le=20)
    thrust_body_n: Vector3
    derivatives: Derivatives
    source: str = Field(min_length=1,max_length=1000)
    max_trim_acceleration_m_s2: Positive = .1
    max_trim_angular_acceleration_rad_s2: Positive = .01
    frame: Literal['forward_right_down'] = 'forward_right_down'

    @model_validator(mode='after')
    def physical(self):
        inertia=np.asarray(self.inertia_body_kg_m2)
        if not np.allclose(inertia,inertia.T,rtol=0,atol=1e-9) or np.linalg.eigvalsh(inertia).min()<=0:
            raise ValueError('Body inertia tensor must be symmetric positive definite about CG')
        moments=np.linalg.eigvalsh(inertia)
        if moments[-1]>moments[:2].sum()+1e-8*max(moments):
            raise ValueError('Principal inertias violate the rigid-body triangle inequality')
        return self


def _rhs(a: DynamicsInput, state: np.ndarray) -> np.ndarray:
    velocity, omega = state[:3], state[3:6]
    phi,theta,_=state[6:]
    speed=float(np.linalg.norm(velocity))
    alpha=math.atan2(velocity[2],velocity[0])
    beta=math.asin(velocity[1]/speed)
    increments=np.array([alpha-math.radians(a.alpha_deg),beta,
        omega[0]*a.span_m/(2*speed),omega[1]*a.chord_m/(2*speed),omega[2]*a.span_m/(2*speed),
        (speed-a.speed_mps)/a.sound_speed_mps])
    d=a.derivatives
    coefficients=np.asarray(d.total)+increments@np.array([d.alpha,d.beta,d.p,d.q,d.r,d.mach])
    qs=.5*a.density_kg_m3*speed**2*a.wing_area_m2
    force=qs*coefficients[:3]+a.thrust_body_n
    moment=qs*coefficients[3:]*np.array([a.span_m,a.chord_m,a.span_m])
    inertia=np.asarray(a.inertia_body_kg_m2)
    gravity=9.80665*np.array([-math.sin(theta),math.sin(phi)*math.cos(theta),math.cos(phi)*math.cos(theta)])
    euler=np.array([[1,math.sin(phi)*math.tan(theta),math.cos(phi)*math.tan(theta)],
        [0,math.cos(phi),-math.sin(phi)],[0,math.sin(phi)/math.cos(theta),math.cos(phi)/math.cos(theta)]])@omega
    rhs=np.concatenate([force/a.mass_kg+gravity-np.cross(omega,velocity),
        np.linalg.solve(inertia,moment-np.cross(omega,inertia@omega))])
    # Supplied alpha-dot derivatives use alpha_dot*c/(2V). Native steady -stab
    # does not supply them, so its adapter leaves these terms explicitly zero.
    unsteady=qs*a.chord_m/(2*speed)*np.asarray(d.alpha_dot)
    gradient=np.array([-velocity[2],0,velocity[0]])/(velocity[0]**2+velocity[2]**2)
    generalized_mass=np.eye(6)
    generalized_mass[:3,:3]-=np.outer(unsteady[:3]/a.mass_kg,gradient)
    generalized_mass[3:,:3]-=np.outer(np.linalg.solve(inertia,unsteady[3:]*[a.span_m,a.chord_m,a.span_m]),gradient)
    if np.linalg.cond(generalized_mass)>1e10: raise ValueError('Singular unsteady generalized mass matrix')
    return np.concatenate([np.linalg.solve(generalized_mass,rhs),euler])


def rigid_body_modes(a: DynamicsInput) -> dict:
    alpha=math.radians(a.alpha_deg)
    x=np.array([a.speed_mps*math.cos(alpha),0,a.speed_mps*math.sin(alpha),0,0,0,0,
        alpha+math.radians(a.flight_path_deg),0])
    trim=_rhs(a,x)
    if np.linalg.norm(trim[:3])>a.max_trim_acceleration_m_s2 or np.linalg.norm(trim[3:6])>a.max_trim_angular_acceleration_rad_s2:
        raise ValueError('Reference point is not trimmed: supply matched mass/CG, controlled trim and explicit thrust')
    steps=np.array([max(1,a.speed_mps)*1e-5]*3+[1e-5]*6)
    matrix=np.column_stack([(_rhs(a,x+np.eye(9)[i]*h)-_rhs(a,x-np.eye(9)[i]*h))/(2*h) for i,h in enumerate(steps)])
    eigenvalues,eigenvectors=np.linalg.eig(matrix)
    rows=[]
    # Participation uses scaled states; velocity and angles must not be compared
    # in arbitrary mixed numerical units.
    scales=np.array([a.speed_mps]*3+[2*a.speed_mps/a.span_m,2*a.speed_mps/a.chord_m,2*a.speed_mps/a.span_m,1,1,1])
    for i,root in enumerate(eigenvalues):
        participation=abs(eigenvectors[:,i]/scales)**2
        participation/=participation.sum()
        wn=abs(root)
        rows.append({'real_s_inv':float(root.real),'imag_s_inv':float(root.imag),'natural_frequency_rad_s':float(wn),
            'damping_ratio':float(-root.real/wn) if wn>1e-10 else None,
            'period_s':float(2*math.pi/abs(root.imag)) if abs(root.imag)>1e-10 else None,
            'status':'unstable' if root.real>1e-7 else 'stable' if root.real<-1e-7 else 'neutral',
            'participation':dict(zip(STATES,participation.tolist()))})
    rows.sort(key=lambda row:(row['real_s_inv'],row['imag_s_inv']))
    return {'method':'rigid_body_6dof_linearization_v1','state_order':STATES,'a_matrix':matrix.tolist(),
        'trim_residual':trim.tolist(),'modes':rows,'source':a.source,'inputs':a.model_dump(),
        'limitations':['Local derivatives; alpha-dot is zero unless explicitly supplied. Propulsion response, aeroelasticity and closed-loop controls omitted.',
            'Position states omitted; neutral yaw integrator retained. Mode participation is reported without assuming a conventional layout.']}


def native_derivatives(fields: dict) -> dict:
    """VSPAERO 3.55 body coefficients; rate derivatives already body-axis rates.

    VSP_Solver.C CalculateRotationalVelocity converts body p/q/r into VSP
    freestream; do NOT reverse p/r a second time. Alpha/Beta per rad;
    p/r normalized by b/(2V), q by c/(2V) (vspaero.C).
    """
    def scalar(name):
        values=fields.get(name)
        if not isinstance(values,list) or len(values)!=1 or not isinstance(values[0],(float,int)) or not math.isfinite(values[0]):
            raise ValueError('Missing finite native derivative '+name)
        return values[0]
    columns=['CFx','CFy','CFz','CMl','CMm','CMn']
    signs=[-1,1,-1,1,1,1]
    return {key:list(sign*scalar(f'{name}_{suffix}') for sign,name in zip(signs,columns))
        for key,suffix in [('total','Total'),('alpha','Alpha'),('beta','Beta'),('p','p'),('q','q'),('r','r'),('mach','Mach')]}
