"""The current workspace text wire preserves Unicode and optimistic concurrency."""
from app.agent3.models import ToolCall
from app.agent3.tools import Registry
from app.agent3.workspace_tools import register_workspace_tools


def test_workspace_text_wire_is_utf8_text_and_overwrites_require_version():
    calls = []
    def browser(api, args):
        calls.append((api,args))
        return {'ok':True,'path':args['path'],'byte_count':len(args['text'].encode()),'effect_state':'committed'}
    registry = Registry()
    register_workspace_tools(registry, browser)
    result = registry.execute(ToolCall(name='workspace_write_text', arguments={'path':'/work/test.txt','text':'飞机','mode':'create'}), 'thread')
    assert result.ok and result.data['byte_count'] == 6
    assert calls == [('agent_workspace_write_text', {'path':'test.txt','text':'飞机','mode':'create'})]
    before = len(calls)
    result = registry.execute(ToolCall(name='workspace_write_text', arguments={'path':'test.txt','text':'x','mode':'overwrite'}), 'thread')
    assert not result.ok and 'Read the file first' in result.error
    assert len(calls) == before
