"""Bounded native design/trim studies executed inside the isolated Python engine."""
from __future__ import annotations
import json
import textwrap
from typing import Literal
from pydantic import Field, field_validator, model_validator
from app.agent3.convergence import CONCEPT_MAX_LOG10_RESIDUAL, STANDARD_MAX_LOG10_RESIDUAL, convergence_summary
from app.agent3.engineering_tools import Identifier, Number, ScopeError, Strict, _result
from .python_tool import PythonInput, execute as execute_python


class StudyVariable(Strict):
    parameter_ref: Identifier
    lower: Number
    upper: Number
    points: int = Field(default=3, ge=2, le=12)

    @field_validator('parameter_ref', mode='before')
    @classmethod
    def strip_geometry_prefix(cls, value):
        if isinstance(value, str) and ':' in value:
            return value.rsplit(':', 1)[-1]
        return value

    @model_validator(mode='after')
    def ordered(self):
        if self.lower >= self.upper: raise ValueError('Study bounds must be ordered')
        return self


class FlightSettings(Strict):
    settings: dict[Literal['MachStart', 'Vinf', 'Rho', 'Xcg', 'Ycg', 'Zcg', 'Sref', 'bref', 'cref', 'RefFlag', 'BetaStart', 'ReCref', 'WakeNumIter'], Number] = Field(default_factory=dict)

    @model_validator(mode='after')
    def physical_settings(self):
        if 'WakeNumIter' in self.settings:
            wake = self.settings.pop('WakeNumIter')
            if type(wake) not in (int, float) or not float(wake).is_integer() or not 3 <= wake <= 200:
                raise ValueError('settings.WakeNumIter must be an integer within 3..200')
            wake = int(wake)
            if 'wake_iterations' in self.model_fields_set and self.wake_iterations != wake:
                raise ValueError('settings.WakeNumIter conflicts with top-level wake_iterations')
            self.wake_iterations = wake
        for key in ('Vinf', 'Rho', 'Sref', 'bref', 'cref', 'ReCref'):
            if key in self.settings and self.settings[key] <= 0:
                raise ValueError(f'{key} must be positive')
        if self.settings.get('MachStart', 0) < 0:
            raise ValueError('MachStart must be nonnegative')
        if any(key in self.settings for key in ('Sref', 'bref', 'cref')):
            if 'RefFlag' not in self.settings:
                self.settings['RefFlag'] = 0
            elif self.settings['RefFlag'] != 0:
                raise ValueError('Explicit dimensions require RefFlag=0')
        if 'RefFlag' in self.settings and self.settings['RefFlag'] not in (0, 1):
            raise ValueError('RefFlag must be 0 or 1')
        return self


StudyMetric = Literal['cl','cd','cmy','ld','static_margin','TotalArea','TotalSpan']


class StudyConstraint(Strict):
    metric: StudyMetric
    lower: Number | None = None
    upper: Number | None = None

    @model_validator(mode='after')
    def bounded(self):
        if self.lower is None and self.upper is None: raise ValueError('A constraint needs at least one bound')
        if self.lower is not None and self.upper is not None and self.lower > self.upper: raise ValueError('Constraint bounds must be ordered')
        return self


