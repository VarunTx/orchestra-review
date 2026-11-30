"""How much the headline from swe_rebench.py depends on its definitions.

The headline counts a failure as repeated when its cause (last error line, numbers and ids ignored) also appears in at
least one other repository. This script recomputes that share under stricter definitions:
  - a cause must appear in at least 2, 5, 10, 50 or 100 repositories;
  - generic code exceptions (SyntaxError, IndexError, ...) are left out, keeping tool and environment mistakes;
  - mistakes specific to OpenHands' own tools (view_range, its editor, its shell parser) are left out;
  - over failures with an identifiable cause, and over all failed calls;
and repeats the measurement out of sample: the repositories are split at random into halves; causes are learned from
one half and the failures counted in the other, so every counted failure is in a repository the causes were not
learned from. Five random splits, both directions, give the range.

  /tmp/arrow/bin/python research/sensitivity.py trajectories.parquet --out research/sensitivity.json
"""
import argparse
from collections import Counter,defaultdict
import json
from pathlib import Path
import random
import sys
import time

sys.path.insert(0,str(Path(__file__).parents[1]))
sys.path.insert(0,str(Path(__file__).parent))

from orchestra_review.detectors import signature
from orchestra_review.fixes import CODE_BUG,category,rule_fix
from swe_rebench import steps_of

THRESHOLDS=(2,5,10,50,100)
# Mistakes about OpenHands' own tool interface: they say nothing about Claude Code or Codex.
HARNESS={'view-range-out-of-file','edit-no-change','edit-not-unique','create-existing-file','find-exec-pipe'}
HARNESS_TEXT=('`view_range`','`old_str`','`new_str`','No replacement was performed','Invalid `path` parameter')


def harness_specific(key):
    return category(key) in HARNESS or any(t in key[1] for t in HARNESS_TEXT)


def code_bug(key):
    return CODE_BUG.match(key[1]) is not None


FILTERS={
    'all causes':lambda key:True,
    'excluding generic code exceptions':lambda key:not code_bug(key),
    'excluding OpenHands-specific tool mistakes':lambda key:not harness_specific(key),
    'excluding both':lambda key:not code_bug(key) and not harness_specific(key),
}


def heldout(by_sig,learn,test):
    """Per filter and threshold: failures in `test` repositories whose cause appears in at least k `learn`
    repositories, and all eligible failures in `test`."""
    out=defaultdict(lambda:[0,0])
    for key,repos in by_sig.items():
        seen=sum(1 for r in repos if r in learn)
        failures=sum(n for r,n in repos.items() if r in test)
        if not failures: continue
        for name,keep in FILTERS.items():
            if not keep(key): continue
            for k in THRESHOLDS:
                out[(name,k)][1]+=failures
                if seen>=k: out[(name,k)][0]+=failures
    return out


def main():
    parser=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('parquet');parser.add_argument('--out',required=True)
    parser.add_argument('--limit',type=int)
    args=parser.parse_args()
    import pyarrow.parquet as pq
    by_sig=defaultdict(Counter)  # cause -> repo -> failed calls
    failed_by_repo=Counter();runs_by_repo=Counter();run_keys=[]
    runs=0;started=time.time()
    for batch in pq.ParquetFile(args.parquet).iter_batches(batch_size=256,columns=['repo','trajectory']):
        for row in batch.to_pylist():
            if args.limit and runs>=args.limit: break
            runs+=1;repo=row['repo'];runs_by_repo[repo]+=1
            mine=set()
            for step in steps_of(row['trajectory'] or []):
                if step.ok is not False: continue
                failed_by_repo[repo]+=1
                key=signature(step)
                if key: by_sig[key][repo]+=1;mine.add(key)
            run_keys.append((repo,mine))
        if args.limit and runs>=args.limit: break
        print(f'{runs:,} runs, {time.time()-started:.0f}s',file=sys.stderr,flush=True)
    repos=sorted(runs_by_repo);splits=[]
    for seed in range(5):
        shuffled=repos[:];random.Random(seed).shuffle(shuffled)
        half=set(shuffled[:len(shuffled)//2]);other=set(shuffled[len(shuffled)//2:])
        splits+=[heldout(by_sig,half,other),heldout(by_sig,other,half)]
    def heldout_range(name,k):
        vals=[s[(name,k)][0]/s[(name,k)][1] for s in splits if s[(name,k)][1]]
        return {'mean':round(sum(vals)/len(vals),4),'min':round(min(vals),4),'max':round(max(vals),4)} if vals else None
    failed_total=sum(failed_by_repo.values())
    table=[]
    for name,keep in FILTERS.items():
        eligible=sum(sum(r.values()) for key,r in by_sig.items() if keep(key))
        for k in THRESHOLDS:
            chosen=[key for key,r in by_sig.items() if len(r)>=k and keep(key)]
            repeated=sum(sum(by_sig[key].values()) for key in chosen)
            chosen=set(chosen)
            runs_hit=sum(1 for repo,mine in run_keys if mine&chosen)
            table.append({'filter':name,'min_repos':k,'repeated_failures':repeated,'eligible_failures':eligible,
                          'share_of_eligible':round(repeated/eligible,4) if eligible else None,
                          'share_of_all_failed_calls':round(repeated/failed_total,4),
                          'heldout_share':heldout_range(name,k),
                          'causes':len(chosen),'runs_hit':runs_hit,'share_of_runs':round(runs_hit/runs,4),
                          'rule_covered_failures':sum(sum(by_sig[key].values()) for key in chosen if rule_fix(key))})
    top=sorted(((sum(r.values()),key) for key,r in by_sig.items() if len(r)>=2),reverse=True)
    all_repeated=table[0]['repeated_failures']
    result={'dataset':'nebius/SWE-rebench-openhands-trajectories','runs':runs,'repositories':len(runs_by_repo),
            'failed_calls':failed_total,'failures_with_cause':table[0]['eligible_failures'],'heldout_splits':len(splits),
            'top_cause_share_of_repeated':round(top[0][0]/all_repeated,4) if top else None,
            'table':table}
    Path(args.out).write_text(json.dumps(result,indent=1))
    for row in table:
        h=row['heldout_share'] or {}
        print(f"{row['filter']:<45} ≥{row['min_repos']:<4} {row['share_of_eligible']:.1%} held-out {h.get('mean',0):.1%} [{h.get('min',0):.1%}–{h.get('max',0):.1%}]  "
              f"of all failed {row['share_of_all_failed_calls']:.1%}  causes {row['causes']:,}  runs {row['share_of_runs']:.1%}")


if __name__=='__main__': main()
