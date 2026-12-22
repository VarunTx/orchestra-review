"""Find the mistakes your coding agents repeat across sessions. Your logs never leave this machine, unless you
ask a model to draft a line (`draft`, or `--model` for a local one): then the redacted evidence for it is sent.
The account (`login`) is optional and holds approved rules only.

Reads Claude Code transcripts (~/.claude/projects), Codex CLI rollouts (~/.codex/sessions) and OpenCode
sessions for the given project directories (default: the current directory).

  orchestra-review                         report, with a suggested instruction line per recurring mistake
  orchestra-review apply ID --to FILE      append those lines to an instruction file, dated for later measurement
  orchestra-review sync                    propose rule-based lines for mistakes in 3+ sessions, retire lines whose fact changed
  orchestra-review pending                 the proposed lines waiting for your review, with their evidence
  orchestra-review approve ID|--all        write a proposed line; reject ID drops it
  orchestra-review mode [review|auto]      review (default for new installs) or let sync write lines itself
  orchestra-review draft --dry-run         opt-in: what a Claude model would be sent to draft lessons no rule covers
  orchestra-review draft                   send it (needs $ANTHROPIC_API_KEY); drafts are proposals, never written unasked
  orchestra-review drafting [on|off]       let `sync` draft too when you run it yourself (default off; never from a hook)
  orchestra-review undo ID                 remove a line and never add it back automatically
  orchestra-review hook install            block known mistakes live in Claude Code, and sync when a session ends
  orchestra-review holdout enable          opt-in: withhold each lesson from some sessions at random, to measure it
  orchestra-review effect                  what the holdout shows: mistake rate when a lesson was shown or withheld
  orchestra-review login                   optional: sign in with GitHub, to have your approved rules on other computers
  orchestra-review push | pull             save approved rules to the account; propose the account's rules here
  orchestra-review account | logout        who is signed in; sign this computer out
  orchestra-review share > mine.json       counts and scrubbed causes only, safe to send to someone else
  orchestra-review combine a.json b.json   which mistakes recur for how many people
  orchestra-review telemetry [on|off]      the weekly anonymous usage ping (no log content); see its status"""
import argparse
import importlib.metadata
from datetime import datetime,timedelta,timezone
import json
import os
import re
import sys

from . import claude_code,codex,opencode
from .fixes import fix_id,suggest
from . import account,drafts,effect,holdout,hooks,share,telemetry
from . import state as st
from .instructions import apply,global_files,norm
from .sync import approve,covered,place,record,reject,sync,undo,spread
from .report import build,mistakes,render


def version():
    try: return importlib.metadata.version('orchestra-review')
    except importlib.metadata.PackageNotFoundError: return 'unknown'


def since(value):
    if value=='all': return None
    match=re.fullmatch(r'(\d+)([dh])',value)
    if not match: raise argparse.ArgumentTypeError('use a number of days or hours, such as 30d or 12h, or all')
    amount=int(match.group(1))
    return datetime.now(timezone.utc)-(timedelta(days=amount) if match.group(2)=='d' else timedelta(hours=amount))


def collect(args):
    sessions=[]
    if args.source in ('all','claude-code'): sessions+=claude_code.load(args.claude_dir)
    if args.source in ('all','codex'): sessions+=codex.load(args.codex_dir)
    if args.source in ('all','opencode'):
        for path in args.opencode_export: sessions+=opencode.load_exports(path)
        if not args.opencode_export:
            for directory in args.opencode_project or ['.']: sessions+=opencode.load_project(directory)
    if args.since: sessions=[s for s in sessions if s.ended and s.ended>=args.since]
    if args.session: sessions=[s for s in sessions if s.id.startswith(args.session)]
    return [s for s in sessions if s.steps]


