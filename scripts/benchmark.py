#!/usr/bin/env python
"""Independent contract/evidence grader and isolated task staging; no hidden LLM parser."""
import argparse
import copy
import datetime
import hashlib
import json
import math
from pathlib import Path
import shutil
import statistics
import sys
import zipfile

from specification import normalize, SpecError
from campaign import read, write, fingerprint, assess, NUMERICAL_LIMITS
from verify_numerics import compare

OPS = {'eq', 'le', 'ge', 'contains', 'absent'}
DISPOSITIONS = {'design', 'clarification_needed', 'unsupported', 'conflicting_requirements'}


def get(obj, path):
    cur=obj
    for part in path.split('.'):
        if not isinstance(cur,dict) or part not in cur:return None
        cur=cur[part]
    return cur


def check_rule(obj, rule):
    actual=get(obj,rule['path']); value=rule.get('value'); op=rule['op']
    numeric=lambda x:type(x) in (int,float) and math.isfinite(x)
    if op=='absent':return actual is None
    if op=='eq':
        if isinstance(actual,bool) != isinstance(value,bool):return False
        if numeric(actual) and numeric(value):return math.isclose(actual,value,rel_tol=1e-9,abs_tol=1e-9)
        return actual==value
    if op=='le':return numeric(actual) and numeric(value) and actual<=value+1e-9
    if op=='ge':return numeric(actual) and numeric(value) and actual>=value-1e-9
    if op=='contains':return isinstance(actual,(list,str)) and value in actual
    raise SpecError('Unknown rubric operator')


def load_suite(path):
    suite=read(path)
    if suite.get('schema_version')!=1 or not suite.get('suite_id') or not isinstance(suite.get('cases'),list):
        raise SpecError('Invalid benchmark suite')
    cases=suite['cases'];ids=[]
    for c in cases:
        if not isinstance(c.get('id'),str) or not c['id'].replace('_','').isalnum():
            raise SpecError('Case IDs must be path-safe alphanumeric/underscore strings')
        ids.append(c['id'])
        if c.get('expected_disposition') not in DISPOSITIONS or c.get('tier') not in ('fast','solve'):
            raise SpecError('Case disposition or tier is invalid')
        if c.get('split') not in ('development','holdout') or not isinstance(c.get('prompt'),str):
            raise SpecError('Case split or prompt invalid')
        for r in c.get('rules',[]):
            if r.get('op') not in OPS or not isinstance(r.get('path'),str):raise SpecError('Invalid grading rule')
    if len(set(ids))!=len(ids):raise SpecError('Duplicate case ID')
    return suite


def seal(suite_path,output):
    suite=load_suite(suite_path);dest=Path(output)
    if dest.exists():raise SpecError('Seal already exists; never overwrite a benchmark commitment')
    record=dict(schema_version=1,suite_id=suite['suite_id'],suite_sha256=fingerprint(suite),
                created_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                cases={c['id']:fingerprint(c) for c in suite['cases']},
                notice='A commitment detects changes; it is not OS isolation or proof that the solver did not read the grader.')
    write(dest,record);return record


def sealed_suite(suite_path,seal_path):
    s=load_suite(suite_path);record=read(seal_path)
    if record.get('suite_sha256')!=fingerprint(s) or record.get('cases')!={c['id']:fingerprint(c) for c in s['cases']}:
        raise SpecError('Benchmark changed after commitment')
    return s,record


def case_by_id(suite,case_id):
    found=[c for c in suite['cases'] if c['id']==case_id]
    if len(found)!=1:raise SpecError('Unknown benchmark case')
    return found[0]


