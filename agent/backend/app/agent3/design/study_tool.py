"""Bounded native design/trim studies executed inside the isolated Python engine."""
from __future__ import annotations
import json
from typing import Literal
from pydantic import Field, model_validator
from app.agent3.engineering_tools import Identifier, Number, Strict, _result
from .python_tool import PythonInput, execute as execute_python


class StudyVariable(Strict):
    parameter_ref: Identifier
    lower: Number
    upper: Number
    points: int = Field(default=3, ge=2, le=12)

    @model_validator(mode='after')
    def ordered(self):
        if self.lower >= self.upper: raise ValueError('Study bounds must be ordered')
        return self


class FlightSettings(Strict):
    settings: dict[Literal['MachStart', 'Vinf', 'Rho', 'Xcg', 'Ycg', 'Zcg', 'Sref', 'bref', 'cref', 'RefFlag', 'BetaStart', 'ReCref'], Number] = Field(default_factory=dict, max_length=12)

    @model_validator(mode='after')
    def physical_settings(self):
        for key in ('Vinf', 'Rho', 'Sref', 'bref', 'cref', 'ReCref'):
            if key in self.settings and self.settings[key] <= 0:
                raise ValueError(f'{key} must be positive')
        if self.settings.get('MachStart', 0) < 0:
            raise ValueError('MachStart must be nonnegative')
        if any(key in self.settings for key in ('Sref', 'bref', 'cref')) and self.settings.get('RefFlag') != 0:
            raise ValueError('Explicit dimensions require RefFlag=0')
        if 'RefFlag' in self.settings and self.settings['RefFlag'] not in (0, 1):
            raise ValueError('RefFlag must be 0 or 1')
        return self


class StudyInput(FlightSettings):
    snapshot_ref: Identifier
    method: Literal['grid', 'target', 'minimize', 'maximize']
    variables: list[StudyVariable] = Field(min_length=1,max_length=2)
    metric: Literal['cl','cd','cmy','ld']
    alpha_deg: Number = Field(ge=-30,le=30)
    target: Number | None = None
    tolerance: Number = Field(default=.001,gt=0)
    max_evaluations: int = Field(default=24,ge=3,le=40)
    wake_iterations: int = Field(default=30,ge=3,le=200)
    max_log10_residual: Number = Field(default=-2,le=-1)
    geom_set: int = Field(default=-1,ge=-1,le=999)
    thin_geom_set: int = Field(default=0,ge=-1,le=999)

    @model_validator(mode='after')
    def bounded(self):
        if len({v.parameter_ref for v in self.variables}) != len(self.variables): raise ValueError('Duplicate study variables')
        if self.method != 'grid' and len(self.variables) != 1: raise ValueError('Target/bounded optimization currently uses one variable')
        if self.method == 'target' and self.target is None: raise ValueError('Target solve requires a target value')
        if self.geom_set == self.thin_geom_set: raise ValueError('Thick and thin geometry sets must differ')
        if self.method == 'grid':
            size = 1
            for v in self.variables: size *= v.points
            if size > self.max_evaluations: raise ValueError('Grid exceeds evaluation budget')
        return self


class TrimInput(FlightSettings):
    snapshot_ref: Identifier
    control_group_index: int = Field(ge=0,le=99)
    required_cl: Number = Field(gt=0,le=5)
    alpha_bounds_deg: list[Number] = Field(min_length=2,max_length=2)
    deflection_bounds_deg: list[Number] = Field(min_length=2,max_length=2)
    initial_alpha_deg: Number = 2
    initial_deflection_deg: Number = 0
    tolerance: Number = Field(default=.001,gt=0,le=.01)
    max_evaluations: int = Field(default=30,ge=6,le=40)
    wake_iterations: int = Field(default=30,ge=3,le=200)
    max_log10_residual: Number = Field(default=-2,le=-1)
    geom_set: int = Field(default=-1,ge=-1,le=999)
    thin_geom_set: int = Field(default=0,ge=-1,le=999)

    @model_validator(mode='after')
    def limits(self):
        for bounds, value in [(self.alpha_bounds_deg,self.initial_alpha_deg),(self.deflection_bounds_deg,self.initial_deflection_deg)]:
            if not -90 <= bounds[0] < bounds[1] <= 90 or not bounds[0] <= value <= bounds[1]:
                raise ValueError('Initial trim point must lie within ordered physical bounds ±90deg')
        if self.geom_set == self.thin_geom_set: raise ValueError('Thick and thin sets must differ')
        return self