def sources(parser,local_model=True):
    parser.add_argument('--source',choices=['all','claude-code','codex','opencode'],default='all')
    parser.add_argument('--since',type=since,default=None,help='only sessions active within this window, such as 30d (default: all)')
    parser.add_argument('--claude-dir',default=claude_code.default_root(),help='Claude Code projects directory')
    parser.add_argument('--codex-dir',default=codex.default_root(),help='Codex CLI sessions directory')
    parser.add_argument('--opencode-project',action='append',help='project directory whose OpenCode sessions to read; repeatable')
    parser.add_argument('--opencode-export',action='append',default=[],help='OpenCode export file or directory of them; repeatable')
    parser.add_argument('--session',help='only sessions whose id starts with this')
    if not local_model: return
    parser.add_argument('--model',help='local Ollama model that drafts a line when no rule matches, such as qwen3:4b')
    parser.add_argument('--model-url',default=os.environ.get('OLLAMA_HOST','http://127.0.0.1:11434'))


def settings_file():
    """Claude Code's user settings, next to its global instruction file (so $CLAUDE_CONFIG_DIR is respected)."""
    return str(global_files()['claude-code'].parent/'settings.json')


def main(argv=None):
    argv=sys.argv[1:] if argv is None else argv
    commands={'apply':apply_main,'share':share_main,'combine':combine_main,'sync':sync_main,'undo':undo_main,'hook':hook_main,
              'telemetry':telemetry_main,'pending':pending_main,'approve':approve_main,'reject':reject_main,'mode':mode_main,
              'holdout':holdout_main,'effect':effect_main,'draft':draft_main,'drafting':drafting_main,
              **{name:account_main for name in ('login','logout','account','push','pull')}}
    if argv[:1] and argv[0] in commands: return commands[argv[0]](argv if commands[argv[0]] is account_main else argv[1:])
    parser=argparse.ArgumentParser(prog='orchestra-review',description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--version',action='version',version=f'orchestra-review {version()}')
    sources(parser)
    parser.add_argument('--instructions',action='append',default=[],help='extra instruction file to measure fixes in; repeatable')
    parser.add_argument('--top',type=int,default=10)
    parser.add_argument('--json',action='store_true',help='print the full result as JSON')
    parser.add_argument('--public',action='store_true',help='scrub paths, file names, URLs and emails from the output, for screenshots')
    args=parser.parse_args(argv)
    data=build(collect(args),top=args.top,model=args.model,model_url=args.model_url,instruction_files=args.instructions,public=args.public)
    if args.json: print(json.dumps(data,indent=2))
    else:
        installed=hooks.installed(settings_file()) if data['by_source'].get('claude-code') else None
        print(render(data,hook_installed=installed))
        st.mark_report()
    telemetry.maybe_ping(data['by_source'])
    return 0


def apply_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review apply',
                                   description='Append suggested lines to an instruction file, each with a dated marker.')
    parser.add_argument('ids',nargs='+',help='fix ids from the report')
    parser.add_argument('--to',required=True,help='instruction file, such as ~/.claude/CLAUDE.md or ./AGENTS.md')
    parser.add_argument('--include-drafted',action='store_true',
                        help='also write lines drafted by a model; by default only rule-based lines are written')
    sources(parser)
    args=parser.parse_args(argv)
    fixes,keys,wide={},{},{}
    sessions=collect(args)
    by_id={(s.source,s.id):s for s in sessions}
    for key,hits,members in mistakes(sessions,known=set(st.load()['fixes'])):
        fix=suggest(key,hits,args.model,args.model_url,projects={by_id[h].project for h in hits if h in by_id});count=spread(hits,by_id)
        for member in members: fixes[fix_id(member)]=fix;keys[fix_id(member)]=key;wide[fix_id(member)]=count  # an id from any wording finds it
    chosen=[]
    for fid in args.ids:
        fix=fixes.get(fid)
        if not fix or not fix.line: print(f'{fid}: no suggested line for this id',file=sys.stderr);return 1
        if fix.source=='model' and not args.include_drafted:
            print(f'{fid}: drafted by a model; review it and pass --include-drafted to write it',file=sys.stderr);return 1
        chosen.append(fix)
    path=os.path.expanduser(args.to)
    state=st.load()
    if holdout.delivers(state,path):  # writing the line into the file would show it to the sessions meant to go without
        written=[fix.id for fix in chosen if not covered(state,path,{fix.id},norm(fix.line))]
        for fix in chosen:
            if fix.id in written: place(state,fix,keys[fix.id],path,'manual')
        where=f'the SessionStart hook (holdout is on; not written to {path})'
    else:
        written=apply(path,chosen);where=path
        for fix in chosen:
            record(state,fix,keys[fix.id],path,'manual')
            if fix.id in written: st.log(state,'added',fix.id,path,fix.line)
    for fix in chosen:
        entry=state['fixes'].get(fix.id)
        if entry: entry['projects']=max(wide[fix.id],entry.get('projects') or 0)
    st.save(state)
    for fix in chosen: print(('added   ' if fix.id in written else 'present ')+f'[{fix.id}] {fix.line}')
    print(f'→ {where}')
    return 0


