"""Turns sessions into one structure about repeated mistakes, rendered as text or JSON."""
from collections import Counter
from pathlib import Path

from .detectors import by_signature,group
from .fixes import exposure,family,fix_id,suggest
from .instructions import global_files,governed,markers,measure
from .redact import redact
from .share import model_name,scrub
from . import state as st
from .sync import AUTO_MIN_SESSIONS

MODELS_SHOWN=5
FEW_SESSIONS=5  # below this, say so: a mistake needs two sessions to count as repeated


def short(text,limit=110,public=False):
    text=scrub(text) if public else ' '.join(redact(text or '').split())
    return text if len(text)<=limit else text[:limit-1]+'…'


def mistakes(sessions,known=(),minimum=2):
    """Repeated mistakes, most sessions first. Signatures that share a fix line are one mistake (see detectors.group)."""
    signatures=by_signature(sessions)
    groups=[g for g in group(signatures,family,lambda key:fix_id(key) in known) if len(g[1])>=minimum]
    return sorted(groups,key=lambda g:(-len(g[1]),-sum(map(len,g[1].values()))))


def build(sessions,top=10,model=None,model_url=None,instruction_files=(),public=False):
    """`public` scrubs paths, file names, URLs and emails from every quoted cause and example, for screenshots."""
    failed=sum(1 for s in sessions for x in s.steps if x.ok is False)
    paths=instruction_paths(sessions,instruction_files)
    placed={}
    for path in paths:
        for fid,added in markers(path): placed.setdefault(fid,[]).append({'file':path.name if public else str(path),'added':added.strftime('%Y-%m-%d')})
    state=st.load()
    for fid,entry in state['fixes'].items():  # lessons the SessionStart hook delivers are in no file (holdout.py)
        if entry.get('held'): placed.setdefault(fid,[]).append({'file':'SessionStart hook','added':(entry.get('applied') or '')[:10]})
    repeats=mistakes(sessions,known=placed)
    projects={(s.source,s.id):s.project for s in sessions}
    rows=[]
    for key,hits,members in repeats:
        fix=suggest(key,hits,model,model_url,projects={projects.get(h) for h in hits})
        ids={fix_id(k) for k in members}
        rows.append(recurring_row(key,hits,fix,public,[p for i in ids for p in placed.get(i,[])]))
    fixable=[r for r in rows if r['fix']['line']]
    times=[t for s in sessions for t in (s.started,s.ended) if t]
    return {
        'sessions':len(sessions),
        'by_source':dict(Counter(s.source for s in sessions)),
        'period':[min(times).isoformat(),max(times).isoformat()] if times else None,
        'steps':sum(len(s.steps) for s in sessions),'failed_steps':failed,
        'blocked_steps':sum(1 for s in sessions for x in s.steps if x.blocked),
        'skipped_lines':sum(s.skipped_lines for s in sessions),
        'recurring_failed_steps':sum(len(v) for _,hits,_ in repeats for v in hits.values()),
        'by_model':by_model(sessions,public),
        'recurring_count':len(rows),
        'fixable_count':len(fixable),
        # Mistakes with a fix come first, up to `top`; at least three without one are shown after them.
        'recurring':fixable[:top]+[r for r in rows if not r['fix']['line']][:max(top-len(fixable),3)],
        'fixes_in_place':fixes_in_place(sessions,paths,public),
        'since':since_last(),
        'pending':len(state['pending']),'mode':st.mode(state)[0],
    }


def by_model(sessions,public=False):
    """Calls and failures per model, most calls first. Blocked calls and calls with no recorded outcome are left out."""
    rows={}
    for s in sessions:
        for x in s.steps:
            if x.ok is None or not x.model: continue
            name=model_name(x.model) if public else x.model
            row=rows.setdefault(name,{'model':name,'sessions':set(),'calls':0,'failed':0})
            row['sessions'].add((s.source,s.id));row['calls']+=1;row['failed']+=x.ok is False
    return sorted(({**r,'sessions':len(r['sessions'])} for r in rows.values()),key=lambda r:-r['calls'])