# Template is trusted code; configuration enters only through JSON parsing.
# Every native solve reopens the frozen source and verifies the history/coverage.
_NATIVE = '''
import json, math, itertools
import numpy as np
from scipy import optimize
import openvsp as vsp
cfg = json.loads(CONFIG)
base = '/work/study-source.vsp3'
vsp.WriteVSPFile(base, 0)
samples = []
cache = {}
metric_names = {'cl':'CLtot','cd':'CDtot','cmy':'CMytot','ld':'L/D'}
def value(rid, name):
    values = vsp.GetDoubleResults(rid, name)
    if not values or not all(math.isfinite(v) for v in values):
        raise ValueError('Missing finite native field '+name)
    return values[-1]
def evaluate(x, trim=False):
    x = [float(v) for v in x]
    key = tuple(round(v,8) for v in x)
    if key in cache: return cache[key]
    if len(samples) >= cfg['max_evaluations']: raise ValueError('Native evaluation budget exhausted')
    vsp.ClearVSPModel()
    vsp.ReadVSPFile(base)
    if trim:
        alpha, delta = x
        groups = vsp.GetControlSurfaceGroupIDVec()
        if cfg['control_group_index'] >= len(groups): raise ValueError('Missing native control group')
        owner = groups[cfg['control_group_index']]
        parms = vsp.FindContainerParmIDs(owner)
        p = [p for p in parms if vsp.GetParmName(p) == 'DeflectionAngle']
        active = [p for p in parms if vsp.GetParmName(p) == 'ActiveFlag']
        if len(p)!=1 or len(active)!=1 or vsp.GetParmVal(active[0])!=1: raise ValueError('Inactive/ambiguous control group')
        if abs(vsp.SetParmValUpdate(p[0],delta)-delta)>1e-8: raise ValueError('Control deflection clamped')
    else:
        alpha = cfg['alpha_deg']
        for variable,v in zip(cfg['variables'],x):
            p = variable['parameter_ref']
            if not vsp.ValidParm(p) or not vsp.GetParmActiveFlag(p) or not vsp.GetParmLowerLimit(p)<=v<=vsp.GetParmUpperLimit(p): raise ValueError('Invalid native study variable')
            if abs(vsp.SetParmValUpdate(p,v)-v)>1e-8*max(1,abs(v)): raise ValueError('Study parameter recomputed/clamped')
    settings=vsp.FindContainer('VSPAEROSettings',0)
    for name,requested in cfg['settings'].items():
        parm=vsp.FindParm(settings,name,'VSPAERO')
        if not parm or not vsp.GetParmLowerLimit(parm)<=requested<=vsp.GetParmUpperLimit(parm): raise ValueError('Invalid native flight setting '+name)
        actual=vsp.SetParmValUpdate(parm,requested)
        if abs(actual-requested)>1e-8*max(1,abs(requested)): raise ValueError('Native flight setting clamped '+name)
    vsp.SetParmValUpdate(vsp.FindParm(settings,'CpSliceFlag','VSPAERO'),0)
    for analysis in ['VSPAEROComputeGeometry','VSPAEROSweep']:
        vsp.SetAnalysisInputDefaults(analysis)
    def set_input(analysis,key,val):
        kind=vsp.GetAnalysisInputType(analysis,key)
        if kind==1: vsp.SetIntAnalysisInput(analysis,key,[int(val)])
        elif kind==2: vsp.SetDoubleAnalysisInput(analysis,key,[float(val)])
        else: raise ValueError('Unexpected analysis type '+key)
    for input_name,v in {'UseModeFlag':0,'GeomSet':cfg['geom_set'],'ThinGeomSet':cfg['thin_geom_set']}.items(): set_input('VSPAEROComputeGeometry',input_name,v)
    for input_name,v in {**cfg['settings'],'UseModeFlag':0,'GeomSet':cfg['geom_set'],'ThinGeomSet':cfg['thin_geom_set'],'CGUseModeFlag':0,'NCPU':1,'UnsteadyType':0,'PropBladesMode':0,'NoiseCalcFlag':0,'StopBeforeRun':0,
        'AlphaStart':alpha,'AlphaEnd':alpha,'AlphaNpts':1,'BetaNpts':1,'MachNpts':1,'ReCrefNpts':1,'WakeNumIter':cfg['wake_iterations'],'FixedWakeFlag':0}.items(): set_input('VSPAEROSweep',input_name,v)
    if trim: vsp.WriteVSPFile('/work/trim-before-solve.vsp3',0)
    else: vsp.WriteVSPFile('/work/study-before-solve.vsp3',0)
    vsp.ExecAnalysis('VSPAEROComputeGeometry')
    root=vsp.ExecAnalysis('VSPAEROSweep')
    histories=[rid for rid in vsp.GetStringResults(root,'ResultsVec') if vsp.GetResultsName(rid)=='VSPAERO_History']
    if len(histories)!=1: raise ValueError('Incomplete native study history')
    rid=histories[0]
    if abs(value(rid,'FC_AoA_')-alpha)>1e-4: raise ValueError('Native alpha differs')
    effective={key:value(rid,name) for key,name in {'MachStart':'FC_Mach_','BetaStart':'FC_Beta_','Vinf':'FC_Vinf_','Rho':'FC_Rho_','Xcg':'FC_Xcg_','Ycg':'FC_Ycg_','Zcg':'FC_Zcg_','Sref':'FC_Sref_','bref':'FC_Bref_','cref':'FC_Cref_'}.items()}
    for name,requested in cfg['settings'].items():
        if name in effective and abs(effective[name]-requested)>1e-4*max(1,abs(requested)): raise ValueError('Effective native flight condition differs: '+name)
    residual=value(rid,'log10( MaxResidual )')
    if residual>cfg['max_log10_residual']: raise ValueError('Native study point is not converged: '+str(residual))
    row={'x':x,'alpha_deg':alpha,'effective_flight_settings':effective,**{k:value(rid,n) for k,n in metric_names.items()},'log10_max_residual':residual,
        'reference':{k:value(rid,n) for k,n in {'sref':'FC_Sref_','bref':'FC_Bref_','cref':'FC_Cref_','xcg':'FC_Xcg_','ycg':'FC_Ycg_','zcg':'FC_Zcg_'}.items()}}
    if row['cd']<=0 or min(row['reference'][k] for k in ['sref','bref','cref'])<=0: raise ValueError('Invalid aerodynamic/reference values')
    # Save the unmeshed native variant associated with this actual solve.
    import pathlib
    path='/work/trim-before-solve.vsp3' if trim else '/work/study-before-solve.vsp3'
    row['_bytes']=pathlib.Path(path).read_bytes()
    samples.append(row); cache[key]=row
    print('WEBVSP_STUDY_SAMPLE='+json.dumps({k:v for k,v in row.items() if k!='_bytes'},allow_nan=False))
    return row
'''