def sync_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review sync',description='Find rule-based lines for mistakes seen in 3 or more '
                                   'sessions, retire lines whose fact no longer holds, and respect lines you removed. In review '
                                   'mode new lines are proposed for `approve`; in auto mode they are written at once.')
    parser.add_argument('--dry-run',action='store_true',help='show what would change without writing anything')
    parser.add_argument('--global-only',action='store_true',help="only write to each agent's global instruction file, never to a project's")
    how=parser.add_mutually_exclusive_group()
    how.add_argument('--auto',dest='mode',action='store_const',const='auto',help='this run only: write new lines without review')
    how.add_argument('--review',dest='mode',action='store_const',const='review',help='this run only: propose new lines, write none')
    sources(parser)
    args=parser.parse_args(argv)
    sessions=collect(args)
    state=st.load()
    mode,origin=st.mode(state,args.mode)
    changes=sync(sessions,state,dry_run=args.dry_run,global_only=args.global_only,mode=args.mode)
    for action,fid,path,detail in changes: print(f'{action:<16} [{fid}] {path}' + (f' — {detail}' if detail else ''))
    if not changes: print('Nothing to change.')
    if drafts.enabled(state):  # only here, where a person ran sync: the SessionEnd hook calls sync() and never drafts
        cfg=drafts.config(state)
        try:
            rows,left=drafts.run(sessions,state,limit=cfg.get('limit',drafts.DEFAULT_LIMIT),dry_run=args.dry_run,global_only=args.global_only)
            if rows: print('Drafting is on:\n'+drafts.render(rows,left,args.dry_run))
            if not args.dry_run: st.save(state)
        except drafts.DraftError as error: print(f'Drafting is on, but no draft was made: {error}',file=sys.stderr)
    waiting=len(state['pending'])
    if waiting: print(f"{waiting} proposed {'line is' if waiting==1 else 'lines are'} waiting: orchestra-review pending")
    if origin=='legacy':
        print('This install is from before review mode, so sync still writes lines without asking. '
              'To review them first: orchestra-review mode review',file=sys.stderr)
    telemetry.maybe_ping({s.source for s in sessions})
    return 0


def undo_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review undo',description='Remove a line and never add it back automatically.')
    parser.add_argument('id')
    args=parser.parse_args(argv)
    removed=undo(args.id)
    print(f'removed [{args.id}] from {", ".join(removed)}' if removed else f'[{args.id}] was not in any known instruction file; it will not be added automatically')
    return 0