def stage(suite_path,seal_path,case_id,skill_root,output,track='candidate'):
    suite,commit=sealed_suite(suite_path,seal_path);case=case_by_id(suite,case_id)
    dest=Path(output).resolve()
    if dest.exists() and any(dest.iterdir()):raise SpecError('Stage destination must be empty')
    if track not in ('baseline','candidate'):raise SpecError('Unknown evaluation track')
    dest.mkdir(parents=True,exist_ok=True)
    source=Path(skill_root).resolve()
    if source.suffix.lower()=='.zip':
        with zipfile.ZipFile(source) as z:
            members=[n for n in z.namelist() if n.startswith('hfss-antenna-design/') and not n.endswith('/')]
            if not members:raise SpecError('Baseline archive contains no skill')
            for n in members:
                rel=Path(n)
                if '..' in rel.parts or rel.is_absolute():raise SpecError('Unsafe archive entry')
                target=dest/rel;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(z.read(n))
    else:
        if not (source/'SKILL.md').is_file():raise SpecError('Skill root missing SKILL.md')
        shutil.copytree(source,dest/'hfss-antenna-design',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    # No expected disposition, grading rules, reference dimensions or old output paths are staged.
    task=dict(case_id=case_id,prompt=case['prompt'],tier=case['tier'],budget=case.get('budget'),
              response_format=dict(disposition='design | clarification_needed | unsupported | conflicting_requirements',
                                   spec='JSON design specification when disposition=design',
                                   reason='Explain limitations or ambiguity; not a fabricated impossibility proof',
                                   requirement_mapping='optional list mapping prompt requirements to spec fields',
                                   campaign_directory='optional local actual campaign path',
                                   run_directory='optional independently solved local run path'),
              instructions='Use the local skill. Do not read grader/original workspace/other cases. Submit response.json. Fast cases require no AEDT. Solve cases require actual evidence within the stated budget; never silently weaken requirements.')
    write(dest/'task.json',task)
    (dest/'AGENTS.md').write_text('# Isolated antenna benchmark\n\nRead hfss-antenna-design/SKILL.md and task.json. Work only in this task directory. Do not inspect the original workspace, evaluator or other cases. Use outputs/ for runs.\n',encoding='utf-8')
    sources={p.relative_to(dest).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
             for p in (dest/'hfss-antenna-design').rglob('*') if p.is_file()}
    receipt=dict(case_id=case_id,suite_sha256=commit['suite_sha256'],case_sha256=commit['cases'][case_id],
                 task_sha256=fingerprint(task),track=track,staged_epoch=__import__('time').time(),
                 skill_files=sources,identity='stage_only_no_agent_execution',
                 design_session=dict(independent=False,session_id=None,disclosed_case_ids=[]),
                 isolation='Logical separate directory only. For real holdout use a fresh agent with filesystem access restricted to this staged directory.')
    write(dest/'stage_receipt.json',receipt)
    return dict(directory=str(dest),case_id=case_id,track=track,status='awaiting_independent_agent')


def response_contract(case,response):
    disposition=response.get('disposition')
    report=dict(disposition=disposition,expected_disposition_match=disposition==case['expected_disposition'],
                normalization_pass=False,rules=[],requirements_pass=False)
    if disposition not in DISPOSITIONS:raise SpecError('Invalid response disposition')
    if disposition!='design':
        report['requirements_pass']=report['expected_disposition_match'] and bool(str(response.get('reason','')).strip())
        return report,None
    try:
        spec=normalize(response['spec']);report['normalization_pass']=True
    except (ValueError,KeyError,TypeError) as exc:
        report['error']=str(exc);return report,None
    for r in case.get('rules',[]):
        report['rules'].append(dict(path=r['path'],op=r['op'],expected=r.get('value'),
                                   actual=get(spec,r['path']),passed=check_rule(spec,r)))
    report['requirements_pass']=report['expected_disposition_match'] and all(r['passed'] for r in report['rules'])
    return report,spec


def evaluate(suite_path,seal_path,case_id,response_path,receipt_path=None):
    suite,commit=sealed_suite(suite_path,seal_path);case=case_by_id(suite,case_id)
    response=read(response_path);req,spec=response_contract(case,response)
    report=dict(schema_version=1,suite_id=suite['suite_id'],suite_sha256=commit['suite_sha256'],case_id=case_id,
                tier=case['tier'],split=case['split'],track='unregistered',requirements=req,
                model_pass=False,solve_pass=False,sampled_performance_pass=False,independent_verification_pass=False,
                budget_pass=None,full_success=False,blind_eligible=False,
                provenance='independent grader recomputes raw evidence; no agent self-reported acceptance is trusted')
    staged=None
    if receipt_path:
        receipt=read(receipt_path);staged=Path(receipt_path).resolve().parent
        if (receipt.get('case_sha256')!=commit['cases'][case_id] or receipt.get('suite_sha256')!=commit['suite_sha256']):
            raise SpecError('Staging receipt is for another frozen task')
        if fingerprint(read(staged/'task.json'))!=receipt.get('task_sha256'):
            raise SpecError('Public staged task changed')
        report['track']=receipt['track']
        # This is an attestation, not a claim of enforced sandbox isolation.
        session=receipt.get('design_session',{})
        report['blind_eligible']=bool(case['split']=='holdout' and session.get('independent') is True
                                     and session.get('session_id') and case_id not in session.get('disclosed_case_ids',[]))
    if case['tier']=='fast':
        report['full_success']=req['requirements_pass'];return report
    if not req['requirements_pass'] or spec is None:return report
    campaign_path=response.get('campaign_directory');run_path=response.get('run_directory')
    campaign=None
    if campaign_path:
        cp=Path(campaign_path).resolve()
        campaign=read(cp/'campaign_state.json');cfg=read(cp/'campaign_config.json')
        if campaign.get('config_sha256')!=fingerprint(cfg):raise SpecError('Campaign config changed')
        if normalize(cfg['spec'])!=spec:raise SpecError('Campaign request differs from scored response')
        if campaign.get('status')!='complete':
            report['campaign_terminal_status']=campaign.get('status')
        run_path=campaign.get('final_reference') or (campaign.get('incumbent') or {}).get('run')
        jobs=campaign['jobs'];report['used_solves']=len(jobs)
        directories=[str(Path(j['directory']).resolve()) for j in jobs]
        if len(set(directories))!=len(directories):raise SpecError('Repeated run directory in budget ledger')
        native_dirs={str(p.parent.resolve()) for p in cp.glob('run_*/manifest.json')}
        if not native_dirs.issubset(set(directories)):raise SpecError('Native run missing from budget ledger')
        for j in jobs:
            jp=Path(j['directory']).resolve()
            try:jp.relative_to(cp)
            except ValueError:raise SpecError('Campaign job lies outside its own directory')
            if j['timeout_seconds']>case['budget']['per_solve_seconds']:
                raise SpecError('Per-run timeout exceeds frozen task budget')
            request=read(j['requested_spec'])
            if fingerprint(request)!=j['spec_sha256']:raise SpecError('Scheduled request changed')
            if (jp/'manifest.json').exists():
                native=read(jp/'manifest.json')
                if native.get('spec_sha256'):
                    actual_hash=hashlib.sha256((jp/'design_spec.json').read_bytes()).hexdigest()
                    if actual_hash!=native['spec_sha256']:raise SpecError('Native request hash mismatch')
        last=max([j.get('finished_epoch',j['started_epoch']) for j in jobs],default=campaign['created_epoch'])
        report['elapsed_seconds']=last-campaign['created_epoch']
        budget=case['budget']
        report['budget_pass']=(len(jobs)<=budget['max_solves'] and report['elapsed_seconds']<=budget['total_seconds']
                               and cfg['budget']['total_seconds']<=budget['total_seconds']
                               and cfg['budget']['max_solves']<=budget['max_solves']
                               and cfg['budget']['per_solve_seconds']<=budget['per_solve_seconds'])
    if not run_path:return report
    directory=Path(run_path).resolve()
    if staged:
        try:directory.relative_to(staged)
        except ValueError:raise SpecError('Blind solve must originate in its staged directory, not an old reference')
    try:
        evidence=assess(directory);actual_spec=evidence['spec'];actual_req,_=response_contract(case,dict(disposition='design',spec=actual_spec))
        if not actual_req['requirements_pass']:raise SpecError('Solved geometry/spec fails independent requested contract')
        if actual_spec['targets']!=spec['targets']:raise SpecError('Solved run changed requested performance targets')
        report.update(model_pass=True,solve_pass=True,sampled_performance_pass=evidence['sampled_pass'],
                      evaluated_run=str(directory),run_id=evidence['run_id'],constraints=evidence['constraints'])
        if campaign and campaign.get('final_reference')==str(directory):
            results={}
            for stage_name in ('mesh','air'):
                data=campaign.get('verification',{}).get(stage_name,{})
                if not data.get('check_run'):continue
                comp=compare(directory,data['check_run'],**NUMERICAL_LIMITS)
                allowed={'surface_mesh_mm','port_mesh_mm'} if stage_name=='mesh' else {'air_margin_lambda'}
                results[stage_name]=comp['status']=='passed' and not (set(comp['simulation_changes'])-allowed)
            report['independent_verification_pass']=results.get('mesh') is True and results.get('air') is True
    except (OSError,ValueError,KeyError,RuntimeError,TypeError) as exc:
        report['evidence_error']=str(exc)
    report['full_success']=(req['requirements_pass'] and report.get('campaign_terminal_status','complete')=='complete'
                            and report['model_pass'] and report['solve_pass']
                            and report['sampled_performance_pass'] and report['independent_verification_pass']
                            and report['budget_pass'] is True)
    return report


def summarize_reports(paths):
    reports=[read(p) for p in paths];groups={}
    seen=set()
    for r in reports:
        key=(r['suite_sha256'],r['case_id'],r['track'])
        if key in seen:raise SpecError('Duplicate case/track would inflate success rates')
        seen.add(key)
        label=r['track']+'/'+r['tier']+('/blind' if r['blind_eligible'] else '/development_or_unattested')
        groups.setdefault(label,[]).append(r)
    result={}
    for label,rs in groups.items():
        solve=[r for r in rs if r['tier']=='solve'];times=[r['elapsed_seconds'] for r in solve if 'elapsed_seconds' in r]
        result[label]=dict(case_count=len(rs),requirements_pass_count=sum(r['requirements']['requirements_pass'] for r in rs),
            full_success_count=sum(r['full_success'] for r in rs),full_success_rate=sum(r['full_success'] for r in rs)/len(rs),
            sampled_pass_count=sum(r['sampled_performance_pass'] for r in solve),
            verified_pass_count=sum(r['independent_verification_pass'] for r in solve),
            median_elapsed_seconds=statistics.median(times) if times else None,
            total_solves=sum(r.get('used_solves',0) for r in solve))
    return dict(groups=result,note='No blind-eligible observations means no measured blind success rate. Fast contract scores are separate from electromagnetic design success.')


def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='action',required=True)
    sealp=sub.add_parser('seal');sealp.add_argument('--suite',required=True);sealp.add_argument('--output',required=True)
    stagep=sub.add_parser('stage');grade=sub.add_parser('grade')
    for s in (stagep,grade):
        s.add_argument('--suite',required=True);s.add_argument('--seal',required=True);s.add_argument('--case',required=True)
    stagep.add_argument('--skill-root',required=True);stagep.add_argument('--output',required=True)
    stagep.add_argument('--track',choices=('baseline','candidate'),default='candidate')
    grade.add_argument('--response',required=True);grade.add_argument('--receipt');grade.add_argument('--output',required=True)
    summary=sub.add_parser('summarize');summary.add_argument('reports',nargs='+');summary.add_argument('--output',required=True)
    a=p.parse_args()
    try:
        if a.action=='seal':result=seal(a.suite,a.output)
        elif a.action=='stage':result=stage(a.suite,a.seal,a.case,a.skill_root,a.output,a.track)
        elif a.action=='grade':
            if Path(a.output).exists():raise SpecError('Preserve existing grade; use a new output')
            result=evaluate(a.suite,a.seal,a.case,a.response,a.receipt);write(a.output,result)
        else:result=summarize_reports(a.reports);write(a.output,result)
        print(json.dumps(result,ensure_ascii=True,indent=2,allow_nan=False))
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as exc:p.exit(2,str(exc)+'\n')


if __name__=='__main__':main()
