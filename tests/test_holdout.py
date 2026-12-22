"""The randomized holdout: assignment, the SessionStart hook, moving lines out of CLAUDE.md and back, and the statistics."""
from datetime import datetime,timezone
import io
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).parents[1]))

from orchestra_review import cli,effect,facts,holdout,hooks
from orchestra_review import state as st
from orchestra_review.fixes import fix_id
from orchestra_review.instructions import marked,markers
from orchestra_review.model import Session,Step
from orchestra_review.report import build,render
from orchestra_review.sync import approve,sync,undo

MISSING=('shell','(eval):#: command not found: jq')
FID=fix_id(MISSING)


@pytest.fixture(autouse=True)
def isolated(tmp_path,monkeypatch):
    for name,folder in (('ORCHESTRA_REVIEW_HOME','state'),('CLAUDE_CONFIG_DIR','claude'),('XDG_CONFIG_HOME','config'),('CODEX_HOME','codex')):
        monkeypatch.setenv(name,str(tmp_path/folder))
    monkeypatch.delenv('ORCHESTRA_REVIEW_MODE',raising=False)
    monkeypatch.setenv('SHELL','/bin/zsh')
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:None)
    facts._modules.clear()
    monkeypatch.setattr(facts,'module_missing',lambda name:True)
    return tmp_path


def session(sid,command='jq . x.json',error='(eval):1: command not found: jq',source='claude-code',day=1):
    s=Session(source=source,id=sid,project='/work/a',started=datetime(2026,11,day,tzinfo=timezone.utc))
    s.steps.append(Step(index=1,tool='Bash',kind='shell',target=command,ok=error is None,error=error))
    return s


def jq(n,source='claude-code'):
    return [session(f'{source[:2]}{i}',source=source) for i in range(n)]


def start(sid,source='startup',**extra):
    out=io.StringIO()
    payload={'session_id':sid,'transcript_path':f'/x/projects/p/{sid}.jsonl','cwd':'/work/a','hook_event_name':'SessionStart','source':source,**extra}
    assert hooks.session_start(io.StringIO(json.dumps(payload)),out)==0
    return json.loads(out.getvalue()) if out.getvalue() else None


def enabled(isolated,fraction=0.2,sessions=None):
    """Claude's and Codex's files each carry the jq line, plus a line of the user's own; then the holdout is turned on."""
    claude=isolated/'claude'/'CLAUDE.md';claude.parent.mkdir(parents=True,exist_ok=True)
    claude.write_text('# Mine\n\n- my own rule\n')
    sync(sessions or jq(3)+jq(3,'codex'),mode='auto')
    state=st.load()
    moved,copy=holdout.enable(state,fraction);st.save(state)
    return claude,moved,copy


def test_assignment_is_deterministic_salted_and_near_the_fraction():
    arms=[holdout.assign(f's{i}','abcd1234','salt',0.2) for i in range(5000)]
    assert arms==[holdout.assign(f's{i}','abcd1234','salt',0.2) for i in range(5000)]
    assert 0.17<arms.count('withheld')/5000<0.23
    assert arms!=[holdout.assign(f's{i}','abcd1234','other',0.2) for i in range(5000)]  # another install, another split
    assert arms!=[holdout.assign(f's{i}','ffff0000','salt',0.2) for i in range(5000)]  # lessons are assigned separately
    assert {holdout.assign('s','a','salt',0.0),holdout.assign('s','a','salt',1.0)}=={'shown','withheld'}


def test_the_output_is_what_claude_code_documents():
    assert holdout.session_start_output('text')=={'hookSpecificOutput':{'hookEventName':'SessionStart','additionalContext':'text'}}


def test_the_hook_is_silent_while_the_holdout_is_off(isolated):
    sync(jq(3),mode='auto')
    assert start('abc') is None and st.assignments()==[]
    out=io.StringIO()
    assert hooks.session_start(io.StringIO('not json'),out)==0 and out.getvalue()==''  # fails open