def hook_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review hook',description='Claude Code hooks.')
    parser.add_argument('action',choices=['install','uninstall',hooks.PRE,hooks.END,hooks.START,hooks.SUBAGENT])
    parser.add_argument('--settings',default=settings_file(),help='Claude Code settings file')
    sources(parser)
    args=parser.parse_args(argv)
    if args.action==hooks.PRE: return hooks.pre_tool_use()
    if args.action==hooks.END: return hooks.session_end(lambda:collect(args))
    if args.action==hooks.START: return hooks.session_start()
    if args.action==hooks.SUBAGENT: return hooks.subagent_start()
    if args.action=='install':
        hooks.install(args.settings)
        print(f'Installed the PreToolUse, SessionEnd, SessionStart and SubagentStart hooks in {args.settings} (original saved as {args.settings}.bak).')
        print('The SessionStart and SubagentStart hooks do nothing unless you turn the holdout on.')
        print('Run `orchestra-review sync` once so the hook knows which mistakes to block.')
        telemetry.maybe_ping({'claude-code'})
        return 0
    state=st.load()
    if holdout.enabled(state):  # without the hook nothing would deliver the lessons, so they go back into the file first
        restored=holdout.disable(state);st.save(state)
        print(f'Turned the holdout off and wrote {len(restored)} lesson(s) back into {holdout.claude_file()}.')
    print('Removed the orchestra-review hooks.' if hooks.uninstall(args.settings) else 'No orchestra-review hooks were installed.')
    return 0


def pending_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review pending',description='Proposed lines waiting for review, with their evidence.')
    parser.add_argument('--json',action='store_true')
    parser.add_argument('--all',action='store_true',help='also list model drafts that did not become a proposal: rejected by the guardrails, declined or failed')
    args=parser.parse_args(argv)
    state=st.load();pending=state['pending']
    if args.json: print(json.dumps({'pending':pending,'drafts':state['drafts']} if args.all else pending,indent=2));return 0
    if args.all and state['drafts']:
        show_pending(pending) if pending else print('Nothing is waiting for review.')
        show_drafts(state['drafts']);return 0
    if not pending: print('Nothing is waiting for review.')
    else: show_pending(pending)
    if state['drafts']: print(f"\n{len(state['drafts'])} model draft(s) did not become a proposal (rejected, declined or failed): orchestra-review pending --all")
    return 0


def show_pending(pending):
    print(f"{len(pending)} proposed {'line' if len(pending)==1 else 'lines'}. Nothing is written until you approve it.")
    day=lambda value:(value or 'unknown')[:10]
    for fid,p in pending.items():
        print(f"\n[{fid}] {p['line']}")
        if p.get('source')=='llm':
            print(f"  LLM-DRAFTED by {p.get('model')}, not a built-in rule. It passed pattern checks only; read it as untrusted text.")
            if p.get('forced'): print(f"  FORCED past the guardrails, which rejected it: {'; '.join(p.get('guardrail_reasons') or [])}")
            saw=p.get('model_saw') or {}
            print(f"  the model's claims (unchecked): applies when: {p.get('applies_when')} · why: {p.get('rationale')} · confidence: {p.get('confidence')}")
            print(f"  the model saw: {json.dumps({k:saw.get(k) for k in ('error','examples','sessions','failures','agents','os')})}")
        if p.get('source')=='account': print('  FROM YOUR ACCOUNT, approved on another computer. Read it before approving: it will be an instruction to your agents.')
        if p.get('source')=='account' and p.get('fact'):
            print(f"  it rests on: {' · '.join([p['fact']['type'],*(v for k,v in p['fact'].items() if k!='type')])} (while that is true, the hook can block calls that would fail because of it)")
        if not p.get('sessions'):  # nothing on this computer backs it yet
            print(f"  rule: {p.get('rule')} · would go to: {', '.join(p.get('targets') or [])}");continue
        print(f"  rule: {p.get('rule')} · {p.get('sessions')} sessions, {p.get('failures')} failures · "
              f"{', '.join(p.get('sources') or [])} · first {day(p.get('first_seen'))}, last {day(p.get('last_seen'))}")
        print(f"  error: {p.get('example')}")
        if p.get('command'): print(f"  from:  {p['command']}")
        print(f"  would go to: {', '.join(p.get('targets') or [])}")
    print('\norchestra-review approve <id>   (or --all; LLM-drafted lines and lines from your account only by id)\norchestra-review reject <id>')


