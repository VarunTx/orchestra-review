"""Keeps instruction files in step with the logs: finds rule-based lines for mistakes that keep recurring,
retires lines whose fact no longer holds, and respects lines you removed.

In `review` mode (the default for new installs) a new lesson is only recorded as a pending proposal, with its
evidence; nothing is written until `approve`. In `auto` mode it is written straight away, as up to 0.3.0.
An instruction file is obeyed by every later session, so a wrong line is worse than a late one.

Model-drafted lines are never added here. A line drafted by `orchestra-review draft` (drafts.py) only ever becomes a
pending proposal, in either mode; one drafted by a local model needs `apply --include-drafted`."""
from pathlib import Path

from . import holdout
from . import state as st
from .detectors import by_signature,group
from .facts import holds
from .fixes import Fix,category,fact,family,fix_id,own_module,rule_fix
from .instructions import apply,global_files,marked,markers,norm,remove,stamp
from .redact import redact
from .state import files_of

AUTO_MIN_SESSIONS=3
PROJECT_FILE={'claude-code':'CLAUDE.md','opencode':'AGENTS.md','codex':'AGENTS.md'}


def targets(hits,sessions,global_only=False):
    """Machine-wide mistakes go to each agent's global file. A mistake seen in only one project goes to that project's
    instruction file, but only if the project already has one: sync never creates files inside your projects."""
    by_id={(s.source,s.id):s for s in sessions}
    hit=[by_id[k] for k in hits if k in by_id]
    projects={s.project for s in hit}
    files=global_files()
    chosen=[]
    for source in sorted({s.source for s in hit}):
        local=Path(next(iter(projects)))/PROJECT_FILE.get(source,'AGENTS.md') if len(projects)==1 and None not in projects and not global_only else None
        if local and local.is_file(): chosen.append(local)
        elif source in files: chosen.append(files[source])
    return chosen


def repository(folder):
    """The main checkout of the git repository a folder is in, so that all its worktrees count as one, or else the
    folder itself. None if it is gone or is the home folder: neither says which project it was."""
    home=Path.home()
    if folder==home or not folder.is_dir(): return None
    for at in (folder,*folder.parents):
        if at==home: break
        git=at/'.git'
        if git.is_dir(): return at.resolve()
        if git.is_file():  # a worktree: "gitdir: <main>/.git/worktrees/<name>"
            try: where=(at/git.read_text(encoding='utf-8').partition('gitdir:')[2].strip()).resolve()
            except (OSError,ValueError): return at.resolve()
            return where.parents[2] if where.parent.name=='worktrees' and len(where.parents)>2 else at.resolve()
    return folder.resolve()


def spread(hits,by_id):
    """How many separate projects a mistake was certainly seen in. A folder inside another one is the same project."""
    found={repository(Path(p)) for p in {by_id[h].project for h in hits if h in by_id} if p}-{None}
    return sum(1 for p in found if not found&set(p.parents))


def record(state,fix,key,path,how,added=None,held=False):
    """Remembers where a line is. `held`: the SessionStart hook delivers it, so it is in no file (see holdout.py)."""
    entry=state['fixes'].get(fix.id) or {'line':fix.line,'key':list(key) if key else None,'fact':fact(key) if key else None,
                                         'applied':added or st.now(),'how':how}
    files=files_of(entry)
    if held:
        if str(path) not in (entry.get('held') or []): entry['held']=[*(entry.get('held') or []),str(path)]
    elif str(path) not in files: files.append(str(path))
    entry['files']=files;entry.pop('file',None)
    state['fixes'][fix.id]=entry
    state['retired'].pop(fix.id,None);state['pending'].pop(fix.id,None)
    if how in ('manual','approved'): state['suppressed'].pop(fix.id,None);state['rejected'].pop(fix.id,None)  # a decision by hand overrides an earlier one


def place(state,fix,key,path,how):
    """Writes one line where sessions will read it: into the file, or, while the holdout is on and the file is
    Claude Code's global one, into the set the SessionStart hook delivers."""
    if holdout.delivers(state,path):
        record(state,fix,key,path,how,held=True);st.log(state,'added',fix.id,path,fix.line+' (delivered by the SessionStart hook)')
    else:
        apply(path,[fix]);record(state,fix,key,path,how);st.log(state,'added',fix.id,path,fix.line)


def covered(state,path,ids,text):
    """Whether a file already carries this lesson: under one of its ids, or as the same line under any id."""
    if ids&{m for m,_ in markers(path)} or text in {norm(t) for _,t,_ in marked(path)}: return True
    return any(str(path) in (e.get('held') or []) and (i in ids or norm(e.get('line'))==text) for i,e in state['fixes'].items())


