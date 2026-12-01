"""Find the mistakes your coding agents repeat across sessions. Your logs never leave this machine.

Reads Claude Code transcripts (~/.claude/projects), Codex CLI rollouts (~/.codex/sessions) and OpenCode
sessions for the given project directories (default: the current directory).

  orchestra-review                         report, with a suggested instruction line per recurring mistake
  orchestra-review apply ID --to FILE      append those lines to an instruction file, dated for later measurement
  orchestra-review sync                    propose rule-based lines for mistakes in 3+ sessions, retire lines whose fact changed
  orchestra-review pending                 the proposed lines waiting for your review, with their evidence
  orchestra-review approve ID|--all        write a proposed line; reject ID drops it
  orchestra-review mode [review|auto]      review (default for new installs) or let sync write lines itself
  orchestra-review undo ID                 remove a line and never add it back automatically
  orchestra-review hook install            block known mistakes live in Claude Code, and sync when a session ends
  orchestra-review holdout enable          opt-in: withhold each lesson from some sessions at random, to measure it
  orchestra-review effect                  what the holdout shows: mistake rate when a lesson was shown or withheld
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
from . import effect,holdout,hooks,share,telemetry
from . import state as st
from .instructions import apply,global_files,norm
from .sync import approve,covered,place,record,reject,sync,undo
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


def sources(parser):
    parser.add_argument('--source',choices=['all','claude-code','codex','opencode'],default='all')
    parser.add_argument('--since',type=since,default=None,help='only sessions active within this window, such as 30d (default: all)')
    parser.add_argument('--claude-dir',default=claude_code.default_root(),help='Claude Code projects directory')
    parser.add_argument('--codex-dir',default=codex.default_root(),help='Codex CLI sessions directory')
    parser.add_argument('--opencode-project',action='append',help='project directory whose OpenCode sessions to read; repeatable')
    parser.add_argument('--opencode-export',action='append',default=[],help='OpenCode export file or directory of them; repeatable')
    parser.add_argument('--session',help='only sessions whose id starts with this')
    parser.add_argument('--model',help='local Ollama model that drafts a line when no rule matches, such as qwen3:4b')
    parser.add_argument('--model-url',default=os.environ.get('OLLAMA_HOST','http://127.0.0.1:11434'))


def settings_file():
    """Claude Code's user settings, next to its global instruction file (so $CLAUDE_CONFIG_DIR is respected)."""
    return str(global_files()['claude-code'].parent/'settings.json')


def main(argv=None):
    argv=sys.argv[1:] if argv is None else argv
    commands={'apply':apply_main,'share':share_main,'combine':combine_main,'sync':sync_main,'undo':undo_main,'hook':hook_main,
              'telemetry':telemetry_main,'pending':pending_main,'approve':approve_main,'reject':reject_main,'mode':mode_main,
              'holdout':holdout_main,'effect':effect_main}
    if argv[:1] and argv[0] in commands: return commands[argv[0]](argv[1:])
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
    fixes,keys={},{}
    sessions=collect(args)
    projects={(s.source,s.id):s.project for s in sessions}
    for key,hits,members in mistakes(sessions,known=set(st.load()['fixes'])):
        fix=suggest(key,hits,args.model,args.model_url,projects={projects.get(h) for h in hits})
        for member in members: fixes[fix_id(member)]=fix;keys[fix_id(member)]=key  # an id from any wording finds it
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
    parser.add_argument('action',choices=['install','uninstall',hooks.PRE,hooks.END,hooks.START])
    parser.add_argument('--settings',default=settings_file(),help='Claude Code settings file')
    sources(parser)
    args=parser.parse_args(argv)
    if args.action==hooks.PRE: return hooks.pre_tool_use()
    if args.action==hooks.END: return hooks.session_end(lambda:collect(args))
    if args.action==hooks.START: return hooks.session_start()
    if args.action=='install':
        hooks.install(args.settings)
        print(f'Installed the PreToolUse, SessionEnd and SessionStart hooks in {args.settings} (original saved as {args.settings}.bak).')
        print('The SessionStart hook does nothing unless you turn the holdout on.')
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
    args=parser.parse_args(argv)
    pending=st.load()['pending']
    if args.json: print(json.dumps(pending,indent=2));return 0
    if not pending: print('Nothing is waiting for review.');return 0
    print(f"{len(pending)} proposed {'line' if len(pending)==1 else 'lines'}. Nothing is written until you approve it.")
    day=lambda value:(value or 'unknown')[:10]
    for fid,p in pending.items():
        print(f"\n[{fid}] {p['line']}")
        print(f"  rule: {p.get('rule')} · {p.get('sessions')} sessions, {p.get('failures')} failures · "
              f"{', '.join(p.get('sources') or [])} · first {day(p.get('first_seen'))}, last {day(p.get('last_seen'))}")
        print(f"  error: {p.get('example')}")
        if p.get('command'): print(f"  from:  {p['command']}")
        print(f"  would go to: {', '.join(p.get('targets') or [])}")
    print('\norchestra-review approve <id>   (or --all)\norchestra-review reject <id>')
    return 0


def approve_main(argv):
    parser=argparse.ArgumentParser(prog='orchestra-review approve',description='Write proposed lines, exactly as sync in auto mode would.')
    parser.add_argument('ids',nargs='*',help='ids from `orchestra-review pending`')
    parser.add_argument('--all',action='store_true',help='approve every pending line')
    args=parser.parse_args(argv)
    state=st.load()
    ids=list(state['pending']) if args.all else args.ids
    if not ids: print('Nothing is waiting for review.' if args.all else 'Give an id from `orchestra-review pending`, or --all.',file=sys.stderr);return 0 if args.all else 1
    failed=0
    for fid in ids:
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
              f"{len(st.assignments())} assignments logged in {st.home()/'assignments.jsonl'}")
        if not hooks.has(args.settings,'SessionStart'): print(f'WARNING: no SessionStart hook in {args.settings}, so no session is getting the lessons. Run: orchestra-review hook install')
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
