"""Review before write: sync proposes, a person approves or rejects, and one lesson is one line whatever its id."""
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).parents[1]))

from orchestra_review import cli,facts
from orchestra_review import state as st
from orchestra_review.fixes import Fix,fix_id
from orchestra_review.instructions import apply,marked,markers
from orchestra_review.model import Session,Step
from orchestra_review.sync import approve,reject,sync

MISSING=('shell','(eval):#: command not found: jq')


@pytest.fixture(autouse=True)
def isolated(tmp_path,monkeypatch):
    for name,folder in (('ORCHESTRA_REVIEW_HOME','state'),('CLAUDE_CONFIG_DIR','claude'),('XDG_CONFIG_HOME','config'),('CODEX_HOME','codex')):
        monkeypatch.setenv(name,str(tmp_path/folder))
    monkeypatch.delenv('ORCHESTRA_REVIEW_MODE',raising=False)  # the real default, not the one conftest sets for older tests
    monkeypatch.setenv('SHELL','/bin/zsh')
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:None)
    facts._modules.clear()
    monkeypatch.setattr(facts,'module_missing',lambda name:True)
    return tmp_path


def session(sid,error,command,project='/work/a',day=1,source='claude-code'):
    s=Session(source=source,id=sid,project=project,started=datetime(2026,11,day,tzinfo=timezone.utc),ended=datetime(2026,11,day,1,tzinfo=timezone.utc))
    s.steps.append(Step(index=1,tool='Bash',kind='shell',target=command,ok=False,error=error))
    return s


def jq(n,day=1,prefix='s'):
    return [session(f'{prefix}{i}','zsh: x\n(eval):1: command not found: jq','jq . x.json',project=f'/work/{i%2}',day=day+i) for i in range(n)]


def globs(n,tag='a'):
    return [session(f'g{tag}{i}',f'(eval):1: no matches found: /tmp/{tag}{i}/*.md',f'ls /tmp/{tag}{i}/*.md') for i in range(n)]


def actions():
    return [entry['action'] for entry in st.load()['log']]


def test_a_new_install_reviews_and_an_old_one_keeps_writing(isolated):
    assert st.mode(st.load())==('review','setting')  # no state file yet: a new install
    st.save({'version':1,'fixes':{},'suppressed':{},'retired':{},'log':[]})  # what 0.3.0 wrote
    assert st.mode(st.load())==('auto','legacy')
    assert [c[0] for c in sync(jq(3))]==['added']
    assert st.mode(st.load(),'review')==('review','flag')
    assert cli.main(['mode','review'])==0 and st.mode(st.load())==('review','setting')


def test_the_environment_can_set_the_mode(isolated,monkeypatch):
    monkeypatch.setenv('ORCHESTRA_REVIEW_MODE','auto')
    assert st.mode(st.load())==('auto','environment')
    assert [c[0] for c in sync(jq(3))]==['added']


def test_review_mode_proposes_with_evidence_and_writes_nothing(isolated):
    claude=isolated/'claude'/'CLAUDE.md'
    changes=sync(jq(3)+[session('x0','x\n(eval):1: command not found: jq','jq .',source='codex')])
    assert [c[0] for c in changes]==['proposed','proposed'] and not claude.exists() and not (isolated/'codex'/'AGENTS.md').exists()
    state=st.load()
    assert state['fixes']=={}
    p=state['pending'][fix_id(MISSING)]
    assert 'jq' in p['line'] and p['family']==' '.join(p['line'].split()).lower() and p['rule']=='missing-program'
    assert p['sessions']==4 and p['failures']==4 and 'command not found: jq' in p['example'] and p['command']=='jq . x.json'
    assert p['first_seen'].startswith('2026-11-01') and p['last_seen'].startswith('2026-11-03')
    assert p['sources']==['claude-code','codex'] and p['targets']==[str(claude),str(isolated/'codex'/'AGENTS.md')]
    assert p['fact']=={'type':'program-missing','name':'jq','via':'shell'}
    assert sync(jq(5))==[]  # already proposed: the evidence is refreshed, nothing new is reported
    assert st.load()['pending'][fix_id(MISSING)]['sessions']==5 and actions().count('proposed')==1


def test_a_dry_run_proposes_nothing(isolated):
    assert [c[0] for c in sync(jq(3),dry_run=True)]==['proposed']
    assert not (isolated/'state'/'state.json').exists()


def test_approve_writes_what_auto_would_have_written(isolated,tmp_path,monkeypatch):
    sync(jq(3))
    fid=fix_id(MISSING)
    state=st.load()
    assert approve(fid,state)==('added',[str(isolated/'claude'/'CLAUDE.md')])
    st.save(state)
    reviewed=(isolated/'claude'/'CLAUDE.md').read_text()
    assert state['pending']=={} and state['fixes'][fid]['how']=='approved' and state['fixes'][fid]['fact']['name']=='jq'
    assert sync(jq(4))==[]
    for name,folder in (('ORCHESTRA_REVIEW_HOME','state2'),('CLAUDE_CONFIG_DIR','claude2')): monkeypatch.setenv(name,str(tmp_path/folder))
    sync(jq(3),mode='auto')
    strip=lambda text:text.split('<!--')[0]  # the marker carries the time, which may differ by a minute
    assert strip((tmp_path/'claude2'/'CLAUDE.md').read_text())==strip(reviewed)