def same(entries,ids,text):
    """The entries about this lesson: filed under one of its ids, or carrying the same line."""
    return [e for i,e in entries.items() if i in ids or (text and norm(e.get('line'))==text)]


def adopt(state,signatures):
    """Lines already in instruction files (added by hand or before state existed) are taken into account."""
    keys={fix_id(key):key for key in signatures}
    known={Path(f) for entry in state['fixes'].values() for f in files_of(entry)}
    for path in {*global_files().values(),*known}:
        for fid,added in markers(path):
            if fid in state['suppressed'] and fid not in state['fixes']: continue
            key=keys.get(fid)
            fix=rule_fix(key) if key else None
            entry=state['fixes'].get(fid)
            if entry and str(path) in files_of(entry): continue
            line=fix.line if fix else (entry or {}).get('line')
            record(state,Fix(fid,line,'rule'),key,path,'adopted',added.strftime('%Y-%m-%dT%H:%MZ'))


def sync(sessions,state=None,dry_run=False,minimum=AUTO_MIN_SESSIONS,global_only=False,mode=None):
    """One pass: notice hand removals, retire stale lines, then propose (review mode) or add (auto mode) new
    rule-based lines. Returns the changes made.
    Removing a line by hand from any file stops sync adding that fix anywhere again; copies elsewhere stay."""
    state=state if state is not None else st.load()
    review=st.mode(state,mode)[0]=='review'
    signatures=by_signature(sessions)
    adopt(state,signatures)
    changes=[]
    for fid,entry in list(state['fixes'].items()):
        files=files_of(entry)
        gone=[f for f in files if fid not in {m for m,_ in markers(f)}]
        for f in gone:
            changes.append(('removed by hand',fid,f,None))
            if not dry_run:
                state['suppressed'][fid]={'at':st.now(),'reason':'removed by hand','line':entry.get('line')};st.log(state,'removed by hand',fid,f)
        files=[f for f in files if f not in gone]
        held=list(entry.get('held') or [])
        if not dry_run: entry['files']=files;entry.pop('file',None)
        if not files and not held:
            if not dry_run: del state['fixes'][fid]
            continue
        if holds(entry.get('fact')) is False:
            for f in files+held: changes.append(('retired',fid,f,describe(entry['fact'])))
            if not dry_run:
                for f in files: remove(f,fid)
                state['retired'][fid]={'at':st.now(),'files':files+held,'reason':describe(entry['fact']),'line':entry.get('line')}
                del state['fixes'][fid];st.log(state,'retired',fid,', '.join(files+held),describe(entry['fact']))
    by_id={(s.source,s.id):s for s in sessions}
    known=lambda key:fix_id(key) in state['fixes']
    for key,hits,members in group(signatures,family,known):
        fid=fix_id(key);ids={fix_id(k) for k in members};projects=spread(hits,by_id)
        if fid in state['fixes'] and not dry_run: state['fixes'][fid]['projects']=max(projects,state['fixes'][fid].get('projects') or 0)
        if len(hits)<minimum: continue
        fix=rule_fix(key)
        if not fix: continue
        text=norm(fix.line)
        waiting=[i for i,p in state['pending'].items() if i in ids or norm(p.get('line'))==text]
        drop=lambda why:[(state['pending'].pop(i,None),st.log(state,'proposal dropped',i,None,why)) for i in waiting if not dry_run]
        if holds(fact(key)) is False: drop(describe(fact(key)));continue
        if same(state['suppressed'],ids,text): drop('removed by hand or undone');continue
        if own_module(key,{by_id[h].project for h in hits if h in by_id},hits): continue
        if not new_since(state,ids,text,hits,by_id): continue
        globally=any(covered(state,path,ids,text) for path in global_files().values())
        # A global file that already carries the line covers every project.
        paths=[path for path in targets(hits,sessions,global_only)
               if not covered(state,path,ids,text) and not (globally and path not in global_files().values())]
        if not paths: drop('already in place');continue
        if review:
            found=evidence(key,hits,by_id,fix,paths)
            if waiting:  # already proposed, perhaps under another id for the same line: only the evidence is refreshed
                if not dry_run: state['pending'][waiting[0]].update(found)
                continue
            for path in paths: changes.append(('proposed',fid,str(path),fix.line))
            if not dry_run:
                state['pending'][fid]={**found,'proposed':st.now()}
                st.log(state,'proposed',fid,', '.join(map(str,paths)),fix.line)
            continue
        for path in paths:
            changes.append(('added',fid,str(path),fix.line))
            if not dry_run: place(state,fix,key,path,'auto');state['fixes'][fid]['projects']=projects
        drop('added by sync in auto mode')
    if not dry_run: st.save(state)
    return changes