def test_enable_moves_only_marked_lines_and_keeps_a_backup(isolated):
    claude,moved,copy=enabled(isolated)
    assert [fid for fid,_ in moved]==[FID] and 'jq' in moved[0][1]
    assert claude.read_text()=='# Mine\n\n- my own rule\n'  # the marked line and its empty heading are gone, nothing else
    assert 'orchestra-review:'+FID in copy.read_text() and copy.parent==isolated/'state'/'backups'
    assert [fid for fid,_ in markers(isolated/'codex'/'AGENTS.md')]==[FID]  # Codex has no such hook: its file stays
    entry=st.load()['fixes'][FID]
    assert entry['held']==[str(claude)] and entry['files']==[str(isolated/'codex'/'AGENTS.md')]
    assert sync(jq(4)+jq(3,'codex'),mode='auto')==[] and sync(jq(4)+jq(3,'codex'),mode='review')==[]  # not written back, not flagged as removed by hand
    assert markers(claude)==[] and FID not in st.load()['suppressed']
    assert {'moved to hook','holdout enabled'}<={e['action'] for e in st.load()['log']}


def test_the_hook_shows_or_withholds_and_logs_every_assignment(isolated):
    enabled(isolated,fraction=0.5)
    seen={}
    for i in range(40):
        output=start(f'sess-{i}')
        seen[f'sess-{i}']='shown' if output else 'withheld'
        if output:
            context=output['hookSpecificOutput']['additionalContext']
            assert output['hookSpecificOutput']['hookEventName']=='SessionStart' and 'jq' in context and 'orchestra-review:' not in context.split('\n',1)[1]
    assert 8<list(seen.values()).count('withheld')<32
    log=st.assignments()
    assert len(log)==40 and {(a['session'],a['arm']) for a in log}==set(seen.items())
    assert all(a['id']==FID and a['transcript']==a['session'] and a['fraction']==0.5 and a['source']=='startup' and a['at'] for a in log)
    assert start('sess-0','resume') is not None if seen['sess-0']=='shown' else start('sess-0','resume') is None
    assert len(st.assignments())==41  # append-only


def test_a_session_keeps_its_arm_when_the_fraction_changes(isolated):
    enabled(isolated,fraction=0.5)
    before={f's{i}':bool(start(f's{i}')) for i in range(30)}
    state=st.load();state['config']['holdout']['fraction']=0.99;st.save(state)
    assert {f's{i}':bool(start(f's{i}','compact')) for i in range(30)}==before
    assert sum(bool(start(f'new{i}')) for i in range(30))<5


def test_withheld_sessions_are_not_blocked_either(isolated):
    enabled(isolated,fraction=0.5)
    arms={f's{i}':bool(start(f's{i}')) for i in range(20)}
    def blocked(sid):
        out=io.StringIO()
        hooks.pre_tool_use(io.StringIO(json.dumps({'session_id':sid,'tool_name':'Bash','tool_input':{'command':'jq . a.json'}})),out)
        return bool(out.getvalue())
    assert {sid:blocked(sid) for sid in arms}==arms
    assert blocked('a session that started before the holdout')  # no assignment: blocked as usual


def test_lessons_approved_during_the_holdout_go_to_the_hook_not_the_file(isolated):
    claude,_,_=enabled(isolated,fraction=0.01)
    globs=[session(f'g{i}',f'ls /tmp/{i}/*.md',f'(eval):1: no matches found: /tmp/{i}/*.md') for i in range(3)]
    sync(jq(3)+globs)
    state=st.load()
    gid=next(iter(state['pending']))
    assert approve(gid,state)==('added',[str(claude)])
    st.save(state)
    assert markers(claude)==[] and st.load()['fixes'][gid]['held']==[str(claude)]
    assert sync(jq(3)+globs)==[] and sync(jq(3)+globs,mode='auto')==[]
    shown=[start(f's{i}') for i in range(20)]
    assert any(o and 'glob' in o['hookSpecificOutput']['additionalContext'] and 'jq' in o['hookSpecificOutput']['additionalContext'] for o in shown)
    assert {a['id'] for a in st.assignments()}=={FID,gid}
    assert 'SessionStart hook' in render(build(jq(3)+globs))  # the report knows the lesson is in place
    assert undo(gid)==[f'{claude} (delivered by the SessionStart hook)'] and gid not in st.load()['fixes']


