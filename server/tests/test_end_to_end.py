"""The real command line against the real service: approve on one computer, push, pull and approve on another."""
from datetime import datetime,timezone
import threading
import time

from orchestra_review import account,cli,facts
from orchestra_review import state as st
from orchestra_review.instructions import global_files,markers
from orchestra_review.model import Session,Step
from orchestra_review.sync import sync


def use(computer,tmp_path,monkeypatch):
    for name in ('ORCHESTRA_REVIEW_HOME','CLAUDE_CONFIG_DIR','XDG_CONFIG_HOME','CODEX_HOME'): monkeypatch.setenv(name,str(tmp_path/computer/name.lower()))
    global_files()['claude-code'].parent.mkdir(parents=True,exist_ok=True)


def test_a_rule_travels_and_is_written_only_once_approved(service,tmp_path,monkeypatch,capsys):
    monkeypatch.setenv('ORCHESTRA_REVIEW_ACCOUNT_URL',service.base);monkeypatch.setenv('DO_NOT_TRACK','1')
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:None)

    def approve_on_github():
        for _ in range(500):
            for device in service.github.state.devices.values(): device['person']={'id':1001,'login':'octo-sam'}
            if account.load(): return
            time.sleep(.01)

    def sign_in(name):
        thread=threading.Thread(target=approve_on_github);thread.start()
        assert cli.main(['login','--name',name])==0;thread.join()

    use('first',tmp_path,monkeypatch)
    sessions=[]
    for i in range(3):
        folder=tmp_path/'work'/str(i);folder.mkdir(parents=True)
        s=Session(source='claude-code',id=f's{i}',project=str(folder),started=datetime(2026,11,1+i,tzinfo=timezone.utc))
        s.steps.append(Step(index=1,tool='Bash',kind='shell',target='jq . a',ok=False,error='(eval):1: command not found: jq'));sessions.append(s)
    sync(sessions,mode='review');assert cli.main(['approve','--all'])==0
    sign_in('Mac at home');assert cli.main(['push','--yes'])==0
    rule=markers(global_files()['claude-code'])[0][0]

    use('second',tmp_path,monkeypatch)
    sign_in('Laptop');assert cli.main(['pull'])==0
    claude=global_files()['claude-code']
    assert not claude.exists() and list(st.load()['pending'])==[rule]
    assert cli.main(['approve',rule])==0 and [f for f,_ in markers(claude)]==[rule]
    assert st.load()['fixes'][rule]['fact']=={'type':'program-missing','name':'jq','via':'shell'}
    assert cli.main(['logout'])==0 and account.load() is None
    assert 'Signed in as octo-sam' in capsys.readouterr().out