def show_drafts(found):
    print(f"\n{len(found)} model {'draft' if len(found)==1 else 'drafts'} that did not become a proposal:")
    for fid,d in found.items():
        saw=d.get('model_saw') or {}
        print(f"\n[{fid}] {d.get('status')} · {d.get('model')} · {(d.get('at') or '')[:10]} — {saw.get('error')}")
        if d.get('status')=='rejected':
            print(f"  drafted line (untrusted, NOT proposed): {drafts.printable(d.get('line'),400)}")
            for reason in d.get('reasons') or []: print(f'  guardrail: {reason}')
            print(f'  to write it anyway: orchestra-review approve {fid} --force   (logged)')
        elif d.get('status')=='declined': print(f"  the model declined: {d.get('no_lesson_reason') or 'no reason given'}")
        elif d.get('status')=='present': print('  that line is already in place')
        else: print(f"  failed: {d.get('error')}; the next `draft` tries again")


def approve_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review approve',description='Write proposed lines, exactly as sync in auto mode would.')
    parser.add_argument('ids',nargs='*',help='ids from `orchestra-review pending`')
    parser.add_argument('--all',action='store_true',help='approve every pending rule-based line; LLM-drafted lines and lines from your account must be named by id')
    parser.add_argument('--force',action='store_true',help='also write a model draft the guardrails rejected; needs its id, and is logged')
    args=parser.parse_args(argv)
    state=st.load()
    if args.force and (args.all or not args.ids): print('--force needs the id of each draft; it never applies to --all.',file=sys.stderr);return 1
    named={'llm':'LLM-drafted','account':'account'}  # not from a rule and logs on this computer, so each is read and named
    byhand=[i for i,p in state['pending'].items() if p.get('source') in named]
    ids=[i for i in state['pending'] if i not in byhand] if args.all else args.ids
    for source,word in named.items() if args.all else ():
        left=[i for i in byhand if state['pending'][i]['source']==source]
        if left: print(f"{len(left)} {word} {'line is' if len(left)==1 else 'lines are'} left for you to approve by id: {' '.join(left)}",file=sys.stderr)
    if not ids:
        if not args.all: print('Give an id from `orchestra-review pending`, or --all.',file=sys.stderr);return 1
        if not byhand: print('Nothing is waiting for review.',file=sys.stderr)
        return 0
    failed=0
    for fid in ids:
        refused=state['drafts'].get(fid) if fid not in state['pending'] else None
        if refused and refused.get('status')=='rejected':
            if not args.force:
                print(f"{fid}: the guardrails rejected this draft ({'; '.join(refused.get('reasons') or [])}). "
                      'Read it with `orchestra-review pending --all`; `approve ID --force` writes it anyway and is logged.',file=sys.stderr);failed=1;continue
            if drafts.force(fid,state) is None: print(f'{fid}: this draft cannot be written to an instruction file, even with --force',file=sys.stderr);failed=1;continue
            print(f'forced   [{fid}] past the guardrails; logged')
        line=(state['pending'].get(fid) or {}).get('line')
        outcome,files=approve(fid,state)
        if outcome is None: print(f'{fid}: not waiting for review',file=sys.stderr);failed=1
        elif outcome=='stale': print(f'dropped  [{fid}] its fact is no longer true on this machine')
        elif outcome=='present': print(f'present  [{fid}] {line}')
        else:
            where=[f'the SessionStart hook (holdout; not written to {f})' if holdout.delivers(state,f) else f for f in files]
            print(f"added    [{fid}] {line}\n→ {', '.join(where)}")
    st.save(state)
    return failed


def reject_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review reject',description='Drop a proposed line. It is proposed again only if '
                                   'the mistake happens in a session that starts after the rejection.')
    parser.add_argument('ids',nargs='+')
    args=parser.parse_args(argv)
    state=st.load();failed=0
    for fid in args.ids:
        if reject(fid,state): print(f'rejected [{fid}]')
        else: print(f'{fid}: not waiting for review',file=sys.stderr);failed=1
    st.save(state)
    return failed