def test_a_stale_lesson_is_retired_from_the_hook(isolated,monkeypatch):
    claude,_,_=enabled(isolated,sessions=jq(3))
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:'/usr/bin/'+name)
    assert sync(jq(3),mode='auto')==[('retired',FID,str(claude),'`jq` is now installed')]
    assert holdout.lessons(st.load())==[] and start('s1') is None


def test_disable_puts_the_lines_back_with_their_original_time(isolated):
    claude,_,copy=enabled(isolated)
    original=marked(copy)[0]
    state=st.load()
    assert [fid for fid,_ in holdout.disable(state)]==[FID]
    st.save(state)
    assert marked(claude)==[original] and claude.read_text().startswith('# Mine\n\n- my own rule\n')
    assert claude.read_text().count('## Known environment mistakes')==1
    entry=st.load()['fixes'][FID]
    assert 'held' not in entry and str(claude) in entry['files'] and not holdout.enabled(st.load())
    assert start('abc') is None and sync(jq(3)+jq(3,'codex'),mode='auto')==[]


def test_the_commands_install_the_hook_and_refuse_to_strand_lessons(isolated,capsys):
    claude=isolated/'claude'/'CLAUDE.md'
    sync(jq(3),mode='auto')
    settings=isolated/'claude'/'settings.json'
    assert cli.main(['holdout'])==0 and 'holdout: off' in capsys.readouterr().out
    assert cli.main(['holdout','enable','--fraction','0.3'])==0
    out=capsys.readouterr().out
    assert 'Moved 1' in out and 'withheld' in out and 'Codex' in out
    assert hooks.has(settings,'SessionStart') and 'session-start' in settings.read_text() and markers(claude)==[]
    assert st.load()['config']['holdout']['fraction']==0.3 and len(st.load()['config']['holdout']['salt'])==32
    assert cli.main(['holdout','status'])==0 and 'withholding 30%' in capsys.readouterr().out
    assert cli.main(['hook','uninstall'])==0  # no hook would mean no lessons at all, so they go back into the file
    assert 'Turned the holdout off' in capsys.readouterr().out and [f for f,_ in markers(claude)]==[FID]
    assert cli.main(['holdout','disable'])==0 and 'not on' in capsys.readouterr().out
    with pytest.raises(SystemExit): cli.main(['holdout','enable','--fraction','1.5'])


def test_wilson_newcombe_and_fisher_match_published_values():
    low,high=effect.wilson(81,263)  # Newcombe (1998), worked example for a single proportion
    assert round(low,4)==0.2553 and round(high,4)==0.3662
    low,high=effect.newcombe(56,70,48,80)  # Newcombe (1998), method 10 worked example
    assert round(low,4)==0.0524 and round(high,4)==0.3339
    assert round(effect.fisher(3,4,1,4),4)==0.4857  # the lady tasting tea
    assert round(effect.fisher(1,10,11,14),5)==0.00276  # the usual 1,9 against 11,3 textbook table, two-sided
    assert effect.fisher(0,10,0,10)==1.0 and effect.fisher(5,10,5,10)==1.0
    assert effect.wilson(0,0)==(0.0,1.0)


def test_effect_says_too_few_before_it_says_anything(isolated):
    assert 'too few sessions' in effect.compare((0,9),(5,10))['verdict'] and effect.compare((0,9),(5,10))['p_value'] is None
    row=effect.compare((1,40),(8,10))
    assert row['verdict']=='fewer mistakes when shown' and row['interval'][1]<0 and row['p_value']<0.001
    assert effect.compare((8,10),(1,40))['verdict']=='more mistakes when shown'
    assert 'no clear difference' in effect.compare((3,20),(2,12))['verdict']


