from platform_metrics import assess


def test_runtime_completion_does_not_prove_saved_geometry():
    spec={'output_paths':['/work/a.vsp3'],'max_model_calls':3}
    report=assess(spec,{'status':'done','events':[]})
    assert not report['passed']
    assert {'model_calls_recorded','native_reopen:/work/a.vsp3','durable_receipt:/work/a.vsp3'} <= {c['check'] for c in report['checks'] if not c['passed']}


def test_manifest_controls_read_only_question_acceptance():
    spec={'expected_status':'waiting_question','forbid_design':True,'max_model_calls':3}
    evidence={'status':'waiting_question','audit':[{'kind':'model_finished','metadata':{}}],
        'events':[{'type':'question_requested','payload':{}}]}
    assert assess(spec,evidence)['passed']
    evidence['events'].append({'type':'tool_call','payload':{'tool':'vsp_python'}})
    assert not assess(spec,evidence)['passed']


def test_missing_or_bad_native_convergence_is_not_accepted():
    spec={'required_analyses':['vspaero_sweep'],'max_model_calls':3}
    evidence={'status':'done','audit':[{'kind':'model_finished','metadata':{}}],
        'native':{'sweeps':[{'record':{'analysis':'vspaero_sweep','snapshot_sha256':'a','data':{'cases':[{'cd':-.1}]}}}]}}
    failed={c['check'] for c in assess(spec,evidence)['checks'] if not c['passed']}
    assert {'aero_finite_positive_drag','aero_convergence_evidence'} <= failed


def test_exports_use_persisted_artifact_metadata_and_require_nonempty_hashes():
    spec={'required_exports':['svg'],'max_model_calls':3}
    product={'name':'model.svg','sha256':'a'*64,'size_bytes':128,'artifact_ref':'product'}
    evidence={'status':'done','audit':[{'kind':'model_finished','metadata':{}}],
        'native':{'product_verifications':[{'artifact_ref':'product','ok':True}], 'sweeps':[{'record':{'analysis':'export_cad'},
            'artifact':{'metadata':{'products':[product]}}}]}}
    assert assess(spec,evidence)['passed']
    product['size_bytes']=0
    assert not assess(spec,evidence)['passed']
    product['size_bytes']=128
    product.pop('sha256')
    assert not assess(spec,evidence)['passed']

def test_analysis_and_study_lineage_must_match_the_delivered_snapshot():
    saved = 'a' * 64
    spec = {'required_analyses': ['vspaero_sweep'], 'required_studies': [{'kind': 'trim', 'max_solver_launches': 10}], 'output_paths': ['/work/a.vsp3'], 'max_model_calls': 3}
    evidence = {'status': 'done', 'audit': [{'kind': 'model_finished', 'metadata': {}}],
        'events': [{'type': 'tool_result', 'payload': {'tool': 'workspace_save_candidate', 'ok': True,
            'data': {'path': 'a.vsp3', 'durability_status': 'verified', 'effect_state': 'committed', 'durable_sha256': saved}}}],
        'native': {
            'sweeps': [
                {'record': {'analysis': 'vspaero_sweep', 'snapshot_sha256': saved, 'data': {'cases': [{'cl': .4, 'cd': .02, 'log10_max_residual': -4}]}}},
                {'artifact': {'metadata': {'analysis': 'trim', 'snapshot_sha256': saved}}, 'record': {'converged': True, 'solver_launches': 4,
                    'configuration': {'tolerance': .001, 'alpha_bounds_deg': [-5, 10], 'deflection_bounds_deg': [-15, 15]},
                    'residuals': {'cl': 0, 'cmy': 0}, 'alpha_deg': 2, 'deflection_deg': 0}},
            ],
            '/work/a.vsp3': {'geometry_count': 1, 'sha256': saved},
        }}
    assert assess(spec, evidence)['passed']
    evidence['native']['sweeps'][0]['record']['snapshot_sha256'] = 'b' * 64
    failed = {check['check'] for check in assess(spec, evidence)['checks'] if not check['passed']}
    assert 'analysis_lineage:vspaero_sweep' in failed

