#!/usr/bin/env python
"""Run fast contract cases in a fresh local Codex session, then grade independently.

Logical separation only: the OS sandbox may permit reads outside the staged directory.
Raw agent logs and the independent-session attestation are retained for review.
No HFSS runs are allowed in this fast runner.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import uuid
import json as jsonlib

from benchmark import sealed_suite, case_by_id, stage, evaluate, summarize_reports
from campaign import read, write, positive
from specification import SpecError


def run_fast(suite_path,seal_path,case_ids,skill_root,output,track,timeout,agent_exe=None):
    positive(timeout,'agent-timeout',True)
    suite,_=sealed_suite(suite_path,seal_path)
    cases=[case_by_id(suite,k) for k in case_ids]
    if len(set(case_ids))!=len(case_ids) or any(c['tier']!='fast' for c in cases):
        raise SpecError('Use unique fast-tier cases only; this runner cannot launch AEDT')
    exe=agent_exe or shutil.which('codex')
    if not exe or not Path(exe).is_file():raise SpecError('Codex CLI not found; use --agent-exe')
    root=Path(output).resolve()
    if root.exists() and any(root.iterdir()):raise SpecError('Use a new runner output directory')
    root.mkdir(parents=True,exist_ok=True)
    tasks=[]
    for c in cases:
        dest=root/c['id'];stage(suite_path,seal_path,c['id'],skill_root,dest,track)
        tasks.append(read(dest/'task.json'))
    # One common copy avoids asking the independent agent to read identical skill copies.
    shutil.copytree(root/case_ids[0]/'hfss-antenna-design',root/'hfss-antenna-design')
    write(root/'batch_tasks.json',dict(tasks=tasks))
    (root/'AGENTS.md').write_text(
        '# Independent fast benchmark\n\nRead local hfss-antenna-design/SKILL.md and batch_tasks.json. '
        'Do not read parent/original workspace, grading rules, other runs or expected responses. '
        'No AEDT, solver or external tools. Reason from the supplied user requests and local skill. '
        'Produce only JSON. This run assesses requirement extraction and disposition, not EM performance.\n',encoding='utf-8')
    prompt=('Read AGENTS.md, the local hfss-antenna-design/SKILL.md and batch_tasks.json. '
        'Independently answer every task. Do not run HFSS or read outside this working directory. '
        'For design dispositions, return a valid JSON antenna specification faithful to ALL prompt requirements; '
        'read local design-contract/stacked-cp references when needed. You may execute local normalize() '
        'to check your proposed specs but no benchmark/evaluator scripts. '
        'For unsupported, clarification_needed or conflicting_requirements, give a concrete reason. '
        'Final response must be one JSON object without Markdown: '
        '{"cases":[{"case_id":"...","response":{"disposition":"design", "spec":{...},"reason":"..."}}, ...]}. '
        'Do not change skill files and do not claim actual EM verification.')
    cmd=[str(exe),'exec','--ephemeral','--skip-git-repo-check','--sandbox','workspace-write',
         '--cd',str(root),'--json','--color','never','--output-last-message',str(root/'agent_final.json'),'-']
    started=time.time();session_id='local-exec-'+uuid.uuid4().hex
    write(root/'runner.json',dict(status='starting',track=track,cases=case_ids,timeout_seconds=timeout,
                                 started_epoch=started,session_id=session_id,command=cmd,
                                 isolation='Instruction-based logical isolation; no claim of adversarial filesystem isolation.'))
    artifact_ready=False
    with (root/'agent_events.jsonl').open('wb') as log:
        proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT,cwd=str(root),
                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        proc.stdin.write(prompt.encode('utf-8'));proc.stdin.close()
        last=0;timed_out=False
        while proc.poll() is None:
            elapsed=time.time()-started
            if elapsed>=timeout:
                # Only this spawned CLI process is terminated; no broad process-name kills.
                proc.terminate()
                try:proc.wait(15)
                except subprocess.TimeoutExpired:proc.kill();proc.wait(15)
                timed_out=True;break
            response_file=root/'response.json'
            if response_file.is_file():
                try:
                    candidate=read(response_file)
                    artifact_ready=(isinstance(candidate.get('cases'),list)
                                   and {x.get('case_id') for x in candidate['cases']}==set(case_ids)
                                   and len(candidate['cases'])==len(case_ids)
                                   and all(isinstance(x.get('response'),dict) for x in candidate['cases']))
                except (OSError,ValueError,AttributeError,TypeError):
                    artifact_ready=False
                if artifact_ready:
                    # The complete answer is durable; stop this exact CLI if it is hung after writing it.
                    proc.terminate()
                    try:proc.wait(15)
                    except subprocess.TimeoutExpired:proc.kill();proc.wait(15)
                    break
            if time.monotonic()-last>=30:
                print(json.dumps(dict(event='agent_heartbeat',track=track,elapsed_seconds=round(elapsed))),flush=True)
                last=time.monotonic()
            time.sleep(1)
    result=dict(status='timed_out' if timed_out else 'artifact_ready_cli_stopped' if artifact_ready else 'agent_finished',returncode=proc.returncode,
                track=track,cases=case_ids,session_id=session_id,elapsed_seconds=time.time()-started,
                isolation='Logical directory separation, not enforced read isolation')
    write(root/'runner_result.json',result)
    final_artifact=root/'agent_final.json'
    artifact=final_artifact if final_artifact.is_file() and final_artifact.stat().st_size else root/'response.json'
    if proc.returncode!=0 and not ((timed_out or artifact_ready) and artifact.exists() and artifact.stat().st_size):
        return result
    if not artifact.exists() or artifact.stat().st_size==0:
        return result
    answers=read(artifact)
    entries=answers.get('cases',[])
    if len(entries)!=len(case_ids) or {x.get('case_id') for x in entries}!=set(case_ids):
        raise SpecError('Agent did not submit exactly one response for every requested case')
    grades=[]
    for entry in entries:
        dest=root/entry['case_id'];write(dest/'response.json',entry['response'])
        receipt=read(dest/'stage_receipt.json')
        receipt['design_session']=dict(independent=True,session_id=session_id,disclosed_case_ids=[],
                                       evidence=str(root/'agent_events.jsonl'),
                                       attestation='Fresh ephemeral invocation; grader rubric was not passed. No automated proof of absence of external reads.')
        write(dest/'stage_receipt.json',receipt)
        report=evaluate(suite_path,seal_path,entry['case_id'],dest/'response.json',dest/'stage_receipt.json')
        report['agent_batch_elapsed_seconds']=result['elapsed_seconds']
        grade=dest/'grade.json';write(grade,report);grades.append(grade)
    summary=summarize_reports(grades);write(root/'summary.json',summary)
    result.update(status='graded_after_cli_timeout_artifact' if timed_out else
                  'graded_after_artifact_cli_stop' if artifact_ready else 'graded',
                  response_artifact=str(artifact),summary=summary)
    write(root/'runner_result.json',result)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--suite',required=True);p.add_argument('--seal',required=True)
    p.add_argument('--cases',nargs='+',required=True);p.add_argument('--skill-root',required=True)
    p.add_argument('--track',choices=('baseline','candidate'),required=True);p.add_argument('--output',required=True)
    p.add_argument('--agent-timeout',type=int,default=600);p.add_argument('--agent-exe')
    a=p.parse_args()
    try:
        result=run_fast(a.suite,a.seal,a.cases,a.skill_root,a.output,a.track,a.agent_timeout,a.agent_exe)
        print(json.dumps(result,ensure_ascii=True,indent=2))
        return 0 if result['status'].startswith('graded') else 1
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as exc:p.exit(2,str(exc)+'\n')


if __name__=='__main__':raise SystemExit(main())
