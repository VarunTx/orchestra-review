"""A randomized holdout, so a lesson's effect can be measured instead of guessed from before and after.

Opt-in, Claude Code only. While it is on, lessons are not kept in ~/.claude/CLAUDE.md, where every session would
read them. A SessionStart hook adds them to each session as context, and for every (session, lesson) pair a hash
decides whether the lesson is shown or withheld. Sessions that did not get a lesson are the comparison group.

The cost is real: a session that has a lesson withheld can make the mistake the lesson would have prevented. In those
sessions the PreToolUse hook does not block that mistake either, or the comparison would measure nothing.

Subagents do not see SessionStart context, so a SubagentStart hook gives each one what its session was given.

Codex has hooks like these too, but orchestra-review does not use them yet. Codex and OpenCode instruction files stay
as they are."""
import hashlib
from pathlib import Path
import secrets

from . import state as st
from .fixes import Fix
from .instructions import HEADING,apply,global_files,marked,norm,remove,stamp

DEFAULT_FRACTION=0.2
CONTEXT_LIMIT=9000  # Claude Code's documented cap on a hook's added context is 10,000 characters
INTRO='Facts about this machine and its tools, learned from mistakes in earlier sessions (orchestra-review):'


def config(state):
    return (state.get('config') or {}).get('holdout') or {}


def enabled(state):
    return bool(config(state).get('enabled'))


def claude_file():
    return global_files()['claude-code']


def delivers(state,path):
    """Whether a line meant for this file is delivered by the hook instead of written into it."""
    return enabled(state) and Path(path)==claude_file()


def assign(session,fid,salt,fraction):
    """`withheld` for about `fraction` of (session, lesson) pairs, `shown` for the rest. The same pair always gets
    the same answer; the per-install salt keeps it from being predictable from the ids alone."""
    digest=hashlib.sha256(f'{salt}|{session}|{fid}'.encode()).digest()
    return 'withheld' if int.from_bytes(digest[:8],'big')/2**64<fraction else 'shown'


def lessons(state):
    """(id, line) for every lesson the hook delivers, one per distinct line."""
    found,seen=[],set()
    for fid,entry in state['fixes'].items():
        if not entry.get('held') or not entry.get('line') or norm(entry['line']) in seen: continue
        seen.add(norm(entry['line']));found.append((fid,entry['line']))
    return found


def logged(session):
    """The arm each lesson already has in this session: a session keeps its arms when it is resumed or compacted,
    and when the holdout fraction changes."""
    return {a['id']:a['arm'] for a in reversed(st.assignments()) if a['session']==session and a.get('arm') in ('shown','withheld')}


def session_start_output(text,event='SessionStart'):
    """The one place that knows what Claude Code expects from a SessionStart or SubagentStart hook that adds context.
    Checked against https://code.claude.com/docs/en/hooks on 2026-12-21."""
    return {'hookSpecificOutput':{'hookEventName':event,'additionalContext':text}}


def context(lines):
    return f'{INTRO}\n\n{HEADING}\n\n'+''.join(f'- {line}\n' for line in lines)


def room(size,line):
    return size+len(line)+3<=CONTEXT_LIMIT


def session_start(payload,state):
    """What to print for one SessionStart call, or None. Every assignment is logged before the output is returned."""
    session=payload.get('session_id')
    if not enabled(state) or not isinstance(session,str) or not session: return None
    cfg=config(state);known=logged(session)
    transcript=Path(payload['transcript_path']).stem if isinstance(payload.get('transcript_path'),str) else None
    shown,rows,size=[],[],len(context([]))
    for fid,line in lessons(state):
        arm=known.get(fid) or assign(session,fid,cfg.get('salt',''),cfg.get('fraction',DEFAULT_FRACTION))
        if arm=='shown' and not room(size,line): arm='omitted'  # no room: not part of the comparison
        if arm=='shown': shown.append(line);size+=len(line)+3
        rows.append({'at':st.now(),'session':session,'transcript':transcript,'id':fid,'arm':arm,
                     'fraction':cfg.get('fraction',DEFAULT_FRACTION),'source':payload.get('source')})
    st.record_assignments(rows or [{'at':st.now(),'session':session,'transcript':transcript,'id':'','arm':'none'}])  # so a subagent can tell that this session was given nothing
    if not shown: return None
    return session_start_output(context(shown))


