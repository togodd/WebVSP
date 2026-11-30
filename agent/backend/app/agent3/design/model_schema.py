"""Compact model-facing vocabulary; operation_schemas remains the validation authority."""
from __future__ import annotations


def operation_schema(edit: bool = False) -> dict:
    target={'type':'object','properties':{k:{'type':'string'} for k in ('geometry_id','ref','name')},'additionalProperties':False,
            'description':'One of geometry_id/ref/name.'}
    section={'type':'object','properties':{'surface_index':{'type':'integer','minimum':0},'section_index':{'type':'integer','minimum':0}},'required':['surface_index','section_index'],'additionalProperties':False}
    kinds=['add_geometry','set_parameter','set_container_parameter','set_airfoil','add_section','delete_section','rename_geometry','reparent_geometry','delete_geometry','vspaero_auto_group','vspaero_group_name','vspaero_add_all','vspaero_ref_wing','set_section_shape']
    props={
        'kind':{'type':'string','enum':kinds},'target':target,'section':section,
        'parameter':{'type':'object','properties':{'parameter_ref':{'type':'string'},'name':{'type':'string'},'group':{'type':'string'}},'additionalProperties':False,'description':'parameter_ref OR name+group; XSec needs section.'},
        'value':{'type':'number'},'delta':{'type':'number'},'delta_percent':{'type':'number','exclusiveMinimum':-100},
        'container_id':{'type':'string'},'container_name':{'type':'string','description':'Native name, e.g. VSPAEROSettings; or container_id.'},
        'naca4':{'type':'string','pattern':'^[0-9]{4}$','description':'NACA4, e.g. 0012. Other families: profile.'},
        'note':{'type':'string','maxLength':200},
    }
    props.update(ref={'type':'string'},type={'type':'string','description':'Native geometry type from base geometry_types; WING/FUSELAGE/POD/STACK/PROP.'},
                     name={'type':'string'},parent={'anyOf':[target,{'type':'null'}]},shape={'type':'integer','minimum':0,'maximum':30},index={'type':'integer','minimum':0})
    kinds.extend(['batch_set_parameters','set_geom_set','set_mass_props','transform_geometry','add_parm_link','add_control_surface'])
    props.update(
        profile={'type':'object','properties':{
            'family':{'type':'string','enum':['naca4','naca5','six_series','cst','biconvex','wedge','coordinates']},
            'code':{'type':'string','description':'Non-reflex NACA five digit, e.g. 23012'},
            'series':{'type':'string','enum':['63','64','65','66','67','63A','64A','65A']},
            'thickness_ratio':{'type':'number','exclusiveMinimum':0,'maximum':.5},
            'ideal_cl':{'type':'number','minimum':0,'maximum':2},'a':{'type':'number','minimum':0,'maximum':1},
            'upper':{'type':'array','items':{'type':'number'},'minItems':2,'maxItems':32},
            'lower':{'type':'array','items':{'type':'number'},'minItems':2,'maxItems':32},
            'data':{'type':'string','description':'Selig/Lednicer .dat contents'},
        },'required':['family'],'additionalProperties':False},
        values={'type':'array','minItems':1,'maxItems':128,'items':{'type':'object','properties':{'parameter_ref':{'type':'string'},'value':{'type':'number'}},'required':['parameter_ref','value'],'additionalProperties':False}},
        set_index={'type':'integer','minimum':3}, enabled={'type':'boolean'},
        properties={'type':'object','additionalProperties':{'type':'number'},'description':'Native mass fields Density/Mass_Area/Shell_Flag/PointMass/CGx,y,z/Ixx,yy,zz,xy,xz,yz in explicitly chosen native units.'},
        translation={'type':'array','items':{'type':'number'},'minItems':3,'maxItems':3},
        rotation_deg={'type':'array','items':{'type':'number'},'minItems':3,'maxItems':3},
        source={'type':'string'}, destination={'type':'string'}, scale={'type':'number'}, offset={'type':'number'},
        surface_index={'type':'integer','minimum':0}, u_start={'type':'number','minimum':0,'exclusiveMaximum':1},
        u_end={'type':'number','exclusiveMinimum':0,'maximum':1}, chord_fraction={'type':'number','exclusiveMinimum':0,'exclusiveMaximum':1},
        deflection_mode={'type':'string','enum':['symmetric','antisymmetric','custom']},
        gains={'type':'array','items':{'type':'number'},'description':'Custom gain per native symmetric copy; inspect readback.'},
    )
    return {'type':'array','minItems':1,'maxItems':128,'items':{'type':'object','properties':props,'required':['kind'],'additionalProperties':False},
            'description':'Ordered native operations. set_parameter: target, parameter, value/delta/delta_percent. '+'add_geometry: ref+type; section edits: target+section. Local refs declared first.'}


def compact_design_schema(schema: dict, edit: bool = False) -> dict:
    # Model sees a compact shared field vocabulary; every request still goes through
    # the original discriminated Pydantic union and operation-specific invariants.
    result={k:v for k,v in schema.items() if k not in {'$defs','title'}}
    result['properties']={**schema['properties'],'operations':operation_schema(edit)}
    from app.agent3.model_tools import compact_schema
    return compact_schema(result)
