"""Glue between Archon and the orchestra-review command, for the scripts of this pack.

Archon stores a node's output and an attention item in its database and can route them to chat. So nothing here
passes on an example error or a command from a log: only the lesson line, counts, where the line came from
(a built-in rule or an LLM draft) and the file it would go to, with the home directory written as `~`.

Standard library only. Everything except `run` and `fail` is a pure function."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

REQUIREMENT='orchestra-review==0.4.0'  # the one place the version is pinned
OPTION_ID=re.compile(r'^[a-z0-9]+(-[a-z0-9]+)*$')  # Archon's kebab-case
PREFIX='lesson-'
NONE='none'
LABEL_LIMIT=160


def command(env=None):
    """How orchestra-review is started: $ORCHESTRA_REVIEW_CMD when set (for example the pipx install), else the
    pinned version through uv, which Archon needs for `runtime: uv` anyway."""
    custom=(os.environ if env is None else env).get('ORCHESTRA_REVIEW_CMD')
    return shlex.split(custom) if custom else ['uv','tool','run','--from',REQUIREMENT,'orchestra-review']


def run(*args,check=True):
    """stdout of one orchestra-review command. Its output is never copied into an error: `pending` and `sync`
    can quote commands from the logs."""
    try: done=subprocess.run([*command(),*args],capture_output=True,text=True)
    except OSError as error: fail(f'could not start {command()[0]} ({type(error).__name__})')
    if done.returncode and check: fail(f'`orchestra-review {args[0]}` exited with {done.returncode}')
    return done.stdout


def fail(what):
    print(f'{what}. Its output is not copied here, because it can quote your logs; run it in a terminal to see it. '
          f'This pack needs {REQUIREMENT}; set ORCHESTRA_REVIEW_CMD to use an install of your own.',file=sys.stderr)
    sys.exit(1)


def user_files(env=None,home=None):
    """The user-level instruction files this pack offers lessons for. A project's own file is left to the CLI:
    Archon usually runs in a worktree, and a line written in the main checkout may never reach it."""
    env=os.environ if env is None else env;home=Path(home or Path.home())
    claude=Path(env['CLAUDE_CONFIG_DIR']) if env.get('CLAUDE_CONFIG_DIR') else home/'.claude'
    codex=Path(env['CODEX_HOME']) if env.get('CODEX_HOME') else home/'.codex'
    return {str(claude/'CLAUDE.md'),str(codex/'AGENTS.md')}


def tilde(path,home=None):
    """The path with the home directory as `~`, so the user name stays out of Archon."""
    home=str(home or Path.home())
    return '~'+path[len(home):] if path==home or path.startswith(home+os.sep) else path


def option_id(fid):
    """Lesson ids are 8 hex characters and can start with a digit, so each is prefixed. None if it cannot be one."""
    return PREFIX+fid if isinstance(fid,str) and OPTION_ID.fullmatch(PREFIX+fid) else None


def lesson_id(option):
    return option[len(PREFIX):] if isinstance(option,str) and option.startswith(PREFIX) else None


def plain(text):
    return ' '.join(''.join(c if c.isprintable() else ' ' for c in str(text or '')).split())


def label(lesson):
    text=('[LLM draft] ' if lesson['source']=='llm' else '')+lesson['line']
    return text if len(text)<=LABEL_LIMIT else text[:LABEL_LIMIT-1].rstrip()+'…'


def does(lesson):
    origin='Drafted by an LLM, not a built-in rule' if lesson['source']=='llm' else f"Built-in rule `{lesson['rule']}`"
    return f"{origin} · {lesson['sessions']} sessions, {lesson['failures']} failures · writes to {', '.join(lesson['targets'])}"


def offer(pending,allowed=None,home=None):
    """What the attention wait shows, from `orchestra-review pending --json`: {count, skipped, summary, lessons,
    options}. A lesson is offered only when every file it would go to is a user-level one, and it was found on
    this computer: one from the person's account has no evidence here to show."""
    allowed=user_files(home=home) if allowed is None else set(allowed)
    lessons,skipped=[],0
    for fid,p in (pending or {}).items():
        targets=[str(t) for t in p.get('targets') or []]
        line=plain(p.get('line'))
        if not line or not targets or set(targets)-allowed or not option_id(fid) or p.get('source')=='account': skipped+=1;continue
        drafted=p.get('source')=='llm'
        lessons.append({'id':fid,'option':option_id(fid),'line':line,'source':'llm' if drafted else 'built-in',
                        'rule':'llm-draft' if drafted else plain(p.get('rule')) or 'other',
                        'sessions':count(p.get('sessions')),'failures':count(p.get('failures')),
                        'targets':[tilde(t,home) for t in targets]})
    drafted=sum(l['source']=='llm' for l in lessons)
    summary=f"{len(lessons)} proposed {'lesson is' if len(lessons)==1 else 'lessons are'} waiting"
    if lessons: summary+=f' ({len(lessons)-drafted} from built-in rules, {drafted} LLM-drafted)'
    if skipped: summary+=f'; {skipped} more would go to a project file or came from your account, and can only be reviewed with `orchestra-review pending`'
    options=[{'id':l['option'],'label':label(l),'does':does(l)} for l in lessons]
    options.append({'id':NONE,'label':'Approve none of these','does':'Writes nothing; every lesson stays pending.'})
    return {'count':len(lessons),'skipped':skipped,'summary':summary+'.','lessons':lessons,'options':options}


