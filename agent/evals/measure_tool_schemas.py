#!/usr/bin/env python3
"""Measure actual LangChain OpenAI tool JSON without a model or deployment data."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[2]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--source',type=Path,default=ROOT)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    sys.path.insert(0,str(args.source/'agent/backend'))
    from app.store.sqlite_store import Database
    from app.agent3.store import AgentStore
    from app.agent3.tools_impl import build_registry
    from app.agent3.langchain_engine import _tool_from_spec
    from app.agent3.task_middleware import EngineeringContextMiddleware
    from langchain.agents.middleware import TodoListMiddleware
    from langchain_core.utils.function_calling import convert_to_openai_tool
    from langchain_core.messages import HumanMessage

    class Request(SimpleNamespace):
        def override(self,**kw):return Request(**{**vars(self),**kw})

    def measure(tools):
        schemas=[convert_to_openai_tool(t) for t in tools]
        encode=lambda s:json.dumps(s,ensure_ascii=False,separators=(',',':'))
        raw=encode(schemas)
        return {'tool_count':len(tools),'json_characters':len(raw),'utf8_bytes':len(raw.encode()),
                'cad_tools':{s['function']['name']:len(encode(s).encode()) for s in schemas if s['function']['name'] in {'design_candidate_create','design_component_edit'}}}

    with tempfile.TemporaryDirectory(prefix='webvsp-schema-') as tmp:
        root=Path(tmp);db=Database(root/'e.db');db.init()
        runtime=SimpleNamespace(state=SimpleNamespace(database=db),store=AgentStore(root/'a.db'),_thread_id='t',_browser_binding=True,_browser_session=None,browser_call=lambda *a,**kw:None)
        reg=build_registry(runtime,'p')
        tools=[_tool_from_spec(s,reg,'t') for s in reg.specs()]+TodoListMiddleware().tools
        result={'method':'convert_to_openai_tool; compact UTF-8 JSON, including TodoListMiddleware and empty-history engineering phase gate. Bytes are not token estimates or full HTTP request sizes.',
                'full_registry':measure(tools),'first_call_after_middlewares':{}}
        initial=EngineeringContextMiddleware(runtime)._phase_request(Request(state={'messages':[]},tools=tools))
        try:
            from app.agent3.tool_disclosure import ToolDisclosureMiddleware
            specs=json.loads((ROOT/'agent/evals/conceptual-cases.json').read_text())['cases']
            legacy=json.loads((ROOT/'agent/evals/complex-cases.json').read_text())['cases']
            for spec in specs:
                if spec.get('legacy_case'):spec={**spec,**legacy[spec['legacy_case']]}
                selected=ToolDisclosureMiddleware().wrap_model_call(Request(messages=[HumanMessage(content=spec['turns'][0])],tools=initial.tools),lambda r:r.tools)
                result['first_call_after_middlewares'][spec['id']]=measure(selected)
        except ModuleNotFoundError:
            result['disclosure']='not_implemented_in_source'
            result['first_call_after_middlewares']['all']=measure(initial.tools)
        args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False))
        print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':main()
