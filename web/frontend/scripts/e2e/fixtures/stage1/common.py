import json
import math

NAMES = set('Diameter Angle Mode A0 Amin Ae AminW PropMode NumBlade PrimaryDir JointRotate JointTranslate X_Rel_Location Y_Rel_Location Z_Rel_Location Length OrderPolicy XDelta YDelta ZDelta XLocPercent InLEMode OutLEMode InTEMode OutTEMode TotalSpan TotalArea TotalChord Span Root_Chord Tip_Chord ThickChord Series Offset UTrimMin UTrimMax UTrimFlag XradN XlenA YradN ZradNL NumAcross NumTandem'.split())


def finish(case, metrics):
    expected=[]
    for geom in vsp.FindGeoms():
        read=vk.geometry_readback(geom)
        read['parameters']=[p for p in read['parameters'] if p['name'] in NAMES or p['group']=='EngineModel']
        read['sections']=[]
        if vsp.GetGeomTypeName(geom).upper() in {'FUSELAGE','STACK','WING'}:
            surface=vsp.GetXSecSurf(geom,0)
            for i in range(vsp.GetNumXSec(surface)):
                section=vsp.GetXSec(surface,i)
                entry={'id':section,'shape':vsp.GetXSecShape(section),
                    'Width':vsp.GetXSecWidth(section),'Height':vsp.GetXSecHeight(section)}
                if entry['shape']==vsp.XS_EDIT_CURVE:
                    entry['edit_curve']={'u':list(vsp.GetEditXSecUVec(section)),'points':vk._xyz_rows(vsp.GetEditXSecCtrlVec(section,True))}
                read['sections'].append(entry)
        expected.append(read)
    # Fixture coordinates are explicitly interpreted in metres, not converted by a fictitious native unit setter.
    print(json.dumps({'length_unit':'m','area_unit':'m2','case':case,'metrics':metrics,'expected':expected},separators=(',',':')))
