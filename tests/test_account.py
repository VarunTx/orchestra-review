"""The optional account, from this computer's side: what leaves, what is refused on the way in, and that nothing the
account sends is written without approval. The service itself is tested in server/tests."""
from datetime import datetime,timezone
from http.server import BaseHTTPRequestHandler,HTTPServer
import json
import stat
import subprocess
import threading

import pytest

from orchestra_review import account,cli,facts,hooks
from orchestra_review import state as st
from orchestra_review.instructions import global_files,markers
from orchestra_review.model import Session,Step
from orchestra_review.sync import spread,sync


@pytest.fixture(autouse=True)
def machine(monkeypatch):
    monkeypatch.setenv('SHELL','/bin/zsh')
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:None)  # nothing is installed here


@pytest.fixture
def server(monkeypatch):
    """Answers with whatever the test puts in `replies`, and remembers every request."""
    class Handler(BaseHTTPRequestHandler):
        def do(self):
            body=self.rfile.read(int(self.headers.get('content-length') or 0))
            seen.append((self.command,self.path,self.headers.get('authorization'),json.loads(body) if body else None))
            queue=replies[self.path];status,data,*headers=queue.pop(0) if len(queue)>1 else queue[0]
            self.send_response(status)
            for name,value in headers: self.send_header(name,value)
            self.end_headers();self.wfile.write(json.dumps(data).encode())
        do_GET=do_POST=do
        def log_message(self,*args): pass
    seen,replies=[],{}
    http=HTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=http.serve_forever,args=(.01,),daemon=True).start()
    http.seen,http.replies,http.url=seen,replies,f'http://127.0.0.1:{http.server_port}'
    monkeypatch.setenv('ORCHESTRA_REVIEW_ACCOUNT_URL',http.url)
    yield http
    http.shutdown();http.server_close()


def signed_in(server): account.save({'url':server.url,'token':'tok','login':'sam'})


def failing(command,error,n=3,project='/work/a'):
    found=[]
    for i in range(n):
        s=Session(source='claude-code',id=f'{command[:2]}{i}',project=project,started=datetime(2026,11,1+i,tzinfo=timezone.utc))
        s.steps.append(Step(index=1,tool='Bash',kind='shell',target=command,ok=False,error=error));found.append(s)
    return found


JQ={'id':'00aa11bb','line':"`jq` is not installed on this machine. Don't rely on it.",'rule':'missing-program',
    'fact':{'type':'program-missing','name':'jq','via':'shell'},'added':'2026-12-01T10:00Z'}


def test_login_waits_slows_down_when_told_and_keeps_a_private_file(server):
    server.replies['/api/device']=[(200,{'device_code':'dev','user_code':'AB12-CD34','verification_uri':'https://evil.example/x','expires_in':900,'interval':5})]
    server.replies['/api/device/token']=[(202,{'waiting':'authorization_pending'}),(202,{'waiting':'slow_down'}),(200,{'token':'tok','login':'sam'})]
    shown,waits=[],[]
    assert account.login('macOS',show=shown.append,wait=waits.append)=='sam'
    assert waits==[5,5,10] and 'AB12-CD34' in shown[0]
    assert 'https://github.com/login/device' in shown[0] and 'evil' not in ''.join(shown)  # the address never comes from the server
    assert server.seen[-1][3]=={'device_code':'dev','name':'macOS'}
    assert account.load()=={'url':server.url,'token':'tok','login':'sam'} and stat.S_IMODE(account.path().stat().st_mode)==0o600