def mode_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review mode',description='review: sync proposes lines and you approve them. '
                                   'auto: sync writes lines itself. Without an argument, shows the current mode.')
    parser.add_argument('mode',nargs='?',choices=st.MODES)
    args=parser.parse_args(argv)
    state=st.load()
    if args.mode:
        state.setdefault('config',{})['mode']=args.mode
        st.log(state,'mode',None,None,args.mode);st.save(state)
    mode,origin=st.mode(state)
    why={'setting':'saved setting','environment':'from $ORCHESTRA_REVIEW_MODE','legacy':'this install is from before review mode; set it with `orchestra-review mode review`'}[origin]
    print(f'mode: {mode} ({why})')
    return 0


def account_main(argv):
    about={'login':'Sign this computer in with GitHub. Optional: everything else works without an account.',
           'logout':'Sign this computer out. Your rules stay in the account.','account':'Who is signed in on this computer.',
           'push':'Save the rules you approved here to your account.','pull':"Propose your account's rules here. Nothing is written until you approve it."}
    name=argv[0]
    parser=argparse.ArgumentParser(prog=f'orchestra-review {name}',description=about[name]+'\n\n'+account.__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    if name=='login': parser.add_argument('--name',default=account.computer(),help="what to call this computer on your account page (default: %(default)s)")
    if name=='push':
        parser.add_argument('ids',nargs='*',help='send only these rules, even if they were seen in only one project')
        parser.add_argument('--dry-run',action='store_true',help='print exactly what would be sent; send nothing')
        parser.add_argument('--yes',action='store_true',help='send without asking')
    args=parser.parse_args(argv[1:])
    try:
        if name=='login':
            print("An account holds your GitHub username and the rules you push. Never logs, prompts, commands or file paths.")
            print(f'Signed in as {account.login(args.name)}. Next: orchestra-review push, or pull')
        elif name=='logout':
            problem=account.logout();print('Signed out on this computer.')
            if problem: print(f'The account service still lists it ({problem}). Sign it out on the account page.',file=sys.stderr)
        elif name=='account':
            found=account.signed_in();print(f"Signed in as {found.get('login')} · {found['url']}/account")
        elif name=='push':
            return push_main(args)
        else:
            rows=account.fetch();state=st.load();proposed,skipped=account.propose(rows,state);st.save(state)
            for reason,count in skipped.items(): print(f'skipped  {count}: {reason}')
            if proposed: show_pending({i:state['pending'][i] for i in proposed})
            else: print('Nothing new for this computer.')
    except account.AccountError as error: print(error,file=sys.stderr);return 1
    except KeyboardInterrupt: print('\nStopped.',file=sys.stderr);return 130
    return 0


def push_main(args):
    state=st.load();unknown=[i for i in args.ids if i not in state['fixes']]
    if unknown: print(f"Not approved on this computer: {' '.join(unknown)}",file=sys.stderr);return 1
    lessons,single,other=account.outgoing(state,args.ids)
    if args.dry_run: print(json.dumps({'lessons':lessons},indent=2))
    elif lessons:
        account.signed_in()
        for l in lessons: print(f"[{l['id']}] {l['line']}")
        try: agreed=args.yes or input(f"Send {'this rule' if len(lessons)==1 else f'these {len(lessons)} rules'} to your account? [y/N] ").strip().lower() in ('y','yes')
        except EOFError: agreed=False;print()
        if agreed: account.push(lessons);print('Saved.')
        else: print('Nothing was sent.')
    else: account.signed_in();print('No rules to send.')
    if single:
        print("\nLeft out: not seen in more than one project so far, so the name in it may be private. To send one anyway: orchestra-review push <id>",file=sys.stderr)
        for fid in single: print(f"  [{fid}] {state['fixes'][fid]['line']}",file=sys.stderr)
    if other: print(f"{other} more left out: not a built-in rule in its original wording, or already from your account.",file=sys.stderr)
    return 0


def draft_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review draft',description=drafts.__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--limit',type=int,default=drafts.DEFAULT_LIMIT,help=f'most drafts to ask for in this run (default {drafts.DEFAULT_LIMIT}, never more than {drafts.MAX_LIMIT})')
    parser.add_argument('--model',help=f'Claude model id (default: the saved setting, else {drafts.DEFAULT_MODEL})')
    parser.add_argument('--dry-run',action='store_true',help='print exactly what would be sent and where a proposal would go; send nothing')
    parser.add_argument('--timeout',type=float,default=drafts.TIMEOUT,help='seconds to wait for each reply')
    parser.add_argument('--retry',action='store_true',help='draft again for mistakes whose earlier draft was rejected or declined')
    parser.add_argument('--global-only',action='store_true',help="only propose for each agent's global instruction file, never a project's")
    sources(parser,local_model=False)
    args=parser.parse_args(argv)
    if args.limit<1: parser.error('--limit must be at least 1')
    sessions=collect(args)
    state=st.load()
    try: rows,left=drafts.run(sessions,state,limit=args.limit,model=args.model,dry_run=args.dry_run,global_only=args.global_only,retry=args.retry,timeout=args.timeout)
    except drafts.DraftError as error: print(error,file=sys.stderr);return 1
    print(drafts.render(rows,left,args.dry_run))
    if args.dry_run:
        if rows: print(f"Nothing was sent. Without --dry-run this is {len(rows)} request(s) to {args.model or drafts.config(state).get('model') or drafts.DEFAULT_MODEL}.")
        return 0
    st.save(state)
    waiting=sum(r['status']=='proposed' for r in rows);refused=sum(r['status']=='rejected' for r in rows)
    if waiting: print(f"{waiting} drafted {'line is' if waiting==1 else 'lines are'} waiting for your review and nothing was written: orchestra-review pending")
    if refused: print(f"{refused} {'draft was' if refused==1 else 'drafts were'} rejected by the guardrails: orchestra-review pending --all")
    return 1 if rows and all(r['status']=='error' for r in rows) else 0


