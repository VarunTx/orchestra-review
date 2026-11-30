"""What orchestra-review has written and why, so it never re-adds a line you removed and can retire stale ones.

Kept in ~/.orchestra-review/state.json (or $ORCHESTRA_REVIEW_HOME). Instruction files stay the source of truth for
what the agent reads; this file only remembers decisions about them."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import tempfile

LOG_LIMIT=200


def home():
    return Path(os.environ.get('ORCHESTRA_REVIEW_HOME') or Path.home()/'.orchestra-review')


def empty():
    return {'version':1,'fixes':{},'suppressed':{},'retired':{},'log':[]}


def load():
    path=home()/'state.json'
    try: data=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError): return empty()
    return {**empty(),**data} if isinstance(data,dict) else empty()


def save(state):
    """Written atomically, so a hook reading it mid-update sees the old or the new state, never half of one."""
    folder=home();folder.mkdir(parents=True,exist_ok=True)
    state['log']=state['log'][-LOG_LIMIT:]
    handle,temp=tempfile.mkstemp(dir=folder,prefix='.state-')
    with os.fdopen(handle,'w',encoding='utf-8') as out: json.dump(state,out,indent=1)
    os.replace(temp,folder/'state.json')


def now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ')


def log(state,action,fid,file=None,detail=None):
    state['log'].append({'at':now(),'action':action,'id':fid,'file':str(file) if file else None,'detail':detail})


# What the hook has prevented, one JSON line per blocked call, so a report can say what orchestra-review saved.
# Kept apart from state.json: the hook appends while a sync may be rewriting state.
def record_block(fid):
    try:
        folder=home();folder.mkdir(parents=True,exist_ok=True)
        with open(folder/'blocks.jsonl','a',encoding='utf-8') as out: out.write(json.dumps({'at':now(),'id':fid})+'\n')
    except OSError: pass


def blocks():
    try: lines=(home()/'blocks.jsonl').read_text(encoding='utf-8').splitlines()
    except OSError: return []
    found=[]
    for line in lines:
        try: entry=json.loads(line)
        except ValueError: continue
        if isinstance(entry,dict) and isinstance(entry.get('at'),str): found.append(entry)
    return found


def last_report():
    """When the report was last shown, so the next one can say what changed since."""
    try: return (home()/'last-report').read_text(encoding='utf-8').strip() or None
    except OSError: return None


def mark_report():
    try:
        folder=home();folder.mkdir(parents=True,exist_ok=True)
        (folder/'last-report').write_text(now()+'\n',encoding='utf-8')
    except OSError: pass