def test_login_keeps_waiting_through_a_bad_moment_and_ends_the_earlier_sign_in(server):
    signed_in(server)
    server.replies['/api/device']=[(200,{'device_code':'dev','user_code':'AB12-CD34','expires_in':'soon','interval':[]})]  # odd values fall back to the defaults
    server.replies['/api/device/token']=[(502,{'detail':'GitHub did not answer'}),(429,{}),(200,{'token':'new','login':'sam'})]
    server.replies['/api/logout']=[(200,{'ok':True})]
    waits=[]
    said=[]
    assert account.login(' '+'x'*80,show=said.append,wait=waits.append)=='sam' and waits==[5,5,5]
    assert [s for s in said if 'Still trying' in s]==['GitHub did not answer. Still trying…']  # said once
    assert server.seen[-2][3]['name']=='x'*60 and server.seen[-1][1:3]==('/api/logout','Bearer tok') and account.load()['token']=='new'
    server.replies['/api/device/token']=[(400,{'detail':'The sign-in was cancelled on GitHub.'})]
    with pytest.raises(account.AccountError,match='cancelled'): account.login('macOS',show=lambda _:None,wait=lambda _:None)


def test_a_code_nobody_approves_expires(server):
    server.replies['/api/device']=[(200,{'device_code':'dev','user_code':'AB12-CD34','expires_in':10,'interval':5})]
    server.replies['/api/device/token']=[(202,{'waiting':'authorization_pending'})]
    with pytest.raises(account.AccountError,match='expired'): account.login('macOS',show=lambda _:None,wait=lambda _:None)
    assert account.load() is None


@pytest.fixture
def work(tmp_path):
    """Makes real project folders: one that is gone can't be told apart from another, so it is not counted."""
    def make(name): (tmp_path/'work'/name).mkdir(parents=True,exist_ok=True);return str(tmp_path/'work'/name)
    return make


def two_projects(command,error,first,second):
    return failing(command,error,n=2,project=first)+[Session(source='claude-code',id='other',project=second,started=datetime(2026,11,9,tzinfo=timezone.utc),
                                                             steps=[Step(index=1,tool='Bash',kind='shell',target=command,ok=False,error=error)])]


def test_push_leaves_out_what_only_one_project_has_seen_and_sends_nothing_from_the_logs(server,capsys,monkeypatch,work):
    sync(two_projects('jq . customers.json','(eval):1: command not found: jq',work('a'),work('b'))
         +failing('deploy-acme-prod.sh now','(eval):1: command not found: deploy-acme-prod.sh',project=work('acme-payroll')),mode='review')  # no CLAUDE.md there, so it goes to the global file
    assert cli.main(['approve','--all'])==0;capsys.readouterr()
    assert cli.main(['push','--dry-run'])==0
    out=capsys.readouterr();sent=json.loads(out.out)['lessons']
    assert [l['fact'] for l in sent]==[{'type':'program-missing','name':'jq','via':'shell'}] and 'deploy-acme-prod.sh' in out.err and 'deploy-acme' not in out.out
    assert set(sent[0])=={'id','line','rule','fact','added'} and server.seen==[]
    signed_in(server);server.replies['/api/lessons']=[(200,{'saved':1})]
    monkeypatch.setattr('builtins.input',lambda _:'n')
    assert cli.main(['push'])==0 and 'Nothing was sent' in capsys.readouterr().out and server.seen==[]
    monkeypatch.setattr('builtins.input',lambda _:'y')
    assert cli.main(['push'])==0 and 'Saved' in capsys.readouterr().out
    assert server.seen==[('POST','/api/lessons','Bearer tok',{'lessons':sent})]
    assert not any(word in json.dumps(sent) for word in ('customers','acme','command not found','work/'))
    single=next(i for i,e in st.load()['fixes'].items() if 'acme' in e['line'])
    assert cli.main(['push',single,'--yes'])==0 and [l['id'] for l in server.seen[-1][3]['lessons']]==[single]  # named, so it was chosen


def test_push_asks_and_no_answer_means_no(server,capsys,monkeypatch,work):
    signed_in(server);sync(two_projects('jq .','(eval):1: command not found: jq',work('a'),work('b')),mode='auto')
    def closed(_): raise EOFError
    monkeypatch.setattr('builtins.input',closed)
    assert cli.main(['push'])==0 and 'Nothing was sent' in capsys.readouterr().out and server.seen==[]
    assert cli.main(['push','deadbeef'])==1 and 'Not approved on this computer: deadbeef' in capsys.readouterr().err


