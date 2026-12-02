"""What orchestra-review has written and why, so it never re-adds a line you removed and can retire stale ones.

Kept in ~/.orchestra-review/state.json (or $ORCHESTRA_REVIEW_HOME). Instruction files stay the source of truth for
what the agent reads; this file only remembers decisions about them: lines written, lessons waiting for review
(`pending`), lessons turned down (`rejected`), model drafts that did not become a proposal (`drafts`) and the settings (`config`)."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import tempfile

LOG_LIMIT=200
MODES=('review','auto')


def home():
    return Path(os.environ.get('ORCHESTRA_REVIEW_HOME') or Path.home()/'.orchestra-review')


def empty():
    return {'version':1,'fixes':{},'suppressed':{},'retired':{},'pending':{},'rejected':{},'drafts':{},'config':{},'log':[]}


def fresh():
    """A new install reviews lessons before anything is written. State saved by 0.3.0 or earlier has no `mode`
    and keeps writing directly (see `mode`), so upgrading changes nothing until the user chooses."""
    return {**empty(),'config':{'mode':'review'}}


def load():
    path=home()/'state.json'
    try: data=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError): return fresh()
    return {**empty(),**data} if isinstance(data,dict) else fresh()


def mode(state,override=None):
    """(mode, where it came from). `review`: sync records proposals and writes nothing until `approve`.
    `auto`: sync writes lines itself, as every version up to 0.3.0 did.
    A flag beats $ORCHESTRA_REVIEW_MODE, which beats the saved setting. State without a setting is an install
    from before review mode existed and stays on `auto`."""
    if override in MODES: return override,'flag'
    if os.environ.get('ORCHESTRA_REVIEW_MODE') in MODES: return os.environ['ORCHESTRA_REVIEW_MODE'],'environment'
    saved=(state.get('config') or {}).get('mode')
    return (saved,'setting') if saved in MODES else ('auto','legacy')


def files_of(entry):
    """A fix can sit in several files, one per agent (state written by 0.2.0 kept a single `file`)."""
    return list(entry.get('files') or ([entry['file']] if entry.get('file') else []))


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


# Which lessons each session was shown or not (see holdout.py). Append-only: the SessionStart hook writes one line
# per session and lesson, and `effect` reads them all.
def record_assignments(rows):
    folder=home();folder.mkdir(parents=True,exist_ok=True)
    with open(folder/'assignments.jsonl','a',encoding='utf-8') as out:
        for row in rows: out.write(json.dumps(row)+'\n')


def assignments():
    try: lines=(home()/'assignments.jsonl').read_text(encoding='utf-8').splitlines()
    except OSError: return []
    found=[]
    for line in lines:
        try: entry=json.loads(line)
        except ValueError: continue
        if isinstance(entry,dict) and isinstance(entry.get('session'),str) and isinstance(entry.get('id'),str): found.append(entry)
    return found


def backup(path):
    """A copy of a file inside the state folder, made before orchestra-review takes lines out of it."""
    folder=home()/'backups';folder.mkdir(parents=True,exist_ok=True)
    copy=folder/f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{Path(path).name}"
    copy.write_bytes(Path(path).read_bytes())
    return copy


def last_report():
    """When the report was last shown, so the next one can say what changed since."""
    try: return (home()/'last-report').read_text(encoding='utf-8').strip() or None
    except OSError: return None


def mark_report():
    try:
        folder=home();folder.mkdir(parents=True,exist_ok=True)
        (folder/'last-report').write_text(now()+'\n',encoding='utf-8')
    except OSError: pass
