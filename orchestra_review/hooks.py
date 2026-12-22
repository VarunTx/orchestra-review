"""Claude Code hooks: block a known mistake before it runs, keep instruction files in step when a session ends,
and, while the holdout is on, add the lessons to each session and subagent as it starts (see holdout.py).

All hooks fail open. Any error, unreadable input or unknown fact lets the tool call through untouched:
a broken hook must never stop the agent working."""
import json
from pathlib import Path
import shlex
import sys

from . import holdout
from . import state as st
from .facts import blocks,holds

PRE='pre-tool-use'
END='session-end'
START='session-start'
SUBAGENT='subagent-start'


def reason(entry):
    line=entry.get('line') or 'This call repeats a mistake recorded in your instruction file.'
    return f'orchestra-review: {line} (checked just now; run `orchestra-review undo {entry["id"]}` if this is wrong)'


def decide(payload,state):
    """The deny decision for one PreToolUse call, or None to let it run."""
    tool,data=payload.get('tool_name'),payload.get('tool_input')
    for fid,entry in state['fixes'].items():
        spec=entry.get('fact')
        if not spec or not blocks(spec,tool,data): continue
        if holds(spec) is not True: continue  # the fact must be confirmed live, not assumed
        if holdout.withheld(state,payload.get('session_id'),fid): continue  # this session is the comparison group
        st.record_block(fid)
        return {'hookSpecificOutput':{'hookEventName':'PreToolUse','permissionDecision':'deny',
                                      'permissionDecisionReason':reason({**entry,'id':fid})}}
    return None


def pre_tool_use(stdin=None,stdout=None):
    stdin,stdout=stdin or sys.stdin,stdout or sys.stdout
    try:
        decision=decide(json.loads(stdin.read() or '{}'),st.load())
        if decision: stdout.write(json.dumps(decision))
    except Exception: pass  # fail open
    return 0


def session_start(stdin=None,stdout=None,lessons=holdout.session_start):
    """Prints nothing unless the holdout is on. A failure here means the session starts without the lessons and
    without a logged assignment, so `effect` leaves it out."""
    stdin,stdout=stdin or sys.stdin,stdout or sys.stdout
    try:
        output=lessons(json.loads(stdin.read() or '{}'),st.load())
        if output: stdout.write(json.dumps(output))
    except Exception: pass  # fail open
    return 0


def subagent_start(stdin=None,stdout=None):
    """Prints nothing unless the holdout is on."""
    return session_start(stdin,stdout,holdout.subagent_start)


def session_end(collect):
    """Runs a sync over the logs. Changes go to the state log, and the next report shows them."""
    from .sync import sync
    from . import telemetry
    try:
        sessions=collect()
        sync(sessions)
        telemetry.maybe_ping({s.source for s in sessions},via='hook')
    except Exception as error:
        try:
            state=st.load();st.log(state,'session-end failed',None,None,type(error).__name__);st.save(state)
        except Exception: pass
    return 0


def command(event):
    return f'{shlex.quote(sys.executable)} -m orchestra_review hook {event}'


def entries():
    return {'PreToolUse':{'matcher':'Bash|Read','hooks':[{'type':'command','command':command(PRE),'timeout':15}]},
            'SessionEnd':{'hooks':[{'type':'command','command':command(END),'timeout':60}]},
            'SessionStart':{'hooks':[{'type':'command','command':command(START),'timeout':15}]},
            'SubagentStart':{'hooks':[{'type':'command','command':command(SUBAGENT),'timeout':15}]}}


def ours(group):
    return any('orchestra_review hook' in h.get('command','') for h in group.get('hooks',[]))


def install(settings):
    """Adds the hooks to a Claude Code settings file, keeping everything else and a .bak copy of the original."""
    settings=Path(settings).expanduser()
    data=json.loads(settings.read_text(encoding='utf-8')) if settings.is_file() else {}
    if settings.is_file(): settings.with_name(settings.name+'.bak').write_text(settings.read_text(encoding='utf-8'),encoding='utf-8')
    hooks=data.setdefault('hooks',{})
    for event,group in entries().items():
        hooks[event]=[g for g in hooks.get(event,[]) if not ours(g)]+[group]
    settings.parent.mkdir(parents=True,exist_ok=True)
    settings.write_text(json.dumps(data,indent=2)+'\n',encoding='utf-8')


def installed(settings):
    try: data=json.loads(Path(settings).expanduser().read_text(encoding='utf-8'))
    except (OSError,ValueError): return False
    return any(ours(g) for groups in (data.get('hooks') or {}).values() if isinstance(groups,list) for g in groups if isinstance(g,dict))


def has(settings,event):
    try: data=json.loads(Path(settings).expanduser().read_text(encoding='utf-8'))
    except (OSError,ValueError): return False
    groups=(data.get('hooks') or {}).get(event)
    return any(ours(g) for g in groups if isinstance(g,dict)) if isinstance(groups,list) else False


def uninstall(settings):
    settings=Path(settings).expanduser()
    if not settings.is_file(): return False
    data=json.loads(settings.read_text(encoding='utf-8'))
    hooks=data.get('hooks',{})
    changed=False
    for event in list(hooks):
        kept=[g for g in hooks[event] if not ours(g)]
        changed|=len(kept)!=len(hooks[event])
        if kept: hooks[event]=kept
        else: del hooks[event]
    if not hooks: data.pop('hooks',None)
    settings.write_text(json.dumps(data,indent=2)+'\n',encoding='utf-8')
    return changed