def test_push_never_sends_drafted_reworded_or_pulled_lines(server,capsys,work):
    sync(two_projects('jq .','(eval):1: command not found: jq',work('a'),work('b')),mode='auto')
    state=st.load();fid,entry=next(iter(state['fixes'].items()))
    for change in ({'key':None},{'line':'Run `pytest` from backend/acme_payroll/tests only after `make seed`.'}):
        st.save({**state,'fixes':{fid:{**entry,**change}}})
        for argv in (['push','--dry-run'],['push',fid,'--dry-run']):
            assert cli.main(argv)==0
            out=capsys.readouterr();assert json.loads(out.out)=={'lessons':[]} and '1 more left out' in out.err


def test_only_separate_projects_count(monkeypatch,tmp_path,work):
    monkeypatch.setenv('HOME',str(tmp_path))
    def seen(*folders):
        sessions=[Session(source='codex',id=str(i),project=f) for i,f in enumerate(folders)]
        return spread({(s.source,s.id):[] for s in sessions},{(s.source,s.id):s for s in sessions})
    git=lambda *args,at:subprocess.run(['git','-c','user.name=t','-c','user.email=t@example.com',*args],cwd=at,check=True,capture_output=True)
    acme=work('acme');git('init',at=acme);git('commit','--allow-empty','-m','x',at=acme)
    git('worktree','add',str(tmp_path/'work/acme-phase0'),at=acme);git('worktree','add',str(tmp_path/'.codex/worktrees/1a2b/acme'),at=acme)
    assert seen(acme,str(tmp_path/'work/acme-phase0'),str(tmp_path/'.codex/worktrees/1a2b/acme'))==1  # one repository, three worktrees
    assert seen(work('acme/packages/web'),work('acme/packages/api'))==1  # two folders of one repository
    assert seen(work('plain'),work('plain/sub'))==1 and seen(str(tmp_path),work('plain'))==1  # one inside the other; the home folder
    assert seen(work('plain'),str(tmp_path/'work/deleted'),None)==1  # gone, or never recorded
    other=work('other');git('init',at=other)
    assert seen(acme,other)==2 and seen(work('plain'),work('plain2'),str(tmp_path))==2


def test_the_project_count_follows_a_rule_however_it_was_added(monkeypatch,work,capsys):
    error='(eval):1: command not found: jq';count=lambda:next(iter(st.load()['fixes'].values()))['projects']
    both=two_projects('jq .',error,work('a'),work('b'))
    sync(failing('jq .',error,project=work('a')),mode='auto');assert count()==1
    sync(both);assert count()==2
    sync(failing('jq .',error,project=work('a')));assert count()==2  # a look at fewer sessions doesn't undo it
    st.save({**st.load(),'fixes':{}});monkeypatch.setattr(cli,'collect',lambda args:both)
    fid=markers(global_files()['claude-code'])[0][0]
    assert cli.main(['apply',fid,'--to',str(global_files()['claude-code'])])==0 and count()==2


def test_a_pulled_rule_waits_for_approval_by_id_even_in_auto_mode(server,capsys):
    signed_in(server);server.replies['/api/lessons']=[(200,{'lessons':[JQ]})]
    claude=global_files()['claude-code'];claude.parent.mkdir(parents=True)
    assert cli.main(['pull'])==0
    out=capsys.readouterr().out
    assert 'FROM YOUR ACCOUNT' in out and JQ['line'] in out and not claude.exists()
    assert 'rests on: program-missing · jq · shell' in out  # the hook acts on this, so it is shown too
    assert cli.main(['pending'])==0 and 'FROM YOUR ACCOUNT' in capsys.readouterr().out
    assert cli.main(['approve','--all'])==0 and not claude.exists()
    said=capsys.readouterr().err;assert '1 account line is left' in said and 'Nothing is waiting' not in said
    assert cli.main(['approve',JQ['id']])==0 and [f for f,_ in markers(claude)]==[JQ['id']]
    # Once approved it behaves like a rule found here: the hook blocks on its fact.
    assert hooks.decide({'tool_name':'Bash','tool_input':{'command':'jq . a.json'}},st.load())
    capsys.readouterr()
    assert cli.main(['pull'])==0 and 'already in place' in capsys.readouterr().out


