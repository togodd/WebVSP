"""Compact model-facing vocabulary; operation_schemas remains the validation authority."""
from __future__ import annotations


def operation_schema(edit: bool = False) -> dict:
    target={'type':'object','properties':{k:{'type':'string'} for k in ('geometry_id','ref','name')},'additionalProperties':False,
            'description':'Exactly one: observed geometry_id, earlier local ref, or case-insensitively unique exact name.'}
    section={'type':'object','properties':{'surface_index':{'type':'integer','minimum':0},'section_index':{'type':'integer','minimum':0}},'required':['surface_index','section_index'],'additionalProperties':False}
    kinds=['add_geometry','set_parameter','set_container_parameter','set_airfoil','add_section','delete_section','rename_geometry','reparent_geometry','delete_geometry','vspaero_auto_group','vspaero_group_name','vspaero_add_all','vspaero_ref_wing','set_section_shape']
    props={
        'kind':{'type':'string','enum':kinds},'target':target,'section':section,
        'parameter':{'type':'object','properties':{'parameter_ref':{'type':'string'},'name':{'type':'string'},'group':{'type':'string'}},'additionalProperties':False,'description':'Exact scoped parameter_ref OR name+group. Panel group XSec needs a native station; read back after driver changes.'},
        'value':{'type':'number'},'delta':{'type':'number'},'delta_percent':{'type':'number','exclusiveMinimum':-100},
        'container_id':{'type':'string'},'container_name':{'type':'string','description':'Exact native name such as VSPAEROSettings. set_container_parameter uses exactly one container_id/name, parameter, absolute value; stored in the candidate file.'},
        'naca4':{'type':'string','pattern':'^[0-9]{4}$','description':'Four-digit code only; e.g. 0012,2412. Five-digit and 6-series designation operations are not implemented.'},
        'note':{'type':'string','maxLength':200},
    }
    props.update(ref={'type':'string'},type={'type':'string','description':'Native geometry type from base geometry_types; WING/FUSELAGE/POD/STACK/PROP.'},
                     name={'type':'string'},parent={'anyOf':[target,{'type':'null'}]},shape={'type':'integer','minimum':0,'maximum':30},index={'type':'integer','minimum':0})
    return {'type':'array','minItems':1,'maxItems':128,'items':{'type':'object','properties':props,'required':['kind'],'additionalProperties':False},
            'description':'Ordered native operations, strictly validated by the backend. set_parameter requires target, parameter and exactly one of value/delta/delta_percent; set_airfoil requires target, section, naca4. '+'add_geometry requires unique ref+type, optional parent; section edits require target+section; set_section_shape adds shape; rename adds name; reparent uses parent; VSPAERO group actions use index/name or target. Local refs must be declared earlier.'}


def compact_design_schema(schema: dict, edit: bool = False) -> dict:
    # Model sees a compact shared field vocabulary; every request still goes through
    # the original discriminated Pydantic union and operation-specific invariants.
    result={k:v for k,v in schema.items() if k not in {'$defs','title'}}
    result['properties']={**schema['properties'],'operations':operation_schema(edit)}
    return result
