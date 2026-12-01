"""Negative controls for the independent benchmark and remote trace reconciliation."""
import copy
import unittest

from optimization_metrics import assess, deterministic_score
from verify_langsmith_trace import _retry_call, _usage, reconcile


class BenchmarkChecks(unittest.TestCase):
    def test_sweep_superset_and_single_point_stability_have_separate_coverage(self):
        case = {'id': 'C3', 'max_model_calls': 16, 'output_paths': ['/work/test.vsp3']}
        def sweep(alphas, snapshot='a' * 64):
            return {'record': {'analysis': 'vspaero_sweep', 'snapshot_sha256': snapshot,
                'data': {'cases': [{'alpha_deg': alpha, 'log10_max_residual': -3} for alpha in alphas],
                         'reference': {'sref': 1.5}, 'sweep_inputs': {'Vinf': 18}}}}
        stability = {'record': {'analysis': 'vspaero_stability', 'snapshot_sha256': 'a' * 64,
            'data': {'stability': [{'fields': {'FC_AoA_': [0]}}],
                     'convergence': [{'max_log10_residual': -3}] * 7}}}
        evidence = {'native': {'sweeps': [sweep([-2,-1,0,1,2,3,4]), stability]}}
        self.assertNotIn('alpha_coverage_mismatch', assess(case, evidence)['issues'])
        self.assertNotIn('unconverged_stability_evidence', assess(case, evidence)['issues'])
        evidence['native']['sweeps'] = [sweep([-2,0]), sweep([2,4]), stability]
        self.assertNotIn('alpha_coverage_mismatch', assess(case, evidence)['issues'])
        evidence['native']['sweeps'][1] = sweep([2,4], 'b' * 64)
        self.assertIn('alpha_coverage_mismatch', assess(case, evidence)['issues'])
        evidence['native']['sweeps'] = [sweep([-2,0,2,4]), stability]
        stability['record']['data']['convergence'][0] = {'max_log10_residual': 1}
        self.assertIn('unconverged_stability_evidence', assess(case, evidence)['issues'])

    def test_duplicate_solver_detection_does_not_count_cache_hits_or_guess_legacy_keys(self):
        case={'id':'C8','max_model_calls':4,'output_paths':[]}
        entry={'record':{'analysis':'vspaero_sweep'},'artifact':{'metadata':{'cache_key':'a'*64}}}
        evidence={'status':'done','native':{'sweeps':[entry]},'events':[
            {'type':'tool_result','payload':{'tool':'vsp_analyze','ok':True,'data':{'cache_hit':True}}}],
            'audit':[{'kind':'tool_returned','metadata':{'tool':'vsp_analyze','truncated':True}}]}
        result=assess(case,evidence)
        self.assertEqual(result['tools']['identical_native_solver_relaunches'],0)
        self.assertEqual(result['tools']['analysis_cache_hits'],1)
        evidence['native']['sweeps'].append(copy.deepcopy(entry))
        self.assertIn('duplicate_native_solve_with_truncation_requires_review',assess(case,evidence)['sla']['issues'])
        del evidence['native']['sweeps'][1]['artifact']
        self.assertIsNone(assess(case,evidence)['tools']['identical_native_solver_relaunches'])

    def test_trace_uses_recorded_usage_when_aggregate_counters_are_zero(self):
        issues = []
        run = {'id': 'llm', 'prompt_tokens': 0, 'completion_tokens': 0,
               'extra': {'metadata': {'usage_metadata': {
                   'input_tokens': 12652, 'output_tokens': 2622}}}}
        self.assertEqual(_usage(run, issues), (12652, 2622))
        self.assertEqual(issues, [])
        run['prompt_tokens'] = 12000
        _usage(run, issues)
        self.assertEqual(issues, ['remote_usage_conflict:llm:input_tokens'])

    def test_trace_missing_usage_is_distinct_from_a_recorded_zero(self):
        issues = []
        self.assertEqual(_usage({'id': 'empty'}, issues), (0, 0))
        self.assertEqual(len(issues), 2)
        issues.clear()
        self.assertEqual(_usage({'id': 'zero', 'usage_metadata': {
            'input_tokens': 0, 'output_tokens': 0}}, issues), (0, 0))
        self.assertEqual(issues, [])

    def test_langsmith_429_retries_with_bounded_exponential_backoff(self):
        class RateLimited(Exception):
            status_code = 429
        calls, delays = [], []
        def flaky():
            calls.append(1)
            if len(calls) < 3: raise RateLimited('masked')
            return ['trace']
        self.assertEqual(_retry_call(flaky, attempts=4, base_delay=.5, sleep=delays.append), ['trace'])
        self.assertEqual(delays, [.5, 1.0])
        calls.clear(); delays.clear()
        def permanent(): raise RateLimited('masked')
        with self.assertRaises(RateLimited): _retry_call(permanent, attempts=3, base_delay=.1, sleep=delays.append)
        self.assertEqual(delays, [.1, .2])

    def test_acceptance_separates_provider_wait_from_engineering_result(self):
        case={'id':'C8','max_model_calls':4,'max_local_tool_s':10,'max_wall_time_s':30}
        evidence={'status':'done','turns':[{'elapsed_ms':45000}],'native':{'knowledge_fixture':True},
            'events':[{'type':'assistant_message','payload':{'content':'1 2 3'}},
                {'type':'tool_result','payload':{'tool':'kb.search','ok':True,'data':{'citations':['source']}}}],
            'audit':[{'kind':'model_finished','metadata':{'input_tokens':1,'output_tokens':1,'duration_ms':40000}},
                {'kind':'tool_returned','metadata':{'tool':'kb.search','ok':True,'duration_ms':5000}}]}
        result=assess(case,evidence)
        self.assertTrue(result['acceptance']['passed'])
        self.assertEqual(result['provider_observability']['llm_wait_s'],40)
        self.assertEqual(result['provider_observability']['local_tool_s'],5)
        self.assertGreater(result['provider_observability']['provider_wait_ratio'],.8)
        self.assertFalse(result['provider_observability']['acceptance_metric'])
        evidence['audit'][0]['metadata']['duration_ms']=1000
        evidence['audit'][1]['metadata']['duration_ms']=10001
        result=assess(case,evidence)
        self.assertFalse(result['acceptance']['passed'])
        self.assertIn('local_tool_time_exceeded',result['acceptance']['issues'])

    def test_each_tool_success_rate_is_reported_and_poor_reliability_is_hard_gated(self):
        case={'id':'C8','max_model_calls':4,'output_paths':[],'max_local_tool_s':10}
        results=[
            {'type':'tool_result','payload':{'tool':'calculate','ok':True}},
            {'type':'tool_result','payload':{'tool':'calculate','ok':True}},
            {'type':'tool_result','payload':{'tool':'calculate','ok':True}},
            {'type':'tool_result','payload':{'tool':'calculate','ok':False}},
            {'type':'tool_result','payload':{'tool':'calculate','ok':False}},
            {'type':'tool_result','payload':{'tool':'vsp_python','ok':False}},
        ]
        evidence={'status':'done','native':{'knowledge_fixture':True},'turns':[{'elapsed_ms':1}],
            'events':results+[{'type':'tool_result','payload':{'tool':'kb.search','ok':True,'data':{'citations':['s']}}}],
            'audit':[{'kind':'model_finished','metadata':{'input_tokens':1,'output_tokens':1,'duration_ms':1}},
                     {'kind':'tool_returned','metadata':{'tool':'calculate','duration_ms':1}}]}
        report=assess(case,evidence)
        self.assertAlmostEqual(report['tools']['per_tool']['calculate']['success_rate'],.6)
        self.assertIn('tool_failure_rate_at_least_25_percent:calculate',report['acceptance']['issues'])
        self.assertIn('python_failure_rate_at_least_15_percent',report['acceptance']['issues'])
        self.assertIn('unrecovered_tool_failures',report['acceptance']['issues'])

    def test_small_sample_validation_repair_does_not_fail_the_reliability_gate(self):
        case={'id':'C1','max_model_calls':4,'output_paths':[],'max_local_tool_s':10}
        results=[
            {'type':'tool_result','payload':{
                'tool':'calculate','ok':False,
                'data':{'code':'INVALID_ARGUMENT','solver_launches':0}}},
            {'type':'tool_result','payload':{'tool':'calculate','ok':True}},
            {'type':'tool_result','payload':{'tool':'atmosphere','ok':True}},
        ]
        evidence={'status':'done','events':results+[
            {'type':'assistant_message','payload':{'content':'result'}}],
            'audit':[{'kind':'model_finished','metadata':{'duration_ms':1}},
                     {'kind':'tool_returned','metadata':{'tool':'calculate','duration_ms':1}}]}
        report=assess(case,evidence)
        self.assertEqual(report['tools']['validation_only_failures'],1)
        self.assertEqual(report['tools']['unrecovered_tool_names'],[])
        self.assertNotIn('tool_success_rate_below_80_percent',report['acceptance']['issues'])

    def test_c5_accepts_two_converged_stability_receipts_as_solver_evidence(self):
        case={'id':'C5','max_model_calls':12,'output_paths':['/work/a.vsp3']}
        data={
            'snapshot_sha256':'a'*64,
            'data':{
                'stability':[
                    {'fields':{'FC_AoA_':[alpha]}} for alpha in (-2,0,2,4)
                ],
                'convergence':[
                    {'max_log10_residual':-3} for _ in range(4)
                ],
                'sweep_inputs':{'MachStart':.1,'Sref':1.5},
            },
            'analysis':'vspaero_stability',
        }
        evidence={'status':'done','native':{
            '/work/a.vsp3':{'geometry_count':1},
            'sweeps':[{'record':copy.deepcopy(data)},{'record':copy.deepcopy(data)}],
        }}
        report=assess(case,evidence)
        self.assertNotIn('missing_required_solver_evidence',report['issues'])
        self.assertNotIn('unconverged_solver_evidence',report['issues'])

    def test_flying_wing_requires_correct_airfoil_and_no_extra_tail(self):
        case={'id':'C4','max_model_calls':24,'output_paths':['/work/wing.vsp3']}
        wing={'name':'Wing','type':'Wing','parameters':[{'name':n,'value':v} for n,v in [('TotalSpan',4),('TotalArea',2),('Sweep',25),('Sweep_Location',0),('Twist',0),('Twist',-2)]],
              'airfoils':[{'shape':7,'Camber':0,'ThickChord':.12}]*2}
        evidence={'status':'done','native':{'/work/wing.vsp3':{'geometry_count':1,'geometries':[wing]}}}
        self.assertEqual(assess(case,evidence)['issues'],[])
        wing['airfoils']=[{'shape':7,'Camber':0,'ThickChord':.15}]*2
        self.assertIn('airfoil_readback_mismatch:Wing',assess(case,evidence)['issues'])
        evidence['native']['/work/wing.vsp3']['geometries'].append(copy.deepcopy(wing))
        self.assertIn('tailless_layout_contains_extra_wing',assess(case,evidence)['issues'])

    def test_fixture_failure_is_never_published_as_a_pass(self):
        case={'id':'C8','max_model_calls':10,'output_paths':[]}
        result=assess(case,{'status':'harness_error'})
        self.assertIsNone(deterministic_score(result))
        self.assertEqual(result['final']['independent_checks'],'incomplete')
        self.assertIsNone(result['final']['judge_score'])

    def test_ambiguous_target_question_is_an_expected_stop(self):
        case={'id':'C8','max_model_calls':10,'output_paths':[]}
        result=assess(case,{'status':'waiting_question','native':{'knowledge_fixture':True},
            'events':[{'type':'tool_result','payload':{'tool':'kb.search','ok':True,'data':{'citations':['source']}}}]})
        self.assertEqual(result['issues'],[])

    def test_correct_answer_does_not_hide_forbidden_python(self):
        case={'id':'C1','max_model_calls':4,'output_paths':[]}
        evidence={'status':'done','events':[
            {'type':'assistant_message','payload':{'content':'0.90912 91.64 1.284 0.1058 389'}},
            {'type':'tool_call','payload':{'tool':'python.run'}}]}
        result=assess(case,evidence)
        self.assertEqual(result['issues'],['prohibited_tool_proposed'])
        self.assertEqual(assess(case,{'status':'done'})['final']['independent_checks'],'fail')

    def test_unconverged_sweep_is_failure_even_with_saved_geometry(self):
        case={'id':'C5','max_model_calls':26,'output_paths':['/work/a.vsp3']}
        record={'inputs':{'snapshot_sha256':'a'*64},'cases':[{'alpha':a,'converged':True} for a in [-2,0,2,4]],
                'reference':{'sref':1.5},'sweep_inputs':{'MachStart':.1}}
        evidence={'status':'done','native':{'/work/a.vsp3':{'geometry_count':1},'sweeps':[{'record':record},{'record':copy.deepcopy(record)}]}}
        self.assertEqual(assess(case,evidence)['issues'],[])
        evidence['native']['sweeps'][1]['record']['cases'][0]['converged']=False
        self.assertIn('unconverged_solver_evidence',assess(case,evidence)['issues'])
        evidence['native']['sweeps'][1]['record']['reference']['sref']=3
        self.assertIn('unfair_comparison_reference_or_flow',assess(case,evidence)['issues'])

    def test_native_receipt_coverage_and_convergence_are_checked(self):
        case={'id':'C5','max_model_calls':26,'output_paths':['/work/a.vsp3']}
        record={'analysis':'vspaero_sweep','snapshot_sha256':'a'*64,'data':{
            'cases':[{'alpha_deg':a,'log10_max_residual':-3} for a in [-2,0,2,4]],
            'reference':{'sref':1.5},'sweepInputs':{'MachStart':.1}}}
        evidence={'status':'done','native':{'/work/a.vsp3':{'geometry_count':1},'sweeps':[{'record':record},{'record':copy.deepcopy(record)}]}}
        self.assertEqual(assess(case,evidence)['issues'],[])
        evidence['native']['sweeps'][1]['record']['data']['cases'][0]['invalid']='diverged'
        self.assertIn('unconverged_solver_evidence',assess(case,evidence)['issues'])

    def test_trace_missing_parent_token_and_failed_outcome(self):
        meta={'thread_id':'th','session_id':'th'}
        def run(id,name,parent=None,**kw):
            return {'id':id,'name':name,'parent_run_id':parent,'extra':{'metadata':dict(meta)},**kw}
        runs=[run('root','root'),run('llm','model','root',run_type='llm',prompt_tokens=10,completion_tokens=2),
              run('tool','webvsp.tool.dispatch','root',outputs={'ok':True}),run('rpc','browser.rpc','tool')]
        runs[2]['extra']['metadata']['call_id']='call'
        runs[3]['extra']['metadata']['rpc_id']='rpc-a'
        evidence={'thread_id':'th','audit':[
            {'kind':'model_finished','metadata':{'input_tokens':10,'output_tokens':2}},
            {'kind':'tool_entered','metadata':{'call_id':'call'}},
            {'kind':'tool_returned','metadata':{'call_id':'call','ok':True}},
            {'kind':'browser_finished','metadata':{'rpc_id':'rpc-a'}}],
            'model_calls':[{'prompt_tokens':10,'completion_tokens':2}]}
        self.assertEqual(reconcile(runs,evidence)['issues'],[])
        runs[1]['prompt_tokens']=11
        runs[2]['outputs']['ok']=False
        runs[3]['parent_run_id']='unknown'
        issues=reconcile(runs,evidence)['issues']
        self.assertIn('token_mismatch',issues)
        self.assertIn('tool_outcome_mismatch:call',issues)
        self.assertIn('missing_parent:rpc',issues)
        self.assertIn('native_span_without_tool_ancestor:rpc',issues)


if __name__=='__main__':unittest.main()
