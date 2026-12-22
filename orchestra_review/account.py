"""The optional account: approved rules saved in one place, so another computer can be offered them.

What `push` sends for each rule: its text, its type, the date it was approved and the fact it rests on (such as "jq is
missing"). Never logs, prompts, commands, error text or file paths. Only built-in rules go, because their wording is
fixed apart from the name of a program or Python module. That name could still be a private script of yours, so a rule
not known to come from two projects is left out unless you name its id, and `push` shows the rules and asks first.

What comes back is not trusted. A rule from the account is only ever a proposal (`pending`), whatever the mode, and
`approve --all` skips it: otherwise whoever got into the server could write instructions into your agents. Nothing
here runs from a hook. Signing in uses GitHub's device code, and only this service's own token is kept, in
~/.orchestra-review/account.json, readable by you alone."""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from . import state as st
from .drafts import printable
from .facts import holds
from .fixes import category,rule_fix
from .guardrails import NOT_PLAIN
from .instructions import global_files,norm,stamp
from .redact import redact
from .sync import covered,same

DEFAULT_URL='https://account.varuntx.us'
TIMEOUT=15
MAX_REPLY=1_000_000
MAX_LESSONS=500
MAX_NAME=60
FACTS={'program-missing':{'name','via'},'module-missing':{'name'},'shell-is-zsh':{'rule'}}
VALUES={'name':r'[A-Za-z0-9_][A-Za-z0-9_.+-]{0,79}','via':'shell|read-pdf','rule':'zsh-equals-expansion|zsh-empty-glob'}


class AccountError(Exception):
    """`passing`: trying again later may work."""
    def __init__(self,message,passing=False): super().__init__(message);self.passing=passing


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would repeat the Authorization header to wherever it is redirected."""
    def redirect_request(self,*args): return None


OPEN=urllib.request.build_opener(NoRedirect).open


def path():
    return st.home()/'account.json'


def load():
    try: data=json.loads(path().read_text(encoding='utf-8'))
    except (OSError,ValueError): return None
    return data if isinstance(data,dict) and isinstance(data.get('token'),str) and isinstance(data.get('url'),str) else None


def save(data):
    path().parent.mkdir(parents=True,exist_ok=True)
    forget()
    with os.fdopen(os.open(path(),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w',encoding='utf-8') as out: json.dump(data,out)


def forget():
    path().unlink(missing_ok=True)


def service():
    """Where to sign in. A token is only ever sent back to the address it came from (see `load`)."""
    url=(os.environ.get('ORCHESTRA_REVIEW_ACCOUNT_URL') or DEFAULT_URL).rstrip('/')
    parts=urllib.parse.urlsplit(url)
    if parts.scheme!='https' and not (parts.scheme=='http' and parts.hostname in ('127.0.0.1','localhost')): raise AccountError(f'{url} is not an https address')
    return url


def call(url,method,route,token=None,body=None):
    headers={'User-Agent':'orchestra-review','Accept':'application/json'}
    if token: headers['Authorization']=f'Bearer {token}'
    if body is not None: headers['Content-Type']='application/json'
    request=urllib.request.Request(url+route,method=method,headers=headers,data=json.dumps(body).encode() if body is not None else b'' if method=='POST' else None)
    try:
        with OPEN(request,timeout=TIMEOUT) as reply: data=json.loads(reply.read(MAX_REPLY))
    except urllib.error.HTTPError as error:
        try: detail=json.loads(error.read(MAX_REPLY)).get('detail')
        except (OSError,ValueError,AttributeError): detail=None
        raise AccountError(printable(detail,300) or f'{url} answered {error.code}',error.code==429 or error.code>=500) from None
    except (OSError,ValueError) as error: raise AccountError(f'could not reach {url} ({type(error).__name__})',True) from None
    if not isinstance(data,dict): raise AccountError(f'{url} sent an unexpected answer')
    return data


def signed_in():
    account=load()
    if not account: raise AccountError('Not signed in. Run: orchestra-review login')
    return account


def seconds(value,default,high):
    return min(max(value,1),high) if isinstance(value,int) else default


def login(name,show=print,wait=time.sleep):
    """Signs this computer in and returns the GitHub username. Waits until the code is approved or expires."""
    url,old=service(),load()
    start=call(url,'POST','/api/device')
    code,device=printable(start.get('user_code'),20),start.get('device_code')
    if not code or not isinstance(device,str): raise AccountError(f'{url} sent an unexpected answer')
    show(f'Open https://github.com/login/device and enter this code: {code}')
    show('Waiting for you to approve it on GitHub (Ctrl-C to stop)…')
    trouble=None;every,left=seconds(start.get('interval'),5,60),seconds(start.get('expires_in'),900,1800)
    while left>0:
        wait(every);left-=every;asked=time.monotonic()
        try: answer=call(url,'POST','/api/device/token',body={'device_code':device,'name':name.strip()[:MAX_NAME]})
        except AccountError as error:
            if not error.passing: raise
            if not trouble: show(f'{error}. Still trying…')
            trouble,answer=error,{}
        left-=time.monotonic()-asked
        if isinstance(answer.get('token'),str):
            who=printable(answer.get('login'),60)
            save({'url':url,'token':answer['token'],'login':who})
            if old:  # this computer's earlier sign-in would otherwise stay valid
                try: call(old['url'],'POST','/api/logout',old['token'])
                except AccountError: pass
            return who
        if answer.get('waiting')=='slow_down': every+=5  # GitHub's rule
    raise AccountError('The code expired. Run login again.'+(f' (While waiting: {trouble})' if trouble else ''))


def logout():
    """Forgets the sign-in here even if the service can't be reached. Returns why it may still be listed there, or None."""
    account=signed_in()
    try: call(account['url'],'POST','/api/logout',account['token'])
    except AccountError as error: return str(error)
    finally: forget()


