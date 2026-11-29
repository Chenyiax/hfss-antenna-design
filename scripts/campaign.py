#!/usr/bin/env python
"""Bounded, resumable local HFSS search. No prediction is acceptance evidence."""
import argparse
import contextlib
import copy
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

from specification import normalize, SpecError
from results import analyze, read_csv, frequency_column, numeric_rows, interpolate
from run_evidence import check_evidence
from verify_numerics import compare

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent.parent
NUMERICAL_LIMITS = dict(gamma_limit=.02, gain_limit_db=.2, edge_limit_db=.5, ar_limit_db=.2)
TERMINAL = {'complete', 'budget_exhausted', 'stalled', 'capability_gap', 'environment_blocked',
            'targets_not_met', 'verification_failed', 'per_run_budget_exhausted', 'evidence_invalid'}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write(path, data):
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    os.replace(str(tmp), str(path))


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                    allow_nan=False).encode('utf-8')).hexdigest()


def positive(value, label, integer=False):
    if (type(value) not in (int, float) or not math.isfinite(value) or value <= 0
            or (integer and type(value) is not int)):
        raise SpecError(label + ' must be finite and positive' + (' integer' if integer else ''))
    return value


def descendant(path, parent):
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


def process_alive(pid):
    if type(pid) is not int or pid <= 0:
        return False
    if os.name == 'nt':
        result = subprocess.run(['powershell', '-NoProfile', '-Command',
                                 'if (Get-Process -Id %d -ErrorAction SilentlyContinue) {exit 0} else {exit 1}' % pid],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return result.returncode == 0
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


@contextlib.contextmanager
def lock(root):
    path = Path(root) / 'controller.lock'
    if path.exists():
        old = read(path)
        if process_alive(old.get('pid')):
            raise SpecError('Campaign controller is already active: ' + str(old))
        # Only remove this campaign's verified dead controller lock.
        path.unlink()
    with path.open('x', encoding='utf-8') as f:
        json.dump({'pid': os.getpid(), 'started_epoch': time.time()}, f)
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def contract(spec):
    """Freeze every user contract and solver choice except scheduled mesh/air/screen settings."""
    fixed = {k: v for k, v in spec.items()
             if k not in ('name', 'dimensions_mm', 'simulation', 'assumptions')}
    sim = copy.deepcopy(spec['simulation'])
    for key in ('surface_mesh_mm', 'port_mesh_mm', 'air_margin_lambda', 'screening_only'):
        sim.pop(key, None)
    fixed['simulation'] = sim
    return fixed


def validate_config(raw):
    c = copy.deepcopy(raw)
    allowed = {'schema_version', 'spec', 'budget', 'parameters', 'verification', 'purpose'}
    if set(c) - allowed or c.get('schema_version') != 1:
        raise SpecError('Invalid campaign schema or unknown fields')
    spec = normalize(c['spec'])
    if spec['topology'] not in ('patch', 'aperture_patch', 'stacked_cp'):
        raise SpecError('Budget search currently supports patch/aperture_patch/stacked_cp only')
    sim = spec['simulation']
    if sim.get('screening_only') or sim.get('screening_center_only') or spec.get('diagnostic_two_port'):
        raise SpecError('Base specification must be a final single-port model')
    if 'verification_band_ghz' not in sim or sim.get('min_converged_passes', 1) < 2:
        raise SpecError('Final spec requires discrete verification band and two consecutive passes')
    if not all(k in sim for k in ('surface_mesh_mm', 'port_mesh_mm')):
        raise SpecError('Explicit surface and port mesh constraints required')
    b = c['budget']
    required = {'total_seconds', 'max_solves', 'per_solve_seconds', 'screen_seconds',
                'final_seconds', 'verification_seconds', 'reserve_solves',
                'stagnation_candidates', 'min_improvement'}
    if set(b) != required:
        raise SpecError('Budget fields must be exactly: ' + ', '.join(sorted(required)))
    for k, v in b.items():
        positive(v, k, k in ('max_solves', 'reserve_solves', 'stagnation_candidates'))
    if b['reserve_solves'] < 3 or b['max_solves'] <= b['reserve_solves']:
        raise SpecError('Reserve at least final + mesh + air solves and one search solve')
    reserve = b['final_seconds'] + 2*b['verification_seconds']
    if b['total_seconds'] < reserve + b['screen_seconds']:
        raise SpecError('Total time cannot cover one screen plus reserved final/mesh/air')
    if b['per_solve_seconds'] < max(b[k] for k in ('screen_seconds', 'final_seconds', 'verification_seconds')):
        raise SpecError('Per-solve cap must cover each declared stage estimate')
    v = c['verification']
    if set(v) != {'mesh_factor', 'air_increment_lambda'}:
        raise SpecError('Unknown verification fields')
    if not .2 <= positive(v['mesh_factor'], 'mesh_factor') < 1:
        raise SpecError('mesh_factor must refine mesh, in [0.2,1)')
    positive(v['air_increment_lambda'], 'air_increment_lambda')
    normalize(dict(spec, simulation=dict(sim, air_margin_lambda=sim['air_margin_lambda']+v['air_increment_lambda'])))
    params = c['parameters']
    if not isinstance(params, list) or not params:
        raise SpecError('At least one explicit bounded parameter is required')
    seen = set()
    unsafe = {'board_width', 'board_length', 'feed_width', 'feed_sub_h', 'patch_sub_h',
              'support_side', 'support_offset'}
    for p in params:
        if set(p) != {'name', 'min_mm', 'max_mm', 'step_mm', 'min_step_mm'}:
            raise SpecError('Unknown parameter fields')
        k = p['name']
        if k in seen or k not in spec['dimensions_mm'] or k in unsafe:
            raise SpecError('Use unique supported tuning dimensions, excluding stack/port/envelope: ' + str(k))
        seen.add(k)
        for field in ('min_mm', 'max_mm', 'step_mm', 'min_step_mm'):
            positive(p[field], k + '.' + field)
        if not p['min_mm'] <= spec['dimensions_mm'][k] <= p['max_mm']:
            raise SpecError('Initial value lies outside parameter bounds: ' + k)
        if not p['min_step_mm'] <= p['step_mm'] <= p['max_mm']-p['min_mm']:
            raise SpecError('Invalid bounded parameter step: ' + k)
    c['spec'] = spec
    return c


def initialize(config_path, root):
    cfg = validate_config(read(config_path))
    root = Path(root).resolve()
    if not descendant(root, WORKSPACE/'outputs'):
        raise SpecError('New campaigns must live under workspace outputs/')
    if root.exists() and any(root.iterdir()):
        raise SpecError('Use a new empty campaign directory')
    root.mkdir(parents=True, exist_ok=True)
    write(root/'campaign_config.json', cfg)
    state = dict(schema_version=1, created_epoch=time.time(), status='ready',
                 config_sha256=fingerprint(cfg), contract_sha256=fingerprint(contract(cfg['spec'])),
                 jobs=[], events=[], incumbent=None, final_reference=None, verification={},
                 search=dict(center_spec=cfg['spec'], step_scale=1., cursor=0,
                             sweep_improved=False, candidates_without_improvement=0, seen=[]))
    write(root/'campaign_state.json', state)
    return root


def remaining(cfg, state, now=None):
    return max(0., cfg['budget']['total_seconds']-((time.time() if now is None else now)-state['created_epoch']))


def admit(cfg, state, stage, now=None):
    b = cfg['budget']
    estimate = b['screen_seconds' if stage == 'screen' else
                 'final_seconds' if stage == 'final' else 'verification_seconds']
    jobs = state['jobs']
    slots = b['max_solves']-len(jobs)
    if stage == 'screen':
        reserve_time = b['final_seconds']+2*b['verification_seconds']
        if slots <= b['reserve_solves'] or remaining(cfg, state, now) < estimate+reserve_time:
            return False, 0, 'search_reserve_reached'
    elif stage == 'final':
        if slots < 3 or remaining(cfg, state, now) < b['final_seconds']+2*b['verification_seconds']:
            return False, 0, 'final_and_independent_verification_budget_insufficient'
    elif slots < 1 or remaining(cfg, state, now) < estimate:
        return False, 0, 'verification_budget_insufficient'
    timeout = min(b['per_solve_seconds'], estimate, math.floor(remaining(cfg, state, now)))
    if timeout < 10:
        return False, 0, 'insufficient_time'
    return True, int(timeout), 'admitted'


def performance_rows(spec, metrics):
    """Hard-constraint residuals never compensate for a different failed requirement."""
    t = spec['targets']; rows = []
    def add(name, actual, limit, upper, passed, scale):
        missing = actual is None or type(actual) not in (int, float) or not math.isfinite(actual)
        residual = None if missing else max(0., (actual-limit if upper else limit-actual)/scale)
        rows.append(dict(name=name, actual=None if missing else actual, limit=limit,
                         passed=passed is True and not missing, missing=missing, residual=residual))
    mapping = {
        's11_db': ('s11_at_target_db', 's11_at_target_pass', True, 3.),
        'vswr_db_max': ('vswr_db_at_target', 'vswr_db_target_pass', True, 1.),
        'vswr_max': ('vswr_linear_at_target', 'vswr_target_pass', True, .1),
        'gain_dbi': ('peak_sampled_realized_gain_dbi', 'gain_target_pass', False, 1.),
        'broadside_gain_dbi': ('broadside_realized_gain_dbi', 'broadside_gain_target_pass', False, 1.),
        'front_to_back_db': ('broadside_front_to_back_db', 'front_to_back_target_pass', False, 3.),
        'cross_pol_isolation_db': ('cross_pol_isolation_db', 'cross_pol_target_pass', False, 3.)}
    for key, (metric, flag, upper, scale) in mapping.items():
        if key in t:
            add(key, metrics.get(metric), t[key], upper, metrics.get(flag), scale)
    if 'match_band_ghz' in t:
        actual = metrics.get('match_band_sampled_worst_s11_db')
        ok = (actual is not None and actual <= t['match_band_s11_db']
              and metrics.get('match_band_pass') is True)
        add('match_band_s11_db', actual, t['match_band_s11_db'], True, ok, 3.)
    cp = metrics.get('circular_polarization', {})
    samples = sum((cp.get(k, []) for k in ('target', 'band', 'dense')), [])
    centers = [x for x in samples if abs(x['frequency_ghz']-spec['frequency_ghz']) < 1e-9]
    cp_map = {'rhcp_gain_dbi': ('rhcp', False, 1.), 'axial_ratio_db_max': ('axial_db', True, .5),
              'radiation_efficiency_min': ('rad_eff', False, .05),
              'front_to_back_db': ('front_to_back_db', False, 3.)}
    for key, (field, upper, scale) in cp_map.items():
        for prefix, data in (('', centers), ('band_', samples)):
            full = prefix+key
            if full not in t or spec['topology'] != 'stacked_cp':
                continue
            values = [x.get(field) for x in data]
            val = (max(values) if upper else min(values)) if values and all(v is not None for v in values) else None
            ok = bool(data) and all(x.get(full+'_pass') is True for x in data)
            add(full, val, t[full], upper, ok, scale)
    if 'band_vswr_db_max' in t:
        val = metrics.get('band_vswr_db_sampled_max')
        add('band_vswr_db_max', val, t['band_vswr_db_max'], True, metrics.get('band_vswr_db_pass'), 1.)
    return rows


def assess(directory):
    root = Path(directory).resolve(); spec = normalize(read(root/'design_spec.json'))
    state = read(root/'aedt_status.json'); man = read(root/'manifest.json')
    if not check_evidence(root).get('identity_verified'):
        raise SpecError('Unsealed or unidentified evidence cannot drive search')
    if (man.get('status') != 'completed' or man.get('aedt_return_code') != 0
            or state.get('status') != 'completed' or not state.get('solved')
            or not state.get('validation_passed') or not state.get('port_geometry_verified')):
        raise SpecError('Completed physical model, native exit and actual solve required')
    project = root/(spec['name']+'.aedt')
    if not project.is_file() or not project.stat().st_size or not project.with_suffix('.aedtresults').is_dir():
        raise SpecError('Native project and solved-data directory required')
    metrics = analyze(spec, root)
    if 'match_band_ghz' in spec['targets'] and (root/'s11.csv').exists():
        csv = read_csv(root/'s11.csv');fi,scale=frequency_column(csv)
        if len(csv[0])!=2:raise SpecError('Expected one S11 sweep quantity')
        points=sorted((f*scale,y) for f,y in numeric_rows(csv,fi,[1-fi],strict=True))
        lo,hi=spec['targets']['match_band_ghz']
        values=[y for f,y in points if lo<=f<=hi]
        edges=[interpolate(points,f) for f in (lo,hi)]
        if values and all(y is not None for y in edges):
            metrics['match_band_sampled_worst_s11_db']=max(values+edges)
    if metrics.get('convergence') != 'converged':
        raise SpecError('Unconverged data is not tuning evidence')
    if spec['topology'] == 'stacked_cp':
        from stacked_cp_runtime import aperture_feed_intersections, hybrid_input_clearance
        edges = state.get('feed_edges_mm', {})
        intersections = aperture_feed_intersections(spec, edges)
        if (not state.get('physical_geometry_verified') or
                not all(intersections[k]['full_rectangle']['verified'] for k in ('SlotX', 'SlotY')) or
                (spec.get('feed_network') == 'branchline' and not hybrid_input_clearance(spec, edges)['verified'])):
            raise SpecError('Native CP physical geometry failed offline review')
    constraints = performance_rows(spec, metrics)
    missing = sum(x['missing'] for x in constraints)
    failed = sum(not x['passed'] for x in constraints)
    deficits = [x['residual'] if x['residual'] is not None else 1000. for x in constraints]
    rank = [missing, failed, max(deficits, default=0.), sum(deficits)]
    return dict(run=str(root), run_id=man['run_id'], constraints=constraints, rank=rank,
                sampled_pass=metrics.get('acceptance') == 'passed_sampled_model',
                screen_targets_pass=bool(constraints) and failed == 0 and metrics.get('sampled_targets')=='pass'
                    and metrics.get('cp_targets_pass',True) is True,
                acceptance=metrics.get('acceptance'), spec=spec)


def better(candidate, incumbent, minimum):
    if incumbent is None:
        return True
    a, b = candidate['rank'], incumbent['rank']
    return (a[:2] < b[:2] or (a[:2] == b[:2] and
            (a[2] < b[2]-minimum or (a[2] <= b[2] and a[3] < b[3]-minimum))))


def next_probe(cfg, state):
    search = state['search']; center = search['center_spec']; params = cfg['parameters']
    if not state['jobs']:
        return copy.deepcopy(center), 'initial synthesized design'
    for _ in range(len(params)*20):
        idx = search['cursor']; search['cursor'] += 1
        if idx and idx % (2*len(params)) == 0:
            if not search['sweep_improved']:
                search['step_scale'] *= .5
            search['sweep_improved'] = False
        p = params[(idx//2) % len(params)]; sign = 1 if idx % 2 == 0 else -1
        step = p['step_mm']*search['step_scale']
        if all(x['step_mm']*search['step_scale'] < x['min_step_mm'] for x in params):
            return None, 'all parameter steps below declared minimum'
        if step < p['min_step_mm']:
            continue
        proposed = copy.deepcopy(center); k = p['name']
        proposed['dimensions_mm'][k] += sign*step
        if not p['min_mm'] <= proposed['dimensions_mm'][k] <= p['max_mm']:
            continue
        try:
            proposed = normalize(proposed)
        except SpecError:
            continue
        sig = fingerprint(proposed['dimensions_mm'])
        if sig in search['seen']:
            continue
        return proposed, '%s %+.6g mm; bounded coordinate search' % (k, sign*step)
    return None, 'no unused valid bounded proposal'


def event(root, state, kind, **data):
    state['events'].append(dict(epoch=time.time(), kind=kind, **data))
    write(Path(root)/'campaign_state.json', state)


def enforce_candidate(cfg, spec):
    if contract(spec) != contract(cfg['spec']):
        raise SpecError('Candidate changed fixed requirements/materials/topology')
    allowed = {p['name']: p for p in cfg['parameters']}
    for k, v in cfg['spec']['dimensions_mm'].items():
        actual = spec['dimensions_mm'][k]
        if k not in allowed and actual != v:
            raise SpecError('Candidate changed unapproved dimension: '+k)
        if k in allowed and not allowed[k]['min_mm'] <= actual <= allowed[k]['max_mm']:
            raise SpecError('Candidate outside bounds: '+k)


def job_result(root, cfg, state, job):
    try:
        result = assess(job['directory'])
        expected = normalize(read(Path(job['directory'])/'requested_spec.json'))
        if result['spec'] != expected:
            raise SpecError('Native evidence does not match this scheduled request')
        enforce_candidate(cfg, result['spec'])
        job['result'] = result
        job['status'] = 'completed'
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        job.update(status='failed', error=str(exc))
        try:
            native_error = read(Path(job['directory'])/'manifest.json').get('error','')
        except (OSError,ValueError):
            native_error = ''
        job['failure_class'] = ('per_run_budget_exhausted' if 'timed out' in native_error.lower() else
                                'evidence_invalid' if 'evidence' in str(exc).lower() or 'converg' in str(exc).lower() else
                                'environment_blocked')
        job['native_error'] = native_error
    job['finished_epoch'] = time.time()
    if job['stage'] == 'screen' and job.get('result'):
        r = job['result']
        if better(r, state['incumbent'], cfg['budget']['min_improvement']):
            state['incumbent'] = r
            state['search'].update(center_spec=r['spec'], sweep_improved=True, candidates_without_improvement=0)
        else:
            state['search']['candidates_without_improvement'] += 1
    elif job['stage'] == 'screen':
        state['search']['candidates_without_improvement'] += 1
    if job['stage'] == 'final' and job.get('result', {}).get('sampled_pass'):
        state['final_reference'] = job['result']['run']
    event(root, state, 'job_finished', number=job['number'], status=job['status'])


def launch(root, cfg, state, spec, stage, reason, aedt_exe):
    admitted, timeout, why = admit(cfg, state, stage)
    if not admitted:
        event(root, state, 'budget_refused', stage=stage, reason=why)
        return None
    enforce_candidate(cfg, spec)
    number = len(state['jobs'])+1
    spec = copy.deepcopy(spec); spec['name'] = 'Campaign%03d%s' % (number, stage.title())
    if stage == 'screen':
        spec['simulation']['screening_only'] = True
        if spec['topology'] == 'stacked_cp':
            spec['simulation']['screening_center_only'] = False
        state['search']['seen'].append(fingerprint(spec['dimensions_mm']))
    spec = normalize(spec)
    request = Path(root)/('request_%03d.json' % number); write(request, spec)
    directory = Path(root)/('run_%03d_%s' % (number, stage))
    job = dict(number=number, stage=stage, reason=reason, directory=str(directory),
               requested_spec=str(request), timeout_seconds=timeout, status='starting',
               started_epoch=time.time(), spec_sha256=fingerprint(spec))
    state['jobs'].append(job); state['status']='running'
    event(root, state, 'job_reserved', number=number, reason=reason, timeout_seconds=timeout)
    cmd = [sys.executable, '-X', 'utf8', str(HERE/'antenna.py'), 'build', '--spec', str(request),
           '--solve', '--timeout', str(timeout), '--output', str(directory), '--aedt-exe', str(aedt_exe)]
    print(json.dumps(dict(event='launch', number=number, stage=stage, reason=reason,
                         remaining_seconds=round(remaining(cfg,state)), timeout=timeout)), flush=True)
    try:
        with (Path(root)/('launcher_%03d.log'%number)).open('wb') as log:
            proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW',0))
            job.update(status='running', launcher_pid=proc.pid)
            event(root,state,'job_started',number=number,launcher_pid=proc.pid)
            last = 0
            while proc.poll() is None:
                if time.monotonic()-last >= 30:
                    from progress import snapshot
                    try:
                        progress = snapshot(directory) if directory.exists() else {'stage':'starting'}
                    except (OSError, ValueError, KeyError):
                        progress = {'stage':'starting_or_exporting'}
                    write(Path(root)/'progress.json', dict(job=number,remaining_seconds=remaining(cfg,state),native=progress))
                    print(json.dumps(dict(event='heartbeat', job=number,
                                          remaining_seconds=round(remaining(cfg,state)), progress=progress),
                                     ensure_ascii=True),flush=True)
                    last=time.monotonic()
                time.sleep(1)
            job['returncode'] = proc.returncode
        # This separate request copy is not part of native sealed evidence.
        if directory.exists():
            write(directory/'requested_spec.json', spec)
        job_result(root,cfg,state,job)
    except OSError as exc:
        job.update(status='failed',error=str(exc),finished_epoch=time.time())
        event(root,state,'launcher_error',number=number,error=str(exc))
    return job


def reconcile(root,cfg,state):
    for j in state['jobs']:
        if j['status'] not in ('starting','running'):
            continue
        if process_alive(j.get('launcher_pid')):
            raise SpecError('Previous launcher remains active; do not start another: '+str(j.get('launcher_pid')))
        directory=Path(j['directory'])
        if directory.exists() and (directory/'aedt_status.json').is_file():
            native=read(directory/'aedt_status.json').get('native_pid')
            if process_alive(native):
                raise SpecError('Previous campaign launcher ended but its AEDT process remains active; '
                                'preserve the run and wait for that exact PID: '+str(native))
        if directory.exists():
            write(directory/'requested_spec.json',read(j['requested_spec']))
        job_result(root,cfg,state,j)


def summarize(root,cfg,state):
    full = state.get('status')=='complete'
    final = state.get('final_reference')
    best = final or (state.get('incumbent') or {}).get('run')
    report=dict(status=state['status'], full_acceptance=full, best_run=best,
                sampled_performance_pass=bool(final), used_solves=len(state['jobs']),
                elapsed_seconds=time.time()-state['created_epoch'], remaining_seconds=remaining(cfg,state),
                budget=cfg['budget'], verification=state['verification'],
                note='Budget exhaustion or local-search stagnation is not proof of infeasibility. Screening is not full-band acceptance.')
    write(Path(root)/'campaign_summary.json',report)
    (Path(root)/'summary.md').write_text('# 有预算天线设计任务\n\n'+
        '\n'.join('- %s: `%s`'%(k,v) for k,v in report.items() if k not in ('budget','verification'))+
        '\n\n原始请求、每次求解、失败和预算账本全部保留。完整通过必须包含同一参考工程的独立网格与空气域比较。\n',encoding='utf-8')
    return report


def run(root,aedt_exe,max_new_jobs=None):
    root=Path(root).resolve()
    with lock(root):
        cfg=validate_config(read(root/'campaign_config.json')); state=read(root/'campaign_state.json')
        if fingerprint(cfg)!=state['config_sha256'] or fingerprint(contract(cfg['spec']))!=state['contract_sha256']:
            raise SpecError('Frozen campaign configuration changed')
        reconcile(root,cfg,state)
        start_count=len(state['jobs'])
        if state['status'] in TERMINAL:
            return summarize(root,cfg,state)
        while True:
            if (root/'PAUSE').exists() or (max_new_jobs is not None and len(state['jobs'])-start_count>=max_new_jobs):
                state['status']='paused';break
            if remaining(cfg,state)<10:
                state['status']='budget_exhausted';break
            final=state.get('final_reference')
            if final:
                failed=False
                for stage in ('mesh','air'):
                    if stage in state['verification']:
                        if state['verification'][stage].get('status')!='passed': failed=True
                        continue
                    spec=copy.deepcopy(read(Path(final)/'design_spec.json'))
                    if stage=='mesh':
                        for k in ('surface_mesh_mm','port_mesh_mm'):
                            spec['simulation'][k]*=cfg['verification']['mesh_factor']
                    else:
                        spec['simulation']['air_margin_lambda']+=cfg['verification']['air_increment_lambda']
                    job=launch(root,cfg,state,spec,stage,'independent fixed-geometry '+stage+' verification',aedt_exe)
                    if job is None:
                        state['status']='budget_exhausted';break
                    try:
                        comparison=compare(final,job['directory'],**NUMERICAL_LIMITS)
                        # Mesh comparison and air comparison must isolate their variables.
                        changes=comparison['simulation_changes']
                        allowed={'surface_mesh_mm','port_mesh_mm'} if stage=='mesh' else {'air_margin_lambda'}
                        if set(changes)-allowed:raise SpecError('Verification changed unrelated settings')
                        write(root/(stage+'_verification.json'),comparison)
                        state['verification'][stage]=dict(status=comparison['status'],path=str(root/(stage+'_verification.json')),
                                                          check_run=job['directory'])
                    except (OSError,ValueError,KeyError,RuntimeError) as exc:
                        state['verification'][stage]=dict(status='failed',error=str(exc),check_run=job['directory'])
                    event(root,state,'verification_finished',stage=stage,result=state['verification'][stage])
                    if ((root/'PAUSE').exists() or
                            (max_new_jobs is not None and len(state['jobs'])-start_count>=max_new_jobs)):break
                if state['status']=='budget_exhausted':break
                if len(state['verification'])==2:
                    state['status']='complete' if all(x['status']=='passed' for x in state['verification'].values()) else 'verification_failed'
                    break
                continue
            incumbent=state['incumbent']
            incumbent_signature=(fingerprint(incumbent['spec']['dimensions_mm']) if incumbent else None)
            final_attempted=(state['search'].get('final_attempted_signature')==incumbent_signature)
            screen_stalled=(state['search']['candidates_without_improvement']>=cfg['budget']['stagnation_candidates'])
            search_affordable=admit(cfg,state,'screen')[0]
            # A full run cannot rescue a candidate whose exact center-frequency
            # hard constraints already failed during screening.
            wants_final=bool(incumbent and incumbent['screen_targets_pass'] and not final_attempted)
            if wants_final:
                spec=copy.deepcopy(state['incumbent']['spec']);spec['simulation']=copy.deepcopy(cfg['spec']['simulation'])
                job=launch(root,cfg,state,spec,'final','full sweep of best independently evaluated geometry',aedt_exe)
                if job is None:state['status']='budget_exhausted';break
                state['search']['final_attempted_signature']=incumbent_signature
                if not state.get('final_reference'):
                    if job.get('status')=='failed':
                        state['status']=job.get('failure_class','environment_blocked');break
                    if not admit(cfg,state,'screen')[0]:
                        state['status']='budget_exhausted';break
                    if state['search']['candidates_without_improvement']>=cfg['budget']['stagnation_candidates']:
                        state['status']='targets_not_met';break
                    state['status']='searching'
                continue
            if incumbent and screen_stalled and final_attempted:
                state['status']='targets_not_met';break
            if not search_affordable:
                state['status']='budget_exhausted';break
            spec,reason=next_probe(cfg,state)
            if spec is None:
                state['status']='stalled';break
            job=launch(root,cfg,state,spec,'screen',reason,aedt_exe)
            if job is None:state['status']='budget_exhausted';break
            if job['status']=='failed' and state['incumbent'] is None:
                state['status']=job.get('failure_class','environment_blocked');break
        event(root,state,'controller_stopped',status=state['status'])
        return summarize(root,cfg,state)


def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='action',required=True)
    init=sub.add_parser('init');init.add_argument('--config',required=True);init.add_argument('--output',required=True)
    execute=sub.add_parser('run');execute.add_argument('campaign');execute.add_argument('--aedt-exe',required=True)
    execute.add_argument('--max-new-jobs',type=int)
    status=sub.add_parser('status');status.add_argument('campaign')
    inspect=sub.add_parser('assess');inspect.add_argument('directory');inspect.add_argument('--output')
    a=p.parse_args()
    try:
        if a.action=='init':result={'campaign':str(initialize(a.config,a.output))}
        elif a.action=='run':
            if a.max_new_jobs is not None:positive(a.max_new_jobs,'max-new-jobs',True)
            if not Path(a.aedt_exe).is_file():raise SpecError('AEDT executable not found')
            result=run(a.campaign,a.aedt_exe,a.max_new_jobs)
        elif a.action=='assess':
            result=assess(a.directory)
            if a.output:write(a.output,result)
        else:
            root=Path(a.campaign);result=summarize(root,read(root/'campaign_config.json'),read(root/'campaign_state.json'))
        print(json.dumps(result,ensure_ascii=True,indent=2,allow_nan=False))
        return 0
    except (OSError,ValueError,KeyError,RuntimeError) as exc:
        p.exit(2,str(exc)+'\n')


if __name__=='__main__':main()
