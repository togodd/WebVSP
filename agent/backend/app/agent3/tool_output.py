"""Model-visible JSON projection; full receipts remain in ToolMessage artifacts."""
from __future__ import annotations

import json
from typing import Any

# Identifiers, evidence status and small scalars are never replaced by malformed JSON.
_PROTECTED = {'ok','summary','code','effect_state','durability_status','candidate_ref','base_ref','run_id',
              'snapshot_sha256','durable_sha256','sha256','artifact_ref','artifact_id','path','quality',
              'warnings','reference','totals','planform','design_binding','conditions','units','assumptions',
              'digest','model_summary','summary_error'}
_LARGE = {'parameters','geometries','parts','results','cases','readback','fleet','analysis_settings','body','stdout'}


def project_output(payload: dict, limit: int = 16000) -> tuple[str,bool]:
    def dump(value):return json.dumps(value,ensure_ascii=False,default=str)
    if len(dump(payload)) <= limit:return dump(payload),False
    omitted = []
    def compact(value: Any, path: str = '', depth: int = 0):
        if depth > 10:
            omitted.append(path);return {'omitted':'nested content'}
        if isinstance(value,dict):
            return {k:compact(v,f'{path}.{k}',depth+1) for k,v in value.items()}
        key = path.rsplit('.',1)[-1]
        if isinstance(value,list):
            n=6 if key in _LARGE else 16
            rows=[compact(v,f'{path}[{i}]',depth+1) for i,v in enumerate(value[:n])]
            if len(value)>n:
                omitted.append(path);rows.append({'omitted_items':len(value)-n,'offset':n})
            return rows
        if isinstance(value,str) and len(value)>1500 and key not in _PROTECTED:
            omitted.append(path);return value[:1500]+' [text omitted]'
        return value
    result=compact(payload)
    result['truncated']=True
    result['projection']={'omitted_fields':omitted,'full_receipt':'Retained in the tool artifact; use bounded inspection pages or artifact_get with its returned artifact_ref.'}
    content=dump(result)
    if len(content)>limit:
        data=payload.get('data')
        # Keep structured, attributable evidence at the top level even for extreme results.
        result={k:v for k,v in result.items() if k!='data'}
        if isinstance(data,dict):
            result['data']={k:compact(v,k) for k,v in data.items() if k in _PROTECTED or isinstance(v,(int,float,bool,type(None)))}
        result['projection']['omitted_fields'].append('data (large fields; retrieve pages)')
        content=dump(result)
    if len(content)>limit:
        def minimum(value, depth=0):
            if depth>3:return "[details retained in artifact]"
            if isinstance(value,dict):return {k:minimum(v,depth+1) for k,v in list(value.items())[:20]}
            if isinstance(value,list):return [minimum(v,depth+1) for v in value[:2]]+[{'omitted_items':len(value)-2}] if len(value)>2 else [minimum(v,depth+1) for v in value]
            if isinstance(value,str) and len(value)>250:return value[:250]+" [omitted]"
            return value
        result=minimum(result)
        # The engineering digest has its own byte bound. Never destroy it when
        # reducing unrelated raw derivatives or product inventories.
        original = payload.get('data')
        if isinstance(original,dict) and isinstance(original.get('digest'),dict):
            if len(dump(original['digest']).encode()) <= 4000:
                result.setdefault('data',{})['digest'] = original['digest']
        if isinstance(payload.get('digest'),dict) and len(dump(payload['digest']).encode()) <= 4000:
            result['digest'] = payload['digest']
        if isinstance(original,dict) and isinstance(original.get('model_summary'),dict):
            if len(dump(original['model_summary']).encode()) <= 4000:
                result.setdefault('data',{})['model_summary'] = original['model_summary']
        result['truncated']=True
        content=dump(result)
    return content,True