def study_code(args: StudyInput | TrimInput) -> str:
    config = args.model_dump(exclude={'snapshot_ref'},exclude_none=True)
    head = _NATIVE.replace('CONFIG', repr(json.dumps(config,allow_nan=False)))
    if isinstance(args, TrimInput):
        body = '''
def residual(x):
    row=evaluate(x,True)
    residuals=[row['cl']-cfg['required_cl'],row['cmy']]
    return [0.,0.] if max(abs(v) for v in residuals)<=cfg['tolerance'] else residuals
def jacobian(x):
    center=np.asarray(residual(x))
    columns=[]
    for axis,bounds in enumerate([cfg['alpha_bounds_deg'],cfg['deflection_bounds_deg']]):
        step=min(.2,(bounds[1]-bounds[0])/4)
        if x[axis]+step>bounds[1]: step=-step
        point=np.array(x,dtype=float); point[axis]+=step
        columns.append((np.asarray(residual(point))-center)/step)
    return np.column_stack(columns)
solution=optimize.least_squares(residual,[cfg['initial_alpha_deg'],cfg['initial_deflection_deg']],bounds=([cfg['alpha_bounds_deg'][0],cfg['deflection_bounds_deg'][0]],[cfg['alpha_bounds_deg'][1],cfg['deflection_bounds_deg'][1]]),jac=jacobian,xtol=1e-5,ftol=1e-5,gtol=1e-5,max_nfev=cfg['max_evaluations'])
best=evaluate(solution.x,True)
success=max(abs(best['cl']-cfg['required_cl']),abs(best['cmy']))<=cfg['tolerance']
if not success: raise ValueError('Native controlled trim did not meet CL and Cm tolerances')
report={'method':'native_controlled_trim','converged':True,'alpha_deg':best['x'][0],'deflection_deg':best['x'][1],
    'control_margin_deg':min(best['x'][1]-cfg['deflection_bounds_deg'][0],cfg['deflection_bounds_deg'][1]-best['x'][1]),'best':best}
'''
    else:
        body = '''
variable=cfg['variables'][0]
if cfg['method']=='grid':
    for x in itertools.product(*[np.linspace(v['lower'],v['upper'],v['points']) for v in cfg['variables']]): evaluate(x)
    best=min(samples,key=lambda row:abs(row[cfg['metric']]-cfg['target']) if 'target' in cfg else row[cfg['metric']])
elif cfg['method']=='target':
    root=optimize.brentq(lambda x:evaluate([x])[cfg['metric']]-cfg['target'],variable['lower'],variable['upper'],xtol=1e-6,maxiter=cfg['max_evaluations'])
    best=evaluate([root])
    if abs(best[cfg['metric']]-cfg['target'])>cfg['tolerance']: raise ValueError('Native inverse target tolerance was not met')
else:
    sign=-1 if cfg['method']=='maximize' else 1
    solution=optimize.minimize_scalar(lambda x:sign*evaluate([x])[cfg['metric']],bounds=(variable['lower'],variable['upper']),method='bounded',options={'maxiter':cfg['max_evaluations']-2,'xatol':cfg['tolerance']})
    if not solution.success: raise ValueError('Bounded optimization did not converge within budget')
    best=evaluate([solution.x])
report={'method':'native_design_study','search':cfg['method'],'metric':cfg['metric'],'best':best,'converged':True}
'''
    return head + body + '''
import pathlib
pathlib.Path('/work/study-selected.vsp3').write_bytes(best['_bytes'])
vsp.ClearVSPModel(); vsp.ReadVSPFile('/work/study-selected.vsp3')
report['samples']=[{k:v for k,v in row.items() if k!='_bytes'} for row in samples]
report['best']={k:v for k,v in best.items() if k!='_bytes'}
print('WEBVSP_STUDY_REPORT='+json.dumps(report,allow_nan=False))
'''


def execute(tools,args: StudyInput | TrimInput):
    result = execute_python(tools,PythonInput(snapshot_ref=args.snapshot_ref,code=study_code(args),label='Controlled trim' if isinstance(args,TrimInput) else 'Native design study'),api='study')
    lines = [line.removeprefix('WEBVSP_STUDY_REPORT=') for line in result.data['stdout'].splitlines() if line.startswith('WEBVSP_STUDY_REPORT=')]
    if len(lines)!=1: raise ValueError('Missing unique native study report')
    report = json.loads(lines[0])
    if report.get('converged') is not True or len(report.get('samples',[]))>args.max_evaluations:
        raise ValueError('Invalid native study completion/budget receipt')
    return _result('Completed bounded native study on the frozen model',{'candidate_ref':result.data['candidate_ref'],
        'snapshot_sha256':result.data['snapshot_sha256'],'artifact':result.data['artifact'],'report':report,
        'solver_launches':result.data['solver_launches']},effect='committed')
