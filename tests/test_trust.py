"""The things that make a user distrust a tool that writes into their instruction files: a line added twice, a line
that flaps in and out, and a machine-wide line about the project's own code."""
from datetime import datetime,timedelta,timezone
import io
import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).parents[1]))

from orchestra_review import facts,hooks
from orchestra_review import state as st
from orchestra_review.detectors import signature
from orchestra_review.fixes import fix_id,suggest
from orchestra_review.instructions import markers
from orchestra_review.model import Session,Step
from orchestra_review.report import build,mistakes,render
from orchestra_review.sync import sync


@pytest.fixture(autouse=True)
def isolated(tmp_path,monkeypatch):
    for name,folder in (('ORCHESTRA_REVIEW_HOME','state'),('CLAUDE_CONFIG_DIR','claude'),('XDG_CONFIG_HOME','config'),('CODEX_HOME','codex')):
        monkeypatch.setenv(name,str(tmp_path/folder))
    monkeypatch.setenv('SHELL','/bin/zsh')
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:None)
    facts._modules.clear()
    monkeypatch.setattr(facts,'module_missing',lambda name:True)
    return tmp_path


def session(sid,error,command,project='/work/a',day=1,hour=0):
    s=Session(source='claude-code',id=sid,project=project,started=datetime(2026,11,day,hour,tzinfo=timezone.utc))
    s.steps.append(Step(index=1,tool='Bash',kind='shell',target=command,ok=False,error=error))
    return s


def globs(n,day=1):
    """The same zsh mistake, worded differently each time because the glob differs."""
    names='abcdefghij'
    return [session(f'g{day}-{i}',f'(eval):1: no matches found: /tmp/{names[i]}{day}/*.md',f'ls /tmp/{names[i]}{day}/*.md',day=day) for i in range(n)]


def test_one_mistake_in_different_words_is_counted_and_added_once(isolated):
    sessions=globs(3)
    assert len({signature(s.steps[0]) for s in sessions})==3  # three wordings, none reaching 3 sessions alone
    groups=mistakes(sessions)
    assert len(groups)==1 and len(groups[0][1])==3
    changes=sync(sessions)
    claude=isolated/'claude'/'CLAUDE.md'
    assert [c[0] for c in changes]==['added'] and len(markers(claude))==1
    assert sync(globs(4,day=2))==[]  # new wordings later: still the one line already there
    assert len(markers(claude))==1


def test_a_hand_removed_line_stays_removed_whatever_the_wording(isolated):
    sync(globs(3))
    claude=isolated/'claude'/'CLAUDE.md'
    claude.write_text('# mine\n')
    sync(globs(3))
    assert sync(globs(5,day=3))==[] and markers(claude)==[]


def test_a_retired_line_needs_new_evidence_to_come_back(isolated,monkeypatch):
    jq=lambda sid,day,hour=0:session(sid,'(eval):1: command not found: jq','jq . x.json',day=day,hour=hour)
    old=[jq(f'o{i}',1) for i in range(3)]
    sync(old)
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:'/usr/bin/'+name)
    assert [c[0] for c in sync(old)]==['retired']
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:None)  # the check flips back (another PATH, say)
    assert sync(old)==[]  # same old evidence: no flapping
    new=jq('new',1);new.started=datetime.now(timezone.utc)+timedelta(hours=1)
    later=old+[new]  # a session that started after the retirement hits it again
    assert [c[0] for c in sync(later)]==['added']


def test_the_projects_own_module_gets_no_machine_wide_line(isolated):
    repo=isolated/'tool';(repo/'tool_pkg').mkdir(parents=True);(repo/'tool_pkg'/'__init__.py').write_text('')
    error="ModuleNotFoundError: No module named 'tool_pkg'"
    inside=[session(f'p{i}',error,'python3 -c "import tool_pkg"',project=str(repo)) for i in range(3)]
    elsewhere=[session(f'c{i}',error,f'cd {repo} && python3 -c "import tool_pkg"',project='/somewhere/else') for i in range(3)]
    for sessions in (inside,elsewhere):
        assert sync(sessions)==[]
        key,hits,_=mistakes(sessions)[0]
        fix=suggest(key,hits,projects={s.project for s in sessions})
        assert fix.line is None and "project's own code" in fix.note
    other=[session(f'x{i}',"ModuleNotFoundError: No module named 'fitz'",'python3 -c "import fitz"') for i in range(3)]
    assert [c[0] for c in sync(other)]==['added']  # a third-party module still gets its line


def test_stack_frames_are_not_mistakes():
    for line in ('at <anonymous>:3:7','at <anonymous>:12:5 (3 completed, 2 remaining)','at foo (/x/y.js:3:9)'):
        assert signature(Step(index=1,tool='Bash',kind='shell',target='node x',ok=False,error='Error: boom\n'+line)) is None


def test_module_checks_ignore_an_active_virtualenv(isolated,monkeypatch,tmp_path):
    seen={}
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:seen.setdefault('path',path) and None)
    monkeypatch.setenv('VIRTUAL_ENV',str(tmp_path/'venv'))
    monkeypatch.setenv('PATH',os.pathsep.join([str(tmp_path/'venv'/'bin'),'/usr/bin']))
    facts.default_python()
    assert seen['path']=='/usr/bin'


def test_report_leads_with_fixes_and_says_what_to_do_next(isolated):
    sessions=globs(3)+[session(f'r{i}','Error: Tab 5 is not in the group','tab',day=2) for i in range(2)]
    text=render(build(sessions),hook_installed=False)
    assert text.index('with a one-line fix')<text.index('without a rule')
    assert 'orchestra-review sync' in text and 'orchestra-review hook install' in text
    sync(sessions)
    text=render(build(sessions),hook_installed=True)
    assert 'all applied' in text and '(in CLAUDE.md since' in text and 'Next:' not in text


def test_report_explains_empty_and_early_states(isolated):
    assert 'No agent sessions found' in render(build([]))
    text=render(build([session('only','boom: something odd happened','x')]))
    assert 'No mistake has repeated' in text and 'Run this again' in text


def test_the_hook_ledger_shows_up_in_the_next_report(isolated,monkeypatch):
    sync([session(f'e{i}','(eval):1: == not found','echo ====') for i in range(3)])
    out=io.StringIO()
    hooks.pre_tool_use(io.StringIO(json.dumps({'tool_name':'Bash','tool_input':{'command':'echo ===='}})),out)
    assert 'deny' in out.getvalue() and len(st.blocks())==1
    assert 'The hook has stopped 1 call' in render(build([session('x','boom: something odd happened','x')]))
    st.mark_report()
    assert 'Since your last report' in render(build([session('x','boom: something odd happened','x')]))


def test_global_only_never_writes_into_a_project(isolated):
    (isolated/'repo').mkdir();(isolated/'repo'/'CLAUDE.md').write_text('# project\n')
    sessions=[session(f'j{i}','(eval):1: command not found: jq','jq . x',project=str(isolated/'repo')) for i in range(3)]
    changes=sync(sessions,global_only=True)
    assert [c[2] for c in changes]==[str(isolated/'claude'/'CLAUDE.md')]
    assert (isolated/'repo'/'CLAUDE.md').read_text()=='# project\n'