class StudyInput(FlightSettings):
    snapshot_ref: Identifier
    method: Literal['grid', 'target', 'minimize', 'maximize']
    variables: list[StudyVariable] = Field(min_length=1,max_length=2)
    metric: StudyMetric
    objective: Literal['minimize', 'maximize'] | None = Field(default=None, description='Required for a grid without a target; declares which sampled value is best.')
    constraints: list[StudyConstraint] = Field(default_factory=list,max_length=4)
    metric_geometry_id: Identifier | None = None
    alpha_step_deg: Number = Field(default=1.,ge=.01,le=5)
    alpha_deg: Number = Field(ge=-30,le=30)
    target: Number | None = None
    tolerance: Number = Field(default=.001,gt=0)
    max_evaluations: int = Field(default=24,ge=3,le=40)
    wake_iterations: int = Field(default=30,ge=3,le=200)
    max_log10_residual: Number = Field(default=STANDARD_MAX_LOG10_RESIDUAL,le=CONCEPT_MAX_LOG10_RESIDUAL, description='Native residual screen. Values above -2 allow exploratory evidence only, not verified convergence.')
    geom_set: int | None = Field(default=None,ge=-1,le=999)
    thin_geom_set: int | None = Field(default=None,ge=-1,le=999)

    @model_validator(mode='after')
    def bounded(self):
        if len({v.parameter_ref for v in self.variables}) != len(self.variables): raise ValueError('Duplicate study variables')
        if self.method == 'target' and len(self.variables) != 1: raise ValueError('Target solving uses one variable')
        if self.method == 'target' and self.target is None: raise ValueError('Target solve requires a target value')
        if self.geom_set is not None and self.geom_set == self.thin_geom_set: raise ValueError('Thick and thin geometry sets must differ')
        metrics={self.metric,*(c.metric for c in self.constraints)}
        if metrics & {'TotalArea','TotalSpan'} and not self.metric_geometry_id:
            raise ValueError('Geometry metrics need metric_geometry_id')
        if 'static_margin' in metrics and self.alpha_deg+self.alpha_step_deg>30:
            raise ValueError('Static-margin second alpha must remain within 30 degrees')
        if self.method == 'grid':
            if self.target is None and self.objective is None:
                raise ValueError('Grid search requires an explicit minimize/maximize objective or target')
            size = 2 if 'static_margin' in metrics else 1
            for v in self.variables: size *= v.points
            if 'max_evaluations' not in self.model_fields_set:
                self.max_evaluations = min(40, max(3, size))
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
    max_evaluations: int = Field(default=10,ge=6,le=24)
    wake_iterations: int = Field(default=8,ge=3,le=200)
    max_log10_residual: Number = Field(default=STANDARD_MAX_LOG10_RESIDUAL,le=CONCEPT_MAX_LOG10_RESIDUAL, description='Native residual screen. Values above -2 allow exploratory evidence only, not verified convergence.')
    geom_set: int | None = Field(default=None,ge=-1,le=999)
    thin_geom_set: int | None = Field(default=None,ge=-1,le=999)

    @model_validator(mode='after')
    def limits(self):
        for bounds, value in [(self.alpha_bounds_deg,self.initial_alpha_deg),(self.deflection_bounds_deg,self.initial_deflection_deg)]:
            if not -90 <= bounds[0] < bounds[1] <= 90 or not bounds[0] <= value <= bounds[1]:
                raise ValueError('Initial trim point must lie within ordered physical bounds ±90deg')
        if self.geom_set is not None and self.geom_set == self.thin_geom_set: raise ValueError('Thick and thin sets must differ')
        return self