def test_a_rejected_lesson_needs_newer_evidence(isolated):
    sync(jq(3))
    fid=fix_id(MISSING)
    state=st.load()
    assert reject(fid,state) and not reject(fid,state)
    st.save(state)
    assert sync(jq(5))==[] and st.load()['pending']=={}  # the same old sessions
    new=session('new','(eval):1: command not found: jq','jq . y.json')
    new.started=datetime.now(timezone.utc)+timedelta(hours=1)
    assert [c[0] for c in sync(jq(3)+[new])]==['proposed']
    assert not (isolated/'claude'/'CLAUDE.md').exists()


def test_a_proposal_whose_fact_stops_being_true_is_dropped(isolated,monkeypatch):
    sync(jq(3))
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:'/usr/bin/'+name)
    state=st.load()
    assert approve(fix_id(MISSING),state)==('stale',[]) and state['pending']=={}
    sync(jq(3),mode='review')
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:None)
    sync(jq(3),mode='review')
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:'/usr/bin/'+name)
    assert sync(jq(3),mode='review')==[] and st.load()['pending']=={}  # sync drops it too
    assert not (isolated/'claude'/'CLAUDE.md').exists()


def test_one_line_under_two_ids_is_proposed_and_written_once(isolated):
    """The duplicate found in the author's file: the same line twice, because the error text (and so the id) differed."""
    first=globs(3,'a')
    sync(first)
    pending=st.load()['pending']
    assert len(pending)==1
    fid=next(iter(pending))
    assert sync(globs(3,'b'))==[] and len(st.load()['pending'])==1  # other wordings, other ids, the same line
    state=st.load();approve(fid,state);st.save(state)
    claude=isolated/'claude'/'CLAUDE.md'
    assert sync(globs(3,'c'))==[] and sync(globs(3,'c'),mode='auto')==[]  # the line is in the file under another id
    assert len(markers(claude))==1 and st.load()['pending']=={}
    line=marked(claude)[0][1]
    assert apply(claude,[Fix('0badc0de',line.upper()+'  ','rule')])==[] and len(markers(claude))==1  # apply itself refuses a second copy


def test_a_line_removed_by_hand_is_not_proposed_under_another_id(isolated):
    sync(globs(3,'a'),mode='auto')
    (isolated/'claude'/'CLAUDE.md').write_text('# mine\n')
    assert [c[0] for c in sync([])]==['removed by hand']
    assert sync(globs(4,'z'))==[] and st.load()['pending']=={}


def test_every_decision_is_logged_with_a_time(isolated,monkeypatch):
    sync(jq(3)+globs(3))
    ids=list(st.load()['pending'])
    assert cli.main(['reject',ids[1]])==0 and cli.main(['approve',ids[0]])==0
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:'/usr/bin/'+name)
    monkeypatch.setenv('SHELL','/bin/bash')
    assert [c[0] for c in sync([])]==['retired']
    log=st.load()['log']
    assert [e['action'] for e in log]==['proposed','proposed','rejected','added','approved','retired']
    assert all(e['at'].endswith('Z') and e['id'] for e in log)


def test_the_commands(isolated,capsys):
    assert cli.main(['pending'])==0 and 'Nothing is waiting' in capsys.readouterr().out
    sync(jq(3)+globs(3))
    assert cli.main(['pending'])==0
    out=capsys.readouterr().out
    fid=fix_id(MISSING)
    assert f'[{fid}]' in out and '3 sessions, 3 failures' in out and 'command not found: jq' in out and 'CLAUDE.md' in out
    assert cli.main(['pending','--json'])==0 and fid in json.loads(capsys.readouterr().out)
    assert cli.main(['approve'])==1 and cli.main(['approve','nope0000'])==1 and cli.main(['reject','nope0000'])==1
    capsys.readouterr()
    assert cli.main(['approve','--all'])==0
    assert capsys.readouterr().out.count('added ')==2 and len(markers(isolated/'claude'/'CLAUDE.md'))==2
    assert cli.main(['approve','--all'])==0 and cli.main(['mode'])==0
    assert 'mode: review' in capsys.readouterr().out


def test_sync_command_says_what_is_waiting_and_can_write_once(isolated,tmp_path,capsys):
    logs=tmp_path/'projects'/'p';logs.mkdir(parents=True)
    for i in range(3):
        rows=[{'type':'assistant','timestamp':f'2026-11-0{i+1}T00:00:00Z','cwd':f'/work/{i}','message':{'content':[{'type':'tool_use','id':'t','name':'Bash','input':{'command':'jq . a.json'}}]}},
              {'type':'user','timestamp':f'2026-11-0{i+1}T00:00:01Z','message':{'content':[{'type':'tool_result','tool_use_id':'t','is_error':True,'content':'Exit code 127\n(eval):1: command not found: jq'}]}}]
        (logs/f's{i}.jsonl').write_text('\n'.join(map(json.dumps,rows))+'\n')
    args=['--source','claude-code','--claude-dir',str(tmp_path/'projects')]
    assert cli.main(['sync',*args])==0
    out=capsys.readouterr().out
    assert 'proposed' in out and '1 proposed line is waiting' in out and not (isolated/'claude'/'CLAUDE.md').exists()
    assert cli.main(['--source','claude-code','--claude-dir',str(tmp_path/'projects')])==0
    assert 'orchestra-review pending' in capsys.readouterr().out
    assert cli.main(['sync','--auto',*args])==0
    assert 'added' in capsys.readouterr().out and len(markers(isolated/'claude'/'CLAUDE.md'))==1 and st.load()['pending']=={}