def count(value):
    return value if isinstance(value,int) and not isinstance(value,bool) else 0


def selected(decisions,lessons):
    """The offered lessons an answer chose. `none` wins over anything chosen with it, and an option that was not
    offered is ignored, so a wrong answer can only approve less."""
    decisions=[d for d in decisions or [] if isinstance(d,str)]
    if NONE in decisions or not decisions: return []
    return [l for l in lessons or [] if l.get('option') in decisions and lesson_id(l['option'])==l.get('id')]


def still_offered(chosen,pending,allowed=None,home=None):
    """(ids to approve, ids that changed). A lesson is approved only if it is still pending with the line and the
    target that were shown: an answer can come days after the question."""
    now={l['id']:l for l in offer(pending,allowed,home)['lessons']}
    same=lambda l:l['id'] in now and all(now[l['id']][k]==l.get(k) for k in ('line','targets'))
    return [l['id'] for l in chosen if same(l)],[l['id'] for l in chosen if not same(l)]


def outcomes(stdout):
    """{id: added|present|dropped} from what `orchestra-review approve` printed."""
    return {m[2]:m[1] for m in re.finditer(r'^(added|present|dropped)\s+\[([^\]]+)\]',stdout or '',re.M)}


def approval(chosen,changed,results,left):
    """The result of the approve node: {approved, changed, left_pending, summary}."""
    added=[i for i in chosen if results.get(i)=='added']
    settled=[i for i in chosen if results.get(i) in ('present','dropped')]
    failed=[i for i in chosen if i not in results]
    parts=[f"Approved {len(added)} {'lesson' if len(added)==1 else 'lessons'}"+(f": {', '.join(added)}" if added else '')]
    if settled: parts.append(f"{len(settled)} needed no write (already in place, or its fact is no longer true): {', '.join(settled)}")
    if failed: parts.append(f"{len(failed)} could not be approved; see `orchestra-review pending`: {', '.join(failed)}")
    if changed: parts.append(f"{len(changed)} changed since the question was asked and was not approved: {', '.join(changed)}")
    parts.append(f"{left} left pending" if left else 'nothing is left pending')
    return {'approved':added,'changed':changed,'left_pending':left,'summary':'. '.join(parts)+'.'}


def binding(name,env=None):
    """A `with:` value of the node. Archon passes it as INPUTS_<NAME>, a list or object as JSON text."""
    return json.loads((os.environ if env is None else env).get('INPUTS_'+name.upper()) or 'null')