def test_effect_counts_by_arm_among_sessions_that_tried(isolated):
    enabled(isolated,fraction=0.5,sessions=jq(3))
    for i in range(80): start(f'e{i}')
    arms={a['session']:a['arm'] for a in st.assignments()}
    sessions=[]
    for i in range(80):
        sid=f'e{i}'
        if i%4==3: sessions.append(session(sid,'ls',None))  # never went near jq
        elif arms[sid]=='withheld' or i%8==0: sessions.append(session(sid))  # tried and failed
        else: sessions.append(session(sid,'which jq || echo none',None))  # tried, no mistake
    sessions+=[session('unassigned'),session('e1/agent-1'),session('e2',source='codex')]  # none of these count
    data=effect.measure(sessions+jq(3),st.load(),minimum=5)
    assert len(data['lessons'])==1
    row=data['lessons'][0]
    count=row['counts']
    assert row['id']==FID and count['shown']['assigned']+count['withheld']['assigned']==80
    assert count['shown']['tried']+count['withheld']['tried']==60
    assert count['withheld']['hit']==count['withheld']['tried'] and count['shown']['hit']<count['shown']['tried']
    assert row['among_tried']['verdict']=='fewer mistakes when shown' and row['among_tried']['difference']<0
    assert row['among_assigned']['withheld']['sessions']==count['withheld']['assigned']
    text=effect.render(data,True)
    assert 'Fisher exact p' in text and '95% interval' in text and "one person's sessions" in text and 'not purely random' in text
    assert 'too few sessions' in effect.render(effect.measure(sessions,st.load(),minimum=1000),True)
    assert cli.main(['effect','--source','claude-code','--claude-dir',str(isolated/'none')])==0


def test_effect_without_a_holdout_says_so(isolated,capsys):
    assert cli.main(['effect','--claude-dir',str(isolated/'none'),'--codex-dir',str(isolated/'none'),'--source','claude-code'])==0
    assert 'holdout is off' in capsys.readouterr().out


def subagent(sid):
    out=io.StringIO()
    payload={'session_id':sid,'transcript_path':f'/x/projects/p/{sid}.jsonl','hook_event_name':'SubagentStart','agent_id':'a1','agent_type':'Explore'}
    assert hooks.subagent_start(io.StringIO(json.dumps(payload)),out)==0
    return json.loads(out.getvalue()) if out.getvalue() else None


def test_a_subagent_gets_exactly_what_its_session_got(isolated):
    enabled(isolated,fraction=0.5)
    arms={f's{i}':bool(start(f's{i}')) for i in range(30)}
    logged=len(st.assignments())
    assert {sid:bool(subagent(sid)) for sid in arms}==arms and set(arms.values())=={True,False}
    assert len(st.assignments())==logged  # a subagent is not a session of its own in the comparison
    output=subagent(next(sid for sid,shown in arms.items() if shown))
    assert output['hookSpecificOutput']['hookEventName']=='SubagentStart' and 'jq' in output['hookSpecificOutput']['additionalContext']
    assert subagent('a session that started before the holdout')  # the line has left CLAUDE.md, so it is shown here


def test_a_subagent_gets_nothing_its_session_was_not_given(isolated):
    enabled(isolated,fraction=0)
    assert start('early')
    state=st.load();fid,entry=next(iter(state['fixes'].items()))
    state['fixes']['0badcafe']={**entry,'line':'`yq` is not installed on this machine.'};st.save(state)  # added while the session runs
    text=subagent('early')['hookSpecificOutput']['additionalContext']
    assert 'jq' in text and 'yq' not in text
    st.record_assignments([{'at':st.now(),'session':'full','id':i,'arm':'omitted'} for i in state['fixes']])  # there was no room for any
    assert subagent('full') is None
    kept=st.load();st.save({**kept,'fixes':{}})
    assert start('empty') is None  # no rules yet when it started
    st.save(kept);assert subagent('empty') is None


def test_the_subagent_hook_is_silent_while_the_holdout_is_off_and_fails_open(isolated):
    sync(jq(3),mode='auto')
    assert subagent('abc') is None
    out=io.StringIO()
    assert hooks.subagent_start(io.StringIO('not json'),out)==0 and out.getvalue()==''


def test_status_warns_when_an_older_install_has_no_subagent_hook(isolated,capsys):
    sync(jq(3),mode='auto')
    assert cli.main(['holdout','enable'])==0
    settings=isolated/'claude'/'settings.json'
    assert hooks.has(settings,'SubagentStart')
    data=json.loads(settings.read_text());del data['hooks']['SubagentStart'];settings.write_text(json.dumps(data))
    capsys.readouterr()
    assert cli.main(['holdout','status'])==0 and 'SubagentStart' in capsys.readouterr().out