# Template is trusted code; configuration enters only through JSON parsing.
# Every native solve reopens the frozen source and verifies the history/coverage.
_NATIVE = '''
import json, math, itertools
import numpy as np
from scipy import optimize
import openvsp as vsp
cfg = json.loads(CONFIG)
source_path = '/work/study-source.vsp3'
vsp.WriteVSPFile(source_path, 0)
samples = []
rejected_samples = []
native_attempts = 0
native_trim_evidence = None
cache = {}
objectives = {}
geometry_key = None
geometry_preparations = 0
clean_bytes = None
panel_parameter_names = {
    'Span', 'ProjectedSpan', 'Area', 'Root_Chord', 'Tip_Chord', 'Avg_Chord',
    'Taper', 'Sweep', 'Sweep_Location', 'Dihedral', 'Twist',
}
metrics = {cfg.get('metric'),*[c['metric'] for c in cfg.get('constraints',[])]}
metric_names = {'cl':'CLtot','cd':'CDtot','cmy':'CMytot','ld':'L/D'}
def validate_study_parameters():
    wing_geoms = [
        geom for geom in vsp.FindGeoms()
        if vsp.GetGeomTypeName(geom).lower() == 'wing'
    ]
    for variable in cfg.get('variables', []):
        parameter_id = variable['parameter_ref']
        if not vsp.ValidParm(parameter_id):
            raise ValueError('STUDY_INVALID_PARAMETER: '+str(parameter_id))
        name = vsp.GetParmName(parameter_id)
        display_group = vsp.GetParmDisplayGroupName(parameter_id)
        if name not in panel_parameter_names or display_group != 'XSec_0':
            continue
        owner = next((
            geom for geom in wing_geoms
            if parameter_id in vsp.GetGeomParmIDs(geom)
        ), None)
        if owner is None:
            continue
        replacement = next((
            candidate for candidate in vsp.GetGeomParmIDs(owner)
            if vsp.GetParmName(candidate) == name
            and vsp.GetParmDisplayGroupName(candidate) == 'XSec_1'
            and vsp.GetParmActiveFlag(candidate)
        ), None)
        if replacement:
            raise ValueError(
                'STUDY_NON_DRIVING_SOURCE_STATION: '
                f'XSec_0.{name} does not drive the wing panel. '
                f'Use XSec_1.{name} id={replacement} '
                f'current={vsp.GetParmVal(replacement):.12g} and set bounds in that variable.'
            )
        raise ValueError(
            'STUDY_NON_DRIVING_SOURCE_STATION: '
            f'XSec_0.{name} does not drive the wing panel and no XSec_1 replacement was found.'
        )
validate_study_parameters()
def value(rid, name):
    values = vsp.GetDoubleResults(rid, name)
    if not values or not all(math.isfinite(v) for v in values):
        raise ValueError('Missing finite native field '+name)
    return values[-1]
def resolved_geometry_sets(settings):
    resolved = {}
    for key, native_name in [('geom_set','GeomSet'),('thin_geom_set','ThinGeomSet')]:
        current = cfg.get(key)
        if current is None:
            parm = vsp.FindParm(settings,native_name,'VSPAERO')
            if not parm: raise ValueError('Missing native geometry setting '+native_name)
            current = vsp.GetParmVal(parm)
        if not math.isfinite(current) or int(current)!=current or not -1<=current<=999:
            raise ValueError('Invalid native geometry set '+native_name)
        resolved[native_name] = int(current)
    if resolved['GeomSet']==resolved['ThinGeomSet']:
        raise ValueError('Thick and thin geometry sets must differ and cannot both be disabled')
    return resolved

def evaluate_native(x, trim=False, alpha_override=None):
    global geometry_key, geometry_preparations, clean_bytes
    x = [float(v) for v in x]
    key = (*[round(v,8) for v in x],alpha_override)
    if key in cache: return cache[key]
    if len(samples) + native_attempts >= cfg['max_evaluations']: raise ValueError('Native evaluation budget exhausted')
    native_key=tuple(round(v,8) for v in (x[1:] if trim else x))
    reuse_geometry=geometry_key==native_key
    if not reuse_geometry:
        vsp.ClearVSPModel()
        vsp.ReadVSPFile(source_path)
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
        alpha = cfg['alpha_deg'] if alpha_override is None else alpha_override
        for variable,v in zip(cfg['variables'],x):
            p = variable['parameter_ref']
            if not vsp.ValidParm(p) or not vsp.GetParmActiveFlag(p) or not vsp.GetParmLowerLimit(p)<=v<=vsp.GetParmUpperLimit(p): raise ValueError('Invalid native study variable')
            if abs(vsp.SetParmValUpdate(p,v)-v)>1e-8*max(1,abs(v)): raise ValueError('Study parameter recomputed/clamped')
    geometry_metrics={}
    for metric in metrics & {'TotalArea','TotalSpan'}:
        gid=cfg['metric_geometry_id']
        if gid not in vsp.FindGeoms(): raise ValueError('Objective geometry is not in frozen model')
        parms=[p for p in vsp.GetGeomParmIDs(gid) if vsp.GetParmName(p)==metric and vsp.GetParmGroupName(p)=='WingGeom']
        if len(parms)!=1: raise ValueError('Objective requires a unique whole-wing native dimension')
        actual=vsp.GetParmVal(parms[0])
        if not math.isfinite(actual) or actual<=0: raise ValueError('Invalid geometry metric')
        geometry_metrics[metric]=actual
    if metrics <= {'TotalArea','TotalSpan'}:
        path='/work/study-geometry.vsp3'; vsp.WriteVSPFile(path,0)
        import pathlib
        row={'x':x,**geometry_metrics,'_bytes':pathlib.Path(path).read_bytes()}
        samples.append(row); cache[key]=row
        return row
    settings=vsp.FindContainer('VSPAEROSettings',0)
    for name,requested in cfg['settings'].items():
        parm=vsp.FindParm(settings,name,'VSPAERO')
        if not parm or not vsp.GetParmLowerLimit(parm)<=requested<=vsp.GetParmUpperLimit(parm): raise ValueError('Invalid native flight setting '+name)
        actual=vsp.SetParmValUpdate(parm,requested)
        if abs(actual-requested)>1e-8*max(1,abs(requested)): raise ValueError('Native flight setting clamped '+name)
    geometry_sets=resolved_geometry_sets(settings)
    vsp.SetParmValUpdate(vsp.FindParm(settings,'CpSliceFlag','VSPAERO'),0)
    for analysis in ['VSPAEROComputeGeometry','VSPAEROSweep']:
        vsp.SetAnalysisInputDefaults(analysis)
    def set_input(analysis,key,val):
        kind=vsp.GetAnalysisInputType(analysis,key)
        if kind==1: vsp.SetIntAnalysisInput(analysis,key,[int(val)])
        elif kind==2: vsp.SetDoubleAnalysisInput(analysis,key,[float(val)])
        else: raise ValueError('Unexpected analysis type '+key)
    for input_name,v in {'UseModeFlag':0,**geometry_sets}.items(): set_input('VSPAEROComputeGeometry',input_name,v)
    for input_name,v in {**cfg['settings'],'UseModeFlag':0,**geometry_sets,'CGUseModeFlag':0,'NCPU':1,'UnsteadyType':0,'PropBladesMode':0,'NoiseCalcFlag':0,'StopBeforeRun':0,
        'AlphaStart':alpha,'AlphaEnd':alpha,'AlphaNpts':1,'BetaNpts':1,'MachNpts':1,'ReCrefNpts':1,'WakeNumIter':cfg['wake_iterations'],'FixedWakeFlag':0}.items(): set_input('VSPAEROSweep',input_name,v)
    if not reuse_geometry:
        path='/work/study-before-solve.vsp3'
        vsp.WriteVSPFile(path,0)
        import pathlib
        clean_bytes=pathlib.Path(path).read_bytes()
        try:
            vsp.ExecAnalysis('VSPAEROComputeGeometry')
        except Exception as error:
            raise ValueError(f'VSPAERO geometry failed: sets={geometry_sets} alpha={alpha}: {error}') from error
        geometry_key=native_key
        geometry_preparations+=1
    if cfg.get('_native_trim'):
        vsp._prepare_native_trim(cfg['required_cl'], min(5, cfg['max_evaluations'] - 2), cfg['tolerance'] / 2)
    try:
        root=vsp.ExecAnalysis('VSPAEROSweep')
    except Exception as error:
        raise ValueError(f'VSPAERO failed: sets={geometry_sets} alpha={alpha} control_group={cfg.get("control_group_index")}: {error}') from error
    if cfg.get('_native_trim'):
        import pathlib
        paths=list(pathlib.Path('/work').glob('*.trim'))
        if len(paths)!=1: raise ValueError('Native trim did not produce one iteration file')
        lines=[line.split() for line in paths[0].read_text().splitlines()[1:] if line.strip()]
        if not lines or len(lines)>min(5,cfg['max_evaluations']-2) or any(len(row)!=6 for row in lines): raise ValueError('Invalid native trim iteration coverage')
        values=[[float(v) for v in row] for row in lines]
        if any(not math.isfinite(v) for row in values for v in row): raise ValueError('Nonfinite native trim proposal')
        return {'proposal': values[-1][1:3], 'iterations': values, 'requires_independent_solve': True}
    histories=[rid for rid in vsp.GetStringResults(root,'ResultsVec') if vsp.GetResultsName(rid)=='VSPAERO_History']
    if len(histories)!=1: raise ValueError('Incomplete native study history')
    rid=histories[0]
    if abs(value(rid,'FC_AoA_')-alpha)>1e-4: raise ValueError('Native alpha differs')
    effective={key:value(rid,name) for key,name in {'MachStart':'FC_Mach_','BetaStart':'FC_Beta_','Vinf':'FC_Vinf_','Rho':'FC_Rho_','Xcg':'FC_Xcg_','Ycg':'FC_Ycg_','Zcg':'FC_Zcg_','Sref':'FC_Sref_','bref':'FC_Bref_','cref':'FC_Cref_'}.items()}
    for name,requested in cfg['settings'].items():
        if name in effective and abs(effective[name]-requested)>1e-4*max(1,abs(requested)): raise ValueError('Effective native flight condition differs: '+name)
    residual=value(rid,'log10( MaxResidual )')
    if residual>cfg['max_log10_residual']:
        rejected_samples.append({'x':x,'alpha_deg':alpha,'log10_max_residual':residual,
            'effective_flight_settings':effective,'geometry_sets':geometry_sets,'reason':'convergence_screen'})
        raise ValueError('Native study point is not converged: '+str(residual))
    row={'x':x,**geometry_metrics,'alpha_deg':alpha,'effective_flight_settings':effective,'geometry_sets':geometry_sets,**{k:value(rid,n) for k,n in metric_names.items()},'log10_max_residual':residual,
        'reference':{k:value(rid,n) for k,n in {'sref':'FC_Sref_','bref':'FC_Bref_','cref':'FC_Cref_','xcg':'FC_Xcg_','ycg':'FC_Ycg_','zcg':'FC_Zcg_'}.items()}}
    if row['cd']<=0 or min(row['reference'][k] for k in ['sref','bref','cref'])<=0: raise ValueError('Invalid aerodynamic/reference values')
    row['_bytes']=clean_bytes
    samples.append(row); cache[key]=row
    print('WEBVSP_STUDY_SAMPLE='+json.dumps({k:v for k,v in row.items() if k!='_bytes'},allow_nan=False))
    return row

def evaluate(x,trim=False):
    key=tuple(round(float(v),8) for v in x)
    if key in objectives: return objectives[key]
    row=evaluate_native(x,trim)
    if 'static_margin' in metrics:
        other=evaluate_native(x,False,cfg['alpha_deg']+cfg['alpha_step_deg'])
        dcl=other['cl']-row['cl']; dcm=other['cmy']-row['cmy']
        if dcl<=1e-8: raise ValueError('Static-margin objective requires positive resolved lift slope')
        row={**row,'static_margin':-dcm/dcl,'derivative_method':'two converged alpha samples',
            'derivative_alphas_deg':[row['alpha_deg'],other['alpha_deg']]}
    objectives[key]=row
    return row
'''

