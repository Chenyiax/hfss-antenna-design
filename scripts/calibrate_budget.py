#!/usr/bin/env python
"""Measured durations; timeouts are censored lower bounds, never fast successes."""
import argparse
import datetime
import json
import math
from pathlib import Path
import statistics
from campaign import read,write

def calibrate(directories):
    groups={};errors=[]
    for directory in directories:
        root=Path(directory)
        try:
            spec=read(root/'design_spec.json');m=read(root/'manifest.json')
            start=datetime.datetime.fromisoformat(m['started_utc']);end=datetime.datetime.fromisoformat(m['finished_utc'])
            seconds=(end-start).total_seconds()
            if not math.isfinite(seconds) or seconds<=0:raise ValueError('Invalid timestamps')
            stage='screen' if spec['simulation'].get('screening_only') else 'full'
            key=spec['topology']+'/'+stage
            g=groups.setdefault(key,dict(completed=[],timeout_lower_bounds=[],other_failures=[]))
            r=dict(run=str(root.resolve()),seconds=seconds,run_id=m.get('run_id'),
                   mesh={k:spec['simulation'].get(k) for k in ('surface_mesh_mm','port_mesh_mm')})
            if m.get('status')=='completed' and m.get('aedt_return_code')==0:g['completed'].append(r)
            elif 'timed out' in m.get('error','').lower():g['timeout_lower_bounds'].append(r)
            else:g['other_failures'].append(r)
        except (OSError,ValueError,KeyError,TypeError) as exc:errors.append(dict(run=str(root),error=str(exc)))
    for g in groups.values():
        durations=[r['seconds'] for r in g['completed']]
        g['completed_count']=len(durations);g['median_seconds']=statistics.median(durations) if durations else None
        g['initial_stage_cap_seconds']=math.ceil(max(durations)*1.3) if durations else None
        g['qualification']='Heuristic 30% over observed completed maximum; not a guarantee. Hardware/mesh/sweep differ; timeouts are lower bounds.'
    return dict(groups=groups,errors=errors)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('directories',nargs='+');p.add_argument('--output',required=True);a=p.parse_args()
    if Path(a.output).exists():p.error('Preserve existing calibration')
    result=calibrate(a.directories);write(a.output,result);print(json.dumps(result,ensure_ascii=True,indent=2))

if __name__=='__main__':main()
