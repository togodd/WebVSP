"""Native fixtures and raw receipts; oracle equations live in verify_m2_truth.py."""
import json
import math
import openvsp as vsp


def setp(owner,name,group,value):
    pid=vsp.FindParm(owner,name,group)
    if not pid: raise ValueError('Missing parameter '+name+'/'+group)
    actual=vsp.SetParmValUpdate(pid,value)
    if abs(actual-value)>1e-6*max(1,abs(value)):raise ValueError('Clamped parameter '+name)


def field(rid,name):
    kind=vsp.GetResultsType(rid,name)
    if kind==4:return [[v.x(),v.y(),v.z()] for v in vsp.GetVec3dResults(rid,name)]
    return (vsp.GetDoubleResults if kind==2 else vsp.GetIntResults if kind==1 else vsp.GetStringResults)(rid,name)


def fields(rid):
    wanted={'Total_Wet_Area','Total_Wet_Vol','Total_Mass','Total_CG','Total_Ixx','Total_Iyy','Total_Izz',
        'Comp_Re','Comp_Cf','Comp_Swet','Comp_FFOut','Comp_Q','Total_CD_Total','FC_Sref','FC_Rho','FC_Vinf',
        'CLtot','CMytot','FC_AoA_','log10( MaxResidual )','FC_Sref_','FC_Bref_','FC_Cref_',
        'CL_Alpha','CMy_Alpha','Alpha_CL','Alpha_CMy','CDWave','Mach','Length','Volume','MaxArea'}
    return {name:field(rid,name)[-4:] for name in vsp.GetAllDataNames(rid) if name in wanted}


def analysis(name,inputs=None):
    vsp.SetAnalysisInputDefaults(name)
    for key,value in (inputs or {}).items():
        kind=vsp.GetAnalysisInputType(name,key)
        (vsp.SetIntAnalysisInput if kind==1 else vsp.SetDoubleAnalysisInput)(name,key,[value])
    return vsp.ExecAnalysis(name)


records={}
vsp.ClearVSPModel()
sphere=vsp.AddGeom('ELLIPSOID','')
for name in ['Tess_U','Tess_W']:setp(sphere,name,'Shape',97)
setp(sphere,'Density','Mass_Props',2.)
mesh=vsp.ComputeCompGeom(0,False,0)
comp=vsp.FindResultsID('Comp_Geom',0)
records['sphere']={'comp':fields(comp)}
vsp.DeleteGeom(mesh)
vsp.ComputeMassProps(0,160,0)
records['sphere']['mass']=fields(vsp.FindResultsID('Mass_Properties',0))

vsp.ClearVSPModel()
wing=vsp.AddGeom('WING','')
vsp.SetDriverGroup(wing,1,vsp.SPAN_WSECT_DRIVER,vsp.ROOTC_WSECT_DRIVER,vsp.TIPC_WSECT_DRIVER)
for name,value in [('Span',4.),('Root_Chord',1.),('Tip_Chord',1.),('Sweep',0.)]:setp(wing,name,'XSec_1',value)
setp(wing,'Tess_W','Shape',41)
setp(wing,'SectTess_U','XSec_1',31)
for i in (0,1):
    xs=vsp.GetXSec(vsp.GetXSecSurf(wing,0),i)
    vsp.SetParmVal(vsp.GetXSecParm(xs,'Camber'),0.)
    vsp.SetParmVal(vsp.GetXSecParm(xs,'ThickChord'),.02)