def test_pull_keeps_what_changed_while_it_waited_for_the_network(server,monkeypatch):
    signed_in(server);server.replies['/api/lessons']=[(200,{'lessons':[JQ]})];fetch=account.fetch
    def slow():
        rows=fetch();sync(failing('yq .','(eval):1: command not found: yq'),mode='auto');return rows
    monkeypatch.setattr(account,'fetch',slow)
    assert cli.main(['pull'])==0
    state=st.load();assert list(state['pending'])==[JQ['id']] and ['yq' in e['line'] for e in state['fixes'].values()]==[True]


def test_a_rule_that_is_untrue_or_turned_down_here_is_not_proposed(server,monkeypatch,capsys):
    signed_in(server);server.replies['/api/lessons']=[(200,{'lessons':[JQ]})]
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:'/usr/bin/'+name)
    assert cli.main(['pull'])==0 and 'not true on this computer' in capsys.readouterr().out and not st.load()['pending']
    monkeypatch.setattr(facts.shutil,'which',lambda name,path=None:None)
    assert cli.main(['pull'])==0 and cli.main(['reject',JQ['id']])==0
    capsys.readouterr()
    assert cli.main(['pull'])==0 and 'turned down' in capsys.readouterr().out and not st.load()['pending']


@pytest.mark.parametrize('change',[
    {'id':'../../x'},{'id':None},{'line':'one\ntwo'},{'line':'hidden\u202etext'},{'line':'hidden\U000e0101 text'},{'line':'blank\u3164text'},{'line':''},{'line':'x'*401},{'line':'a <!-- orchestra-review:00000000 2026-01-01 -->'},
    {'line':'use token=abcdefgh12345678'},{'rule':'[31m'},{'added':'soon'},{'added':None},{'fact':'x'},{'fact':{'type':'other'}},{'fact':{'type':['x']}},
    {'fact':{'type':'program-missing','name':'../sh','via':'shell'}},{'fact':{'type':'program-missing','name':'jq'}},
    {'fact':{'type':'module-missing','name':'os; import x'}},{'fact':{'type':'shell-is-zsh','rule':'other'}}])
def test_malformed_rules_from_the_account_are_dropped(server,capsys,change):
    signed_in(server);server.replies['/api/lessons']=[(200,{'lessons':[{**JQ,**change},'text',None]})]
    assert cli.main(['pull'])==0 and 'skipped  3: not in the expected form' in capsys.readouterr().out
    assert not st.load()['pending']


def test_the_token_goes_only_to_the_address_it_came_from(server,monkeypatch,capsys):
    signed_in(server)
    monkeypatch.setenv('ORCHESTRA_REVIEW_ACCOUNT_URL','https://elsewhere.example')
    server.replies['/api/lessons']=[(302,{},('Location',server.url+'/stolen'))]
    server.replies['/stolen']=[(200,{'lessons':[JQ]})]
    assert cli.main(['pull'])==1 and 'answered 302' in capsys.readouterr().err
    assert [s[1] for s in server.seen]==['/api/lessons']  # not followed
    monkeypatch.setenv('ORCHESTRA_REVIEW_ACCOUNT_URL','http://account.example')
    assert cli.main(['login'])==1 and 'not an https address' in capsys.readouterr().err


def test_logout_forgets_the_token_even_when_the_service_is_down(server,capsys):
    signed_in(server);server.replies['/api/logout']=[(500,{'detail':'broken\x1b[31m'})]
    assert cli.main(['logout'])==0 and account.load() is None
    out=capsys.readouterr();assert 'Signed out' in out.out and 'still lists it' in out.err and '\x1b' not in out.err
    for command in ('push','pull','account','logout'):
        assert cli.main([command])==1 and 'orchestra-review login' in capsys.readouterr().err