def subagent_start(payload,state):
    """What to print for one SubagentStart call, or None: the lessons its session was shown, and none added since. A
    session with nothing logged began before the holdout and read every line in CLAUDE.md, so its subagents get every
    line too. Nothing is logged, because only main sessions are in the comparison."""
    session=payload.get('session_id')
    if not enabled(state) or not isinstance(session,str) or not session: return None
    arms,known=logged(session),any(a['session']==session for a in st.assignments())
    shown,size=[],len(context([]))
    for fid,line in lessons(state):
        if (arms.get(fid)=='shown' or not known) and room(size,line): shown.append(line);size+=len(line)+3
    return session_start_output(context(shown),'SubagentStart') if shown else None


def withheld(state,session,fid):
    """Whether this session had this lesson withheld. A session with no logged assignment is not in the comparison."""
    return enabled(state) and isinstance(session,str) and bool((state['fixes'].get(fid) or {}).get('held')) and logged(session).get(fid)=='withheld'


def enable(state,fraction=None):
    """Moves orchestra-review's own marked lines out of Claude Code's global file, after a backup, and turns the
    holdout on. Lines without a marker are never touched. Returns (lines moved, backup path or None)."""
    path=claude_file()
    cfg=dict(config(state))
    cfg.update(enabled=True,fraction=cfg.get('fraction',DEFAULT_FRACTION) if fraction is None else fraction,
               salt=cfg.get('salt') or secrets.token_hex(16),since=st.now())
    state.setdefault('config',{})['holdout']=cfg
    rows=marked(path)
    copy=st.backup(path) if rows else None
    for fid,text,at in rows:
        added=at.strftime('%Y-%m-%dT%H:%MZ')
        entry=state['fixes'].setdefault(fid,{'line':text,'key':None,'fact':None,'applied':added,'how':'adopted'})
        if not entry.get('line'): entry['line']=text
        entry['files']=[f for f in st.files_of(entry) if Path(f)!=path];entry.pop('file',None)
        entry['held']=[str(path)];entry['held_since']=added
        remove(path,fid)
        st.log(state,'moved to hook',fid,path,text)
    if rows:  # a heading left with nothing under it is taken out too; `disable` writes it back
        body=path.read_text(encoding='utf-8').rstrip()
        if body.endswith(HEADING):
            body=body[:-len(HEADING)].rstrip()
            path.write_text(body+'\n' if body else '',encoding='utf-8')
    st.log(state,'holdout enabled',None,path,f"withholding {cfg['fraction']:.0%}")
    return [(fid,text) for fid,text,_ in rows],copy


def disable(state):
    """Writes every lesson the hook was delivering back into Claude Code's global file and turns the holdout off."""
    restored=[]
    for fid,entry in state['fixes'].items():
        for path in entry.pop('held',None) or []:
            when=stamp(entry.pop('held_since',None) or entry.get('applied') or st.now())
            if entry.get('line') and (apply(path,[Fix(fid,entry['line'],'rule')],now=when) or fid in {m for m,_,_ in marked(path)}):
                entry['files']=[*st.files_of(entry),str(path)];entry.pop('file',None)
                restored.append((fid,entry['line']));st.log(state,'restored',fid,path,entry['line'])
    for fid in [f for f,e in state['fixes'].items() if not st.files_of(e)]: del state['fixes'][fid]  # a duplicate line
    cfg=dict(config(state));cfg['enabled']=False
    state.setdefault('config',{})['holdout']=cfg
    st.log(state,'holdout disabled',None,claude_file())
    return restored