_STUDY_FAILURE_MARKERS = {
    'STUDY_NON_DRIVING_SOURCE_STATION': (
        "Use the reported XSec_1 parameter ID and its current value when defining study bounds.",
    ),
    'STUDY_ZERO_SENSITIVITY': (
        "Select a native parameter that changes the requested metric; inspect the controlling panel driver first.",
    ),
    'STUDY_TARGET_NOT_BRACKETED': (
        "Move or expand the bounds so the sampled metric range contains the target.",
    ),
    'STUDY_BUDGET_EXHAUSTED': (
        "Increase max_evaluations or provide a tighter bracket around a measured crossing.",
    ),
    'STUDY_INVALID_PARAMETER': (
        "Re-inspect the frozen snapshot and use an active native parameter ID from that exact model.",
    ),
    'TRIM_NOT_CONVERGED': (
        "Use the returned best point and residuals to inspect control authority, reference CG, "
        "bounds, wake settings, or geometry before retrying.",
    ),
}


def study_scope_error(error: Exception) -> ScopeError | None:
    """Translate a controlled native-study failure into an actionable tool error."""
    text = str(error)
    for marker, next_action in _STUDY_FAILURE_MARKERS.items():
        if marker not in text:
            continue
        detail = text.split(marker, 1)[1]
        detail = detail.split(' | Error:', 1)[0].strip().lstrip(': ').splitlines()[0]
        return ScopeError(
            'INVALID_ARGUMENT',
            f"{marker}: {detail}",
            next_action,
            study_error=marker,
        )
    return None