def evidence(key,hits,by_id,fix,paths):
    """What a person needs to judge a proposal: the line, how often and when the mistake happened, and one example."""
    steps=[step for found in hits.values() for step in found]
    seen=[by_id[h] for h in hits if h in by_id]
    first=min((s.started for s in seen if s.started),default=None)
    last=max((s.ended or s.started for s in seen if s.ended or s.started),default=None)
    clip=lambda text,limit:' '.join(redact(text or '').split())[:limit]
    return {'line':fix.line,'family':norm(fix.line),'rule':category(key),'key':list(key),'fact':fact(key),
            'sessions':len(hits),'projects':spread(hits,by_id),'failures':len(steps),'example':clip(steps[0].error,300),'command':clip(steps[0].target,200),
            'first_seen':first.isoformat() if first else None,'last_seen':last.isoformat() if last else None,
            'sources':sorted({h[0] for h in hits}),'targets':[str(p) for p in paths]}


def new_since(state,ids,text,hits,by_id):
    """A retired or rejected line comes back only when the mistake happens again in a session that started after
    that decision. Without this, a fact that depends on where it is checked (a module importable inside one
    virtualenv only) makes a line flap: retired by one sync, added back by the next. A rejected proposal would
    likewise be proposed again by every sync."""
    decided=[stamp(e['at']) for e in same(state['retired'],ids,text)+same(state['rejected'],ids,text) if e.get('at')]
    if not decided: return True
    since=max(decided)
    return any(by_id[h].started and by_id[h].started>since for h in hits if h in by_id)


def approve(fid,state):
    """Writes a pending lesson exactly as sync in auto mode would have. Returns (outcome, files): `added`,
    `stale` (its fact stopped being true while it waited), `present` (already everywhere it would go), or None."""
    proposal=state['pending'].get(fid)
    if not proposal: return None,[]
    if holds(proposal.get('fact')) is False:
        del state['pending'][fid];st.log(state,'proposal dropped',fid,None,describe(proposal['fact']))
        return 'stale',[]
    fix=Fix(fid,proposal['line'],'rule');key=tuple(proposal['key']) if proposal.get('key') else None
    written=[]
    for path in map(Path,proposal.get('targets') or []):
        if covered(state,path,{fid},norm(fix.line)): continue
        if path not in global_files().values() and not path.is_file(): continue  # never create a file inside a project
        place(state,fix,key,path,'approved');written.append(str(path))
    state['pending'].pop(fid,None);state['rejected'].pop(fid,None)
    if proposal.get('source')=='account' and fid in state['fixes']:  # there is no local error behind it, so its fact is kept as it came
        state['fixes'][fid]['fact']=state['fixes'][fid].get('fact') or proposal.get('fact')
    if proposal.get('projects') and fid in state['fixes']: state['fixes'][fid]['projects']=proposal['projects']
    drafted=proposal.get('source')=='llm'
    if drafted and fid in state['fixes']:  # stays labelled after it is written, so `effect` and the log can tell
        state['fixes'][fid].update(source='llm',model=proposal.get('model'),forced=bool(proposal.get('forced')))
    st.log(state,'approved',fid,', '.join(written) or None,fix.line+(f" (LLM-drafted by {proposal.get('model')})" if drafted else ''))
    return ('added' if written else 'present'),written


def reject(fid,state):
    """Drops a pending lesson. It is proposed again only if the mistake happens in a session that starts later."""
    proposal=state['pending'].pop(fid,None)
    if not proposal: return False
    state['rejected'][fid]={'at':st.now(),'line':proposal.get('line')}
    st.log(state,'rejected',fid,None,proposal.get('line'))
    return True


def undo(fid,state=None):
    """Removes a line wherever orchestra-review knows it to be, and never adds it back automatically."""
    state=state if state is not None else st.load()
    files={*global_files().values()}
    if fid in state['fixes']: files.update(Path(f) for f in files_of(state['fixes'][fid]))
    removed=[str(path) for path in files if remove(path,fid)]
    entry=state['fixes'].pop(fid,None) or state['pending'].pop(fid,None) or {}
    removed+=[f'{path} (delivered by the SessionStart hook)' for path in entry.get('held') or []]
    state['pending'].pop(fid,None)
    state['suppressed'][fid]={'at':st.now(),'reason':'undo','line':entry.get('line')}
    st.log(state,'undo',fid,', '.join(removed) or None)
    st.save(state)
    return removed


def describe(spec):
    if not spec: return None
    if spec['type']=='program-missing': return f"`{spec['name']}` is now installed"
    if spec['type']=='module-missing': return f"`{spec['name']}` is now importable"
    if spec['type']=='shell-is-zsh': return 'the shell is no longer zsh'
    return None