def recurring_row(key,hits,fix,public=False,in_place=()):
    first=next(iter(hits.values()))[0]
    return {'kind':key[0],'cause':short(key[1],160,public),'sessions':len(hits),'failed_steps':sum(map(len,hits.values())),
            # Commands can name hosts and projects, so a public report shows none.
            'example':None if public else short(first.target,200),'fix':{'id':fix.id,'line':fix.line,'source':fix.source,'note':fix.note},
            'in_place':list(in_place)}


def instruction_paths(sessions,extra=()):
    paths=[*global_files().values(),*map(Path,extra)]
    for project in sorted({s.project for s in sessions if s.project}):
        paths+=[Path(project)/'AGENTS.md',Path(project)/'CLAUDE.md']
    unique=[]
    for path in paths:
        if path.expanduser().resolve() not in [p.expanduser().resolve() for p in unique]: unique.append(path)
    return unique


def fixes_in_place(sessions,paths,public=False):
    """Before and after for every marked line. A line's mistake includes every signature that shares its fix line."""
    signatures=by_signature(sessions)
    members={}
    for key,hits,keys in group(signatures,family):
        for k in keys: members[fix_id(k)]=(key,hits)
    rows=[]
    for path in paths:
        for fid,added in markers(path):
            key,hits=members.get(fid,(None,{}))
            tools={x.tool for steps in hits.values() for x in steps} if key else None
            tried=exposure(key,tools) if key else None  # unknown when the mistake is absent from these logs
            rows.append({'file':path.name if public else str(path),**measure(fid,added,governed(path,sessions),{fid:set(hits)},tried)})
    return rows


def since_last():
    """What the hook blocked since the last report, and in all."""
    blocked=st.blocks();last=st.last_report()
    recent=[b for b in blocked if last and b['at']>last]
    return {'last_report':last,'blocked_since':len(recent),'blocked_total':len(blocked),
            'first_block':blocked[0]['at'] if blocked else None,
            'by_fix':dict(Counter(b.get('id') for b in (recent if last else blocked)))}


def number(n):
    return f'{n:,}'


def plural(n,word,many=None):
    return f"{number(n)} {word if n==1 else (many or word+'s')}"