vsp.Update()
setp(wing,'PercLam','ParasiteDragProps',100.)
setp(wing,'FFWingEqnType','ParasiteDragProps',0.)
setp(wing,'FFUser','ParasiteDragProps',1.)
records['parasite']=fields(analysis('ParasiteDrag',{'LengthUnit':2,'VelocityUnit':1,'AltLengthUnit':1,'Altitude':0.,'RefFlag':0,'Sref':8.,'Vinf':30.}))
settings=vsp.FindContainer('VSPAEROSettings',0)
for name,value in {'Sref':8.,'bref':8.,'cref':1.,'RefFlag':0.,'Xcg':.25,'Vinf':30.,'Rho':1.225,'MachStart':.088159,'CpSliceFlag':0}.items():setp(settings,name,'VSPAERO',value)
vsp.WriteVSPFile('/work/truth-wing.vsp3',0)
analysis('VSPAEROComputeGeometry',{'GeomSet':-1,'ThinGeomSet':0,'UseModeFlag':0})
base={'GeomSet':-1,'ThinGeomSet':0,'UseModeFlag':0,'NCPU':1,'WakeNumIter':40,'AlphaStart':-1.,'AlphaEnd':1.,'AlphaNpts':3,'BetaNpts':1,'MachNpts':1,'ReCrefNpts':1}
root=analysis('VSPAEROSweep',base)
records['wing_sweep']=[fields(r) for r in vsp.GetStringResults(root,'ResultsVec') if vsp.GetResultsName(r)=='VSPAERO_History']
root=analysis('VSPAEROSweep',{**base,'AlphaStart':0.,'AlphaEnd':0.,'AlphaNpts':1,'UnsteadyType':1})
records['stability_convergence']=[fields(r) for r in vsp.GetStringResults(root,'ResultsVec') if vsp.GetResultsName(r)=='VSPAERO_History']
records['wing_stability']=[fields(r) for r in vsp.GetStringResults(root,'ResultsVec') if vsp.GetResultsName(r)=='VSPAERO_Stab']

vsp.ClearVSPModel()
body=vsp.AddGeom('FUSELAGE','')
setp(body,'Length','Design',4.)
setp(body,'Tess_U','Shape',161)
setp(body,'Tess_W','Shape',97)
surf=vsp.GetXSecSurf(body,0)
while vsp.GetNumXSec(surf)<41:vsp.InsertXSec(body,0,vsp.XS_ELLIPSE)
surf=vsp.GetXSecSurf(body,0)
n=vsp.GetNumXSec(surf)
for i in range(n-2,0,-1):
    xs=vsp.GetXSec(surf,i)
    if vsp.GetXSecShape(xs)!=vsp.XS_ELLIPSE:
        vsp.ChangeXSecShape(surf,i,vsp.XS_ELLIPSE);vsp.Update();xs=vsp.GetXSec(surf,i)
    fraction=i/(n-1)
    actual=vsp.SetParmValUpdate(vsp.GetXSecParm(xs,'XLocPercent'),fraction)
    if abs(actual-fraction)>1e-7:raise ValueError('Clamped station '+str(i)+': '+str(actual))
    diameter=.4*(4*fraction*(1-fraction))**.75
    vsp.SetParmVal(vsp.GetXSecParm(xs,'Ellipse_Width'),diameter)
    vsp.SetParmVal(vsp.GetXSecParm(xs,'Ellipse_Height'),diameter)
# Explicit analytic meridian tangents prevent copied default skin constraints.
for i in range(n):
    xs=vsp.GetXSec(surf,i)
    f=i/(n-1)
    slope=(.2/4)*.75*(4*f*(1-f))**(-.25)*4*(1-2*f) if 0<f<1 else (1e9 if i==0 else -1e9)
    angle=math.degrees(math.atan(slope))
    vsp.SetXSecContinuity(xs,1 if 0<i<n-1 else 0)
    vsp.SetXSecTanAngles(xs,vsp.XSEC_BOTH_SIDES,angle,angle,angle,angle)
    vsp.SetXSecTanStrengths(xs,vsp.XSEC_BOTH_SIDES,1.,1.,1.,1.)
vsp.Update()
wave=vsp.FindContainer('WaveDragSettings',0)
setp(wave,'Sref','WaveDrag',1.)
records['sears_haack']={'length':4.,'radius':.2,'stations':n,
    'sections':[[vsp.GetParmVal(vsp.GetXSecParm(vsp.GetXSec(surf,i),'XLocPercent')),vsp.GetXSecWidth(vsp.GetXSec(surf,i)),vsp.GetXSecHeight(vsp.GetXSec(surf,i))] for i in range(n)],
    'wave':fields(analysis('WaveDrag',{'Set':0,'Mach':1.5,'NumSlices':41,'NumRotSects':8}))}
records['sears_haack']['wave_refinement']=[{'slices':ns,'wave':fields(analysis('WaveDrag',{'Set':0,'Mach':1.5,'NumSlices':ns,'NumRotSects':8}))} for ns in (21,61,81)]
print('WEBVSP_TRUTH='+json.dumps(records,allow_nan=False))