def drafting_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review drafting',description='on: when you run `sync` yourself, it also asks a Claude '
                                   'model to draft lessons for recurring mistakes no rule covers (needs $ANTHROPIC_API_KEY). Drafts are '
                                   'proposals only. off (the default): `sync` never contacts a model. No hook ever drafts.')
    parser.add_argument('setting',nargs='?',choices=['on','off'])
    parser.add_argument('--model',help=f'Claude model id to save (default {drafts.DEFAULT_MODEL})')
    parser.add_argument('--limit',type=int,help=f'most drafts per sync (default {drafts.DEFAULT_LIMIT}, never more than {drafts.MAX_LIMIT})')
    args=parser.parse_args(argv)
    if args.limit is not None and not 1<=args.limit<=drafts.MAX_LIMIT: parser.error(f'--limit must be between 1 and {drafts.MAX_LIMIT}')
    state=st.load()
    if args.setting or args.model or args.limit:
        cfg=dict(drafts.config(state))
        if args.setting: cfg['enabled']=args.setting=='on'
        if args.model: cfg['model']=args.model
        if args.limit: cfg['limit']=args.limit
        state.setdefault('config',{})['drafting']=cfg
        st.log(state,'drafting',None,None,json.dumps(cfg,sort_keys=True));st.save(state)
    cfg=drafts.config(state)
    print(f"drafting: {'on' if drafts.enabled(state) else 'off'} · model {cfg.get('model') or drafts.DEFAULT_MODEL} · at most {cfg.get('limit',drafts.DEFAULT_LIMIT)} per sync"
          + (' · ANTHROPIC_API_KEY is not set' if drafts.enabled(state) and not os.environ.get('ANTHROPIC_API_KEY') else ''))
    return 0