def render(data,hook_installed=None):
    if not data['sessions']:
        return ('No agent sessions found.\n'
                'Orchestra Review reads the logs Claude Code (~/.claude/projects), Codex CLI (~/.codex/sessions) and '
                'OpenCode keep on this computer.\nRun it again after a few agent sessions, or point it at another folder '
                'with --claude-dir or --codex-dir.')
    out=[]
    period=f" · {data['period'][0][:10]} → {data['period'][1][:10]}" if data['period'] else ''
    sources=', '.join(f'{k} {v}' for k,v in sorted(data['by_source'].items()))
    out.append(f"Orchestra Review — {plural(data['sessions'],'session')} ({sources}){period}")
    failed,recurring_steps=data['failed_steps'],data['recurring_failed_steps']
    share=f" ({recurring_steps/failed:.0%})" if failed else ''
    out.append(f"{number(data['steps'])} tool calls · {number(failed)} failed · {number(recurring_steps)} of those repeat "
               f"a mistake from another session{share}")
    notes=[f"{number(data['blocked_steps'])} blocked by permissions or the user, not counted as failures"]*bool(data['blocked_steps'])
    notes+=[f"skipped {number(data['skipped_lines'])} unreadable log lines"]*bool(data['skipped_lines'])
    if notes: out.append(' · '.join(notes))
    models=data.get('by_model') or []
    if len(models)>1:
        out.append('Failed calls by model: '+' · '.join(f"{short(m['model'],40)} {m['failed']/m['calls']:.1%} of {number(m['calls'])}" for m in models[:MODELS_SHOWN])
                   +(f' · {len(models)-MODELS_SHOWN} more in --json' if len(models)>MODELS_SHOWN else ''))
        out.append('  Not a ranking: each model did different work.')
    since=data.get('since') or {}
    if since.get('blocked_total'):
        if since.get('last_report'):
            out.append(f"Since your last report ({since['last_report'][:10]}): the hook stopped "
                       f"{plural(since['blocked_since'],'call')} that would have repeated a known mistake "
                       f"({number(since['blocked_total'])} since {since['first_block'][:10]}).")
        else:
            out.append(f"The hook has stopped {plural(since['blocked_total'],'call')} that would have repeated a known mistake "
                       f"since {since['first_block'][:10]}.")
    out.append('')
    rows=data['recurring']
    fixable=[r for r in rows if r['fix']['line']]
    other=[r for r in rows if not r['fix']['line']]
    if not rows:
        out.append('No mistake has repeated across sessions yet.')
        if data['sessions']<FEW_SESSIONS:
            out.append(f"That's expected with {plural(data['sessions'],'session')}: a mistake counts once it happens in two. "
                       'Run this again in a few days.')
    if fixable:
        todo=[r for r in fixable if not r['in_place']]
        total=data.get('fixable_count',len(fixable))
        out.append(f"Repeated mistakes with a one-line fix ({total}" + (f", top {len(fixable)}" if total>len(fixable) else '')
                   + (f", {len(todo)} of these not applied yet)" if todo else ', all applied)'))
        for r in fixable:
            out.append(f"  {plural(r['sessions'],'session')}, {plural(r['failed_steps'],'failure')} — {short(r['cause'],100)}")
            if r['example']: out.append(f"    e.g. {short(r['example'],100)}")
            where=', '.join(f"{Path(p['file']).name} since {p['added']}" for p in r['in_place'])
            out.append(f"    [{r['fix']['id']}] {r['fix']['line']}" + (f"  (in {where})" if where else ''))
    if other:
        if fixable: out.append('')
        total=data.get('recurring_count',len(rows))-data.get('fixable_count',len(fixable))
        out.append(f"Repeated without a rule ({total})" + (f", top {len(other)}:" if total>len(other) else ':'))
        for r in other:
            out.append(f"  {plural(r['sessions'],'session')}, {plural(r['failed_steps'],'failure')} — {short(r['cause'],100)}")
            note=r['fix']['note'] or ''
            if note and not note.startswith('no rule matches'): out.append(f'    {note}')
        out.append('  A local model can draft lines for these: --model qwen3:4b (Ollama). Drafts are never applied automatically.')
        out.append('  Or, opt-in, a Claude model: orchestra-review draft --dry-run shows what would be sent. Drafts are proposals only.')
        if total>len(other): out.append(f"  See all: --top {data.get('recurring_count')}")
    if data['fixes_in_place']:
        out.append('')
        out.append('Fixes in place: sessions that hit the mistake / sessions that tried the action, before → after')
        for f in data['fixes_in_place']:
            side=lambda s:f"{s['hit']}/{s['tried']}" if s['tried'] is not None else f"{s['hit']}/{s['sessions']} (all sessions)"
            out.append(f"  [{f['id']}] {f['added'][:10]} {Path(f['file']).name}: {side(f['before'])} → {side(f['after'])} — {f['verdict']}")
    steps=[]
    todo=[r for r in fixable if not r['in_place']]
    if data.get('pending'):
        steps.append(f"orchestra-review pending         {plural(data['pending'],'proposed line')} waiting for your review; nothing is written until you approve")
    elif any(r['sessions']>=AUTO_MIN_SESSIONS for r in todo):
        steps.append(f"orchestra-review sync            add the fix lines for mistakes seen in {AUTO_MIN_SESSIONS}+ sessions to your agents' instruction files" if data.get('mode')=='auto' else
                     f"orchestra-review sync            propose the fix lines for mistakes seen in {AUTO_MIN_SESSIONS}+ sessions; you approve each before it is written")
    for r in [r for r in todo if r['sessions']<AUTO_MIN_SESSIONS][:3]:
        steps.append(f"orchestra-review apply {r['fix']['id']} --to ~/.claude/CLAUDE.md   add one line yourself")
    if hook_installed is False:
        steps.append('orchestra-review hook install    Claude Code: block known mistakes before they run, and sync after each session')
    if steps:
        out.append('')
        out.append('Next:')
        out+=[f'  {s}' for s in steps]
        out.append('  Any line can be removed again with: orchestra-review undo <id>')
    return '\n'.join(out)