def study_code(args: StudyInput | TrimInput) -> str:
    config = args.model_dump(exclude={'snapshot_ref'},exclude_none=True)
    head = _NATIVE.replace('CONFIG', repr(json.dumps(config,allow_nan=False)))
    if isinstance(args, TrimInput):
        body = '''
trim_bounds=np.asarray([cfg['alpha_bounds_deg'],cfg['deflection_bounds_deg']],dtype=float)
def trim_vector(row):
    return np.asarray([row['cl']-cfg['required_cl'],row['cmy']],dtype=float)
def trim_error(row):
    return float(np.max(np.abs(trim_vector(row))))
def bounded_trim(x):
    return np.asarray([np.clip(x[i],trim_bounds[i,0],trim_bounds[i,1]) for i in range(2)],dtype=float)
initial=[cfg['initial_alpha_deg'],cfg['initial_deflection_deg']]
if len(vsp.GetControlSurfaceGroupIDVec())==1 and cfg['control_group_index']==0:
    native_attempts=1
    cfg['_native_trim']=True
    try:
        native_trim_evidence=evaluate_native(initial,True)
        proposed=native_trim_evidence['proposal']
        if all(trim_bounds[i,0]<=proposed[i]<=trim_bounds[i,1] for i in range(2)):
            initial=proposed
        else:
            native_trim_evidence['rejected']='Proposed final point is outside user bounds'
    except Exception as error:
        native_trim_evidence={'rejected':str(error)[:600]}
    finally:
        cfg['_native_trim']=False
        geometry_key=None
# The native iteration line couples new angles to the previous solved coefficients.
# Always reload and independently solve its proposed point before trusting residuals.
best_row=evaluate(initial,True)
best_x=np.asarray(best_row['x'],dtype=float)
best_error=trim_error(best_row)
jacobian=np.zeros((2,2))
if best_error>cfg['tolerance']:
    def at(point):
        row=evaluate(bounded_trim(point).tolist(),True)
        error=trim_error(row)
        return row,error
    def column(x,base,axis):
        lower,upper=trim_bounds[axis]
        step=min(.25,(upper-lower)/4)
        point=np.array(x,dtype=float,copy=True)
        point[axis]=min(upper,point[axis]+step)
        if point[axis]-x[axis]<1e-8:
            point[axis]=max(lower,x[axis]-step)
        delta=point[axis]-x[axis]
        if abs(delta)<1e-10: raise ValueError('TRIM_NOT_CONVERGED: trim bounds have no finite-difference room')
        row,_=at(point)
        return (trim_vector(row)-base)/delta
    base=trim_vector(best_row)
    jacobian=np.column_stack([column(best_x,base,0),column(best_x,base,1)])
    stagnant=0
    while best_error>cfg['tolerance'] and len(samples)+native_attempts<cfg['max_evaluations']:
        if abs(np.linalg.det(jacobian))<1e-10:
            jacobian=jacobian+np.diag([1e-3,1e-3])
        try:
            step=np.linalg.solve(jacobian,-trim_vector(best_row))
        except np.linalg.LinAlgError:
            step=np.asarray([.25*cfg['tolerance'],.25*cfg['tolerance']])
        limits=np.asarray([min(5.,.25*(trim_bounds[0,1]-trim_bounds[0,0])),
                           min(15.,.25*(trim_bounds[1,1]-trim_bounds[1,0]))])
        ratios=np.abs(step)/limits
        if np.max(ratios)>1: step=step/np.max(ratios)
        accepted=None
        for damping in (1.,.5,.25,.125):
            if len(samples)+native_attempts>=cfg['max_evaluations']: break
            point=bounded_trim(best_x+damping*step)
            if np.max(np.abs(point-best_x))<1e-10: continue
            row,error=at(point)
            if accepted is None or error<accepted[1] or damping==.125:
                accepted=(point,error,row)
            if error<best_error: break
        if accepted is None: break
        point,error,row=accepted
        old_x,old_vector=best_x,trim_vector(best_row)
        delta_x=point-old_x
        delta_f=trim_vector(row)-old_vector
        denominator=float(delta_x@delta_x)
        if denominator>1e-16:
            jacobian=jacobian+np.outer(delta_f-jacobian@delta_x,delta_x)/denominator
        improvement=best_error-error
        if error<best_error:
            best_row,best_x,best_error=row,point,error
        stagnant=stagnant+1 if improvement<=1e-4*max(1.,best_error) else 0
        if stagnant>=3: break
if best_error>cfg['tolerance']:
    residuals=trim_vector(best_row)
    raise ValueError(
        'TRIM_NOT_CONVERGED: '
        f'alpha_deg={best_x[0]:.12g} deflection_deg={best_x[1]:.12g} '
        f'cl_residual={residuals[0]:.12g} cmy_residual={residuals[1]:.12g} '
        f'evaluations={len(samples)}. '
        'Inspect control authority, reference CG, bounds and wake settings; do not claim trim.'
    )
best=best_row
report={'method':'native_controlled_trim','solver':'native_adjoint_then_verified_bounded_newton' if native_attempts else 'bounded_newton_secant','converged':True,
    'alpha_deg':best['x'][0],'deflection_deg':best['x'][1],
    'residuals':{'cl':best['cl']-cfg['required_cl'],'cmy':best['cmy']},
    'native_trim':native_trim_evidence,'native_attempts':native_attempts,
    'evaluations':len(samples)+native_attempts,'evaluation_budget':cfg['max_evaluations'],
    'jacobian':jacobian.tolist(),
    'control_margin_deg':min(best['x'][1]-cfg['deflection_bounds_deg'][0],cfg['deflection_bounds_deg'][1]-best['x'][1]),'best':best}
'''
    else:
        body = '''
def feasible(row):
    return all(('lower' not in c or row[c['metric']]>=c['lower']-cfg['tolerance']) and
        ('upper' not in c or row[c['metric']]<=c['upper']+cfg['tolerance']) for c in cfg['constraints'])
variable=cfg['variables'][0]
def zero_sensitivity(rows):
    values=[row[cfg['metric']] for row in rows]
    scale=max(1.,*(abs(value) for value in values))
    return max(values)-min(values)<=1e-12*scale
def solve_target():
    lower=float(variable['lower'])
    upper=float(variable['upper'])
    low=evaluate([lower])
    high=evaluate([upper])
    low_residual=low[cfg['metric']]-cfg['target']
    high_residual=high[cfg['metric']]-cfg['target']
    candidates=[low,high]
    if zero_sensitivity(candidates):
        raise ValueError(
            'STUDY_ZERO_SENSITIVITY: variable had no effect on '+cfg['metric']+
            f' over [{lower:g}, {upper:g}]; observed={low[cfg["metric"]]:.12g}. '
            'Check that it is the selected native driver and is not recomputed by the wing driver group.'
        )
    best=min(candidates,key=lambda row:abs(row[cfg['metric']]-cfg['target']))
    if low_residual==0 or high_residual==0:
        return low if low_residual==0 else high
    if low_residual*high_residual>0:
        midpoint=(lower+upper)/2
        middle=evaluate([midpoint])
        middle_residual=middle[cfg['metric']]-cfg['target']
        candidates.append(middle)
        if zero_sensitivity(candidates):
            raise ValueError(
                'STUDY_ZERO_SENSITIVITY: variable had no effect on '+cfg['metric']+
                f' across lower, midpoint and upper bounds; observed={low[cfg["metric"]]:.12g}.'
            )
        points=sorted((
            (lower,low_residual),
            (midpoint,middle_residual),
            (upper,high_residual),
        ))
        bracket=next((
            ((x0,r0),(x1,r1))
            for (x0,r0),(x1,r1) in zip(points,points[1:])
            if r0==0 or r1==0 or r0*r1<0
        ),None)
        if bracket is None:
            observed=[row[cfg['metric']] for row in (low,middle,high)]
            raise ValueError(
                'STUDY_TARGET_NOT_BRACKETED: target='+str(cfg['target'])+
                f' observed={observed}; expand or move the native bounds before retrying.'
            )
        (left_x,left_residual),(right_x,right_residual)=bracket
    else:
        left_x,left_residual=lower,low_residual
        right_x,right_residual=upper,high_residual
    best=min(candidates,key=lambda row:abs(row[cfg['metric']]-cfg['target']))
    while abs(best[cfg['metric']]-cfg['target'])>cfg['tolerance']:
        if len(samples)+native_attempts>=cfg['max_evaluations']:
            raise ValueError(
                'STUDY_BUDGET_EXHAUSTED: target residual='+
                f'{best[cfg["metric"]]-cfg["target"]:.12g} after {len(samples)} evaluations.'
            )
        if abs(right_residual-left_residual)<=1e-15:
            candidate=(left_x+right_x)/2
        else:
            candidate=left_x-left_residual*(right_x-left_x)/(right_residual-left_residual)
        width=right_x-left_x
        if not left_x<candidate<right_x or min(candidate-left_x,right_x-candidate)<width*1e-10:
            candidate=(left_x+right_x)/2
        row=evaluate([candidate])
        residual=row[cfg['metric']]-cfg['target']
        best=min((best,row),key=lambda item:abs(item[cfg['metric']]-cfg['target']))
        if residual==0:
            break
        if left_residual*residual<0:
            right_x,right_residual=candidate,residual
        else:
            left_x,left_residual=candidate,residual
    if abs(best[cfg['metric']]-cfg['target'])>cfg['tolerance']:
        raise ValueError('STUDY_BUDGET_EXHAUSTED: inverse target tolerance was not met.')
    return best
if cfg['method']=='grid':
    for x in itertools.product(*[np.linspace(v['lower'],v['upper'],v['points']) for v in cfg['variables']]): evaluate(x)
    if zero_sensitivity(list(objectives.values())):
        raise ValueError(
            'STUDY_ZERO_SENSITIVITY: every sampled value of '+cfg['metric']+
            f' equals {next(iter(objectives.values()))[cfg["metric"]]:.12g}. '
            'The selected parameter does not currently drive this objective.'
        )
    valid=[row for row in objectives.values() if feasible(row)]
    if not valid: raise ValueError('No sampled design satisfies the declared constraints')
    best=min(valid,key=lambda row:abs(row[cfg['metric']]-cfg['target']) if 'target' in cfg else (-1 if cfg['objective']=='maximize' else 1)*row[cfg['metric']])
elif cfg['method']=='target':
    best=solve_target()
elif len(cfg['variables'])==1 and not cfg['constraints']:
    sign=-1 if cfg['method']=='maximize' else 1
    solution=optimize.minimize_scalar(lambda x:sign*evaluate([x])[cfg['metric']],bounds=(variable['lower'],variable['upper']),method='bounded',options={'maxiter':cfg['max_evaluations']-2,'xatol':cfg['tolerance']})
    if not solution.success: raise ValueError('Bounded optimization did not converge within budget')
    best=evaluate([solution.x])
else:
    sign=-1 if cfg['method']=='maximize' else 1
    lower=np.array([v['lower'] for v in cfg['variables']]); width=np.array([v['upper']-v['lower'] for v in cfg['variables']])
    def physical(z): return lower+np.asarray(z)*width
    constraints=[]
    for c in cfg['constraints']:
        for bound,direction in [('lower',1),('upper',-1)]:
            if bound in c:
                constraints.append({'type':'ineq','fun':lambda z,c=c,bound=bound,direction=direction:direction*(evaluate(physical(z))[c['metric']]-c[bound])})
    solution=optimize.minimize(lambda z:sign*evaluate(physical(z))[cfg['metric']],np.full(len(lower),.5),
        method='SLSQP',bounds=[(0.,1.)]*len(lower),constraints=constraints,
        options={'maxiter':cfg['max_evaluations'],'eps':.005,'ftol':cfg['tolerance']})
    if not solution.success: raise ValueError('Constrained optimization did not converge: '+solution.message)
    best=evaluate(physical(solution.x))
if not feasible(best): raise ValueError('Selected design violates declared constraints')
report={'method':'native_design_study' ,'search':cfg['method'],'metric':cfg['metric'],'best':best,'converged':True}
'''
    guarded = '\n# BEGIN_STUDY_SEARCH\ntry:\n' + textwrap.indent(body, '    ') + '''
except Exception as study_error:
    import pathlib
    eligible=[row for row in samples if row.get('_bytes')]
    best=eligible[-1] if eligible else {'_bytes':pathlib.Path(source_path).read_bytes()}
    report={'method':'native_controlled_trim' if 'required_cl' in cfg else 'native_design_study',
        'converged':False,'failure':{'message':str(study_error)[:2000]},
        'native_trim':native_trim_evidence,'native_attempts':native_attempts,
        'evaluations':len(samples)+len(rejected_samples)+native_attempts,
        'evaluation_budget':cfg['max_evaluations'],'best':best}
# END_STUDY_SEARCH
'''
    return head + guarded + '''
import pathlib
pathlib.Path('/work/study-selected.vsp3').write_bytes(best['_bytes'])
vsp.ClearVSPModel(); vsp.ReadVSPFile('/work/study-selected.vsp3')
final_geometry=None
target_geom=cfg.get('metric_geometry_id')
if target_geom and target_geom in set(vsp.FindGeoms()):
    totals={}
    for key in ('TotalSpan','TotalArea','TotalChord','TotalAR','TotalProjectedSpan','TotalLength'):
        parm=vsp.FindParm(target_geom,key,'WingGeom') or vsp.FindParm(target_geom,key,'Design')
        if parm:
            val=vsp.GetParmVal(parm)
            if math.isfinite(val): totals[key]=float(val)
    panels={}
    panel_keys={'Span','Area','Root_Chord','Tip_Chord','Taper','Avg_Chord','Sweep','Dihedral','Twist'}
    for parm in vsp.GetGeomParmIDs(target_geom):
        grp=vsp.GetParmDisplayGroupName(parm) or vsp.GetParmGroupName(parm)
        nm=vsp.GetParmName(parm)
        if grp and grp.startswith('XSec_') and grp!='XSec_0' and nm in panel_keys and vsp.GetParmActiveFlag(parm):
            val=vsp.GetParmVal(parm)
            if math.isfinite(val): panels.setdefault(grp,{})[nm]=float(val)
    airfoils=[]
    if vsp.GetNumXSecSurfs(target_geom)>0:
        surf=vsp.GetXSecSurf(target_geom,0)
        for idx in range(vsp.GetNumXSec(surf)):
            sec=vsp.GetXSec(surf,idx)
            airfoils.append({'station':idx,'shape':int(vsp.GetXSecShape(sec))})
    final_geometry={
        'geom_id':target_geom,
        'name':vsp.GetGeomName(target_geom),
        'type':vsp.GetGeomTypeName(target_geom),
        'totals':totals,
        'panels':panels,
        'airfoils':airfoils,
    }
report['geometry_preparations']=geometry_preparations
report['constraints']=cfg.get('constraints',[])
report['samples']=[{k:v for k,v in row.items() if k!='_bytes'} for row in samples]
report['rejected_samples']=rejected_samples
report['best']={k:v for k,v in best.items() if k!='_bytes'}
if final_geometry is not None:
    report['final_geometry']=final_geometry
print('WEBVSP_STUDY_REPORT='+json.dumps(report,allow_nan=False))
'''