def holdout_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review holdout',description=holdout.__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action',nargs='?',choices=['enable','disable','status'],default='status')
    parser.add_argument('--fraction',type=float,help=f'share of sessions each lesson is withheld from (default {holdout.DEFAULT_FRACTION})')
    parser.add_argument('--settings',default=settings_file(),help='Claude Code settings file')
    args=parser.parse_args(argv)
    if args.fraction is not None and not 0<args.fraction<1: parser.error('--fraction must be between 0 and 1')
    state=st.load();path=holdout.claude_file()
    if args.action=='enable':
        hooks.install(args.settings)  # without the SessionStart hook no session would get the lessons at all
        moved,copy=holdout.enable(state,args.fraction);st.save(state)
        print(f"Holdout on: each lesson is withheld from about {holdout.config(state)['fraction']:.0%} of Claude Code sessions, chosen by hash.")
        print(f'Moved {len(moved)} orchestra-review line(s) out of {path}' + (f' (backup: {copy}).' if copy else '.'))
        print(f'The SessionStart hook in {args.settings} now adds them to each session (original settings saved as {args.settings}.bak).')
        print('A session that has a lesson withheld can make the mistake it would have prevented, and is not blocked from it.')
        print('Codex and OpenCode instruction files are unchanged. Results: orchestra-review effect. Undo: orchestra-review holdout disable')
    elif args.action=='disable':
        if not holdout.enabled(state): print('The holdout is not on.');return 0
        restored=holdout.disable(state);st.save(state)
        print(f'Holdout off. Wrote {len(restored)} lesson(s) back into {path}. The assignment log is kept.')
    else:
        cfg=holdout.config(state)
        if not holdout.enabled(state): print('holdout: off');return 0
        print(f"holdout: on since {cfg.get('since')}, withholding {cfg.get('fraction'):.0%} · {len(holdout.lessons(state))} lesson(s) delivered by the hook · "
              f"{sum(1 for a in st.assignments() if a['id'])} assignments logged in {st.home()/'assignments.jsonl'}")
        if not hooks.has(args.settings,'SessionStart'): print(f'WARNING: no SessionStart hook in {args.settings}, so no session is getting the lessons. Run: orchestra-review hook install')
        elif not hooks.has(args.settings,'SubagentStart'): print(f'WARNING: no SubagentStart hook in {args.settings}, so subagents are not getting the lessons. Run: orchestra-review hook install')
    return 0


def effect_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review effect',description=effect.__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--min-sessions',type=int,default=effect.MIN_ARM,help='sessions needed in each group before a verdict is given')
    parser.add_argument('--json',action='store_true')
    sources(parser)
    args=parser.parse_args(argv)
    state=st.load()
    data=effect.measure(collect(args),state,args.min_sessions)
    print(json.dumps(data,indent=2) if args.json else effect.render(data,holdout.enabled(state)))
    return 0



def telemetry_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review telemetry',description=telemetry.__doc__,
                                   formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action',nargs='?',choices=['on','off','status'],default='status')
    args=parser.parse_args(argv)
    if args.action in ('on','off'): telemetry.set_enabled(args.action=='on')
    print(f'telemetry: {telemetry.status()}')
    return 0


def share_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review share',
                                   description='Print a share (JSON) on stdout and a preview of everything in it on stderr.')
    sources(parser)
    args=parser.parse_args(argv)
    data=share.summary(collect(args))
    print(share.preview(data),file=sys.stderr)
    print(json.dumps(data,indent=2))
    return 0


def combine_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review combine',description='Combine shares from several people.')
    parser.add_argument('files',nargs='+')
    parser.add_argument('--json',action='store_true')
    args=parser.parse_args(argv)
    try: data=share.combine(share.load(args.files))
    except (OSError,ValueError) as error: print(error,file=sys.stderr);return 1
    print(json.dumps(data,indent=2) if args.json else share.render_combined(data))
    return 0


if __name__=='__main__': sys.exit(main())