def clean(lesson):
    """The lesson if every part of it has the expected shape, else None. Applied to what is sent and what arrives."""
    if not isinstance(lesson,dict): return None
    fid,line,rule,fact,added=(lesson.get(k) for k in ('id','line','rule','fact','added'))
    if not isinstance(fid,str) or not re.fullmatch(r'[0-9a-f]{8}',fid): return None
    if not isinstance(line,str) or not 1<=len(line)<=400 or NOT_PLAIN.search(line) or not line.strip() or '<!--' in line or redact(line)!=line: return None
    if not isinstance(rule,str) or not re.fullmatch(r'[a-z0-9-]{1,40}',rule): return None
    try: stamp(added)
    except (AttributeError,ValueError): return None
    if fact is not None:
        fact={k:v for k,v in fact.items() if v is not None} if isinstance(fact,dict) else {}
        wanted=FACTS.get(fact.get('type')) if isinstance(fact.get('type'),str) else None
        if wanted is None or set(fact)!=wanted|{'type'}: return None
        if not all(isinstance(fact[k],str) and re.fullmatch(VALUES[k],fact[k]) for k in wanted): return None
    return {'id':fid,'line':line,'rule':rule,'fact':fact,'added':added}


def outgoing(state,ids=()):
    """(rules to send, ids of rules seen in only one project, how many others were left out). With `ids`, only those
    rules, even from one project: naming one is the person's decision."""
    found,single,seen,other=[],[],set(),0
    for fid,entry in state['fixes'].items():
        if (ids and fid not in ids) or norm(entry.get('line')) in seen: continue
        key=tuple(entry.get('key') or ());rule=rule_fix(key) if len(key)==2 else None
        lesson=clean({'id':fid,'line':entry.get('line'),'fact':entry.get('fact'),'added':entry.get('applied'),'rule':category(key)}) if rule else None
        if not lesson or rule.line!=lesson['line']: other+=1;continue  # drafted, reworded, or from the account already
        if (entry.get('projects') or 0)<2 and not ids: single.append(fid);continue
        seen.add(norm(lesson['line']));found.append(lesson)
    return found[:MAX_LESSONS],single,other+len(found[MAX_LESSONS:])


def push(lessons):
    account=signed_in()
    if lessons: call(account['url'],'POST','/api/lessons',account['token'],{'lessons':lessons})


def fetch():
    """The account's rules, as sent. Separate from `propose`, so that no state is held while the network is slow."""
    account=signed_in();rows=call(account['url'],'GET','/api/lessons',account['token']).get('lessons')
    return rows if isinstance(rows,list) else []


def propose(rows,state):
    """Adds fetched rules to `pending`, skipping what is untrue, already here or already turned down on this computer.
    Returns (proposed ids, {reason: how many})."""
    files=[p for p in global_files().values() if p.parent.is_dir()] or [global_files()['claude-code']]
    proposed,skipped=[],{}
    def skip(why): skipped[why]=skipped.get(why,0)+1
    for row in rows[:MAX_LESSONS]:
        lesson=clean(row)
        if not lesson: skip('not in the expected form');continue
        ids,text={lesson['id']},norm(lesson['line'])
        if same(state['suppressed'],ids,text) or same(state['rejected'],ids,text): skip('turned down on this computer before');continue
        if same(state['pending'],ids,text): skip('already waiting for review');continue
        targets=[str(p) for p in files if not covered(state,p,ids,text)]
        if not targets or lesson['id'] in state['fixes']: skip('already in place');continue
        if holds(lesson['fact']) is False: skip('not true on this computer');continue
        state['pending'][lesson['id']]={'source':'account','line':lesson['line'],'rule':lesson['rule'],'fact':lesson['fact'],'key':None,
                                        'targets':targets,'proposed':st.now()}
        st.log(state,'proposed',lesson['id'],', '.join(targets),lesson['line']+' (from your account)')
        proposed.append(lesson['id'])
    return proposed,skipped


def computer():
    return {'darwin':'macOS','linux':'Linux','win32':'Windows'}.get(sys.platform,'Computer')