def execute(tools,args: StudyInput | TrimInput):
    try:
        result = execute_python(tools,PythonInput(
            snapshot_ref=args.snapshot_ref, max_solver_launches=args.max_evaluations,
            code=study_code(args),
            label='Controlled trim' if isinstance(args,TrimInput) else 'Native design study',
        ),api='study')
    except Exception as error:
        if translated := study_scope_error(error):
            raise translated from error
        raise
    lines = [line.removeprefix('WEBVSP_STUDY_REPORT=') for line in result.data['stdout'].splitlines() if line.startswith('WEBVSP_STUDY_REPORT=')]
    if len(lines)!=1: raise ValueError('Missing unique native study report')
    report = json.loads(lines[0])
    if type(report.get('converged')) is not bool or len(report.get('samples',[]))>args.max_evaluations:
        raise ValueError('Invalid native study completion/budget receipt')
    report['configuration'] = args.model_dump(exclude_none=True)
    report['solver_launches'] = result.data['solver_launches']
    residuals = [row.get('log10_max_residual') for row in [*report.get('samples',[]),*report.get('rejected_samples',[])] if 'log10_max_residual' in row]
    report['flow_convergence'] = convergence_summary(residuals)
    selected = report.get('best', {})
    report['selected_flow_convergence'] = convergence_summary([selected.get('log10_max_residual')])
    report['convergence_scope'] = 'converged describes bounded search/equilibrium; flow_convergence separately records the native residual screen.'
    if report['solver_launches'] is None or not 0 <= report['solver_launches'] <= args.max_evaluations:
        raise ValueError('Invalid native study solver usage')
    source = tools.project_snapshot(args.snapshot_ref)
    evidence = tools.save('native_study_json',json.dumps(report,allow_nan=False).encode(),{
        'source_ref':source.id, 'source_sha256':source.content_hash,
        'snapshot_sha256':result.data['snapshot_sha256'], 'candidate_ref':result.data['candidate_ref'],
        'analysis':'trim' if isinstance(args,TrimInput) else 'design_study',
    },source.id)
    from app.agent3.engineering_tools import _descriptor
    output = _result('Completed bounded native study on the frozen model' if report['converged'] else 'Native study did not converge; retained samples and failure evidence',{'candidate_ref':result.data['candidate_ref'],
        'snapshot_sha256':result.data['snapshot_sha256'],'artifact':result.data['artifact'],'report':report,
        'evidence':_descriptor(evidence), 'run_id':evidence.id,
        'solver_launches':result.data['solver_launches'], 'solver_usage_verified':True,
        **({'next_action': 'Report the failed screen and distinguish rejected from accepted points. A failed bounded search '
                           'does not establish infeasibility. Retry only with a justified change within remaining budget.'}
           if not report['converged'] else {})},effect='committed')
    if not report['converged']:
        return output.model_copy(update={'ok':False,'error':'STUDY_NOT_CONVERGED: '+report.get('failure',{}).get('message','Native study did not converge')})
    return output
