"""The optional Orchestra Review account: it keeps a person's approved rules so a second computer can get them.

It never receives logs, prompts, commands, error text or file paths (see /privacy). Settings come from
the environment: DATABASE_URL, GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET, BASE_URL (this service's public address) and,
behind a proxy, CLIENT_IP_HEADER (such as CF-Connecting-IP; set it only if every request passes through that proxy)."""
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime,timezone
import hmac
from ipaddress import ip_address,ip_network
import json
import os
from pathlib import Path
import secrets
import threading
import time
import traceback
from typing import Annotated,Literal

from fastapi import Depends,FastAPI,Form,HTTPException,Path as InPath,Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse,JSONResponse,RedirectResponse,Response
from fastapi.templating import Jinja2Templates
from psycopg import OperationalError
from pydantic import AwareDatetime,BaseModel,ConfigDict,Field,field_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

from .db import DAYS,MAX_LESSONS,Database,Gone,TooMany
from .github import WAITING,GitHub,GitHubError

HERE=Path(__file__).parent
WEB=HERE.parents[1]/'web'  # the main site's stylesheet and icon
MAX_BODY=4*1024
MAX_UPLOAD=512*1024      # for /api/lessons, which checks who is asking before it checks the rules
PER_MINUTE=120          # requests from one address
SIGN_INS_PER_MINUTE=10  # of those, the ones that make this server call GitHub to start or finish a sign-in
POLLS_PER_MINUTE=30     # and to ask whether a code was approved; one waiting computer asks 12 times a minute
UPLOADS_PER_MINUTE=10   # checking a full upload takes the most work
HEADERS={'Content-Security-Policy':"default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
         'X-Content-Type-Options':'nosniff','Referrer-Policy':'same-origin',  # with no-referrer, browsers send `Origin: null` on our own forms
         'Permissions-Policy':'camera=(), microphone=(), geolocation=()'}


LessonId=Annotated[str,Field(pattern=r'^[0-9a-f]{8}$')]


class Fact(BaseModel):
    """The machine fact behind a rule, so another computer can check whether it is true there too."""
    model_config=ConfigDict(extra='forbid')
    type:Literal['program-missing','module-missing','shell-is-zsh']
    name:str|None=Field(None,pattern=r'^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,79}$')
    via:Literal['shell','read-pdf']|None=None
    rule:Literal['zsh-equals-expansion','zsh-empty-glob']|None=None


class Lesson(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id:LessonId
    line:str=Field(min_length=1,max_length=400)
    rule:str=Field(pattern=r'^[a-z0-9-]{1,40}$')
    fact:Fact|None=None
    added:AwareDatetime

    @field_validator('line')
    @classmethod
    def plain_text(cls,value):
        """Printable ASCII only: Unicode has characters that no page shows but an agent would read."""
        if not value.isascii() or not value.isprintable(): raise ValueError('must be one line of plain text')
        return value

    @field_validator('added')
    @classmethod
    def sane_date(cls,value):
        """Postgres can store dates that Python then can't read back, which would break the account page."""
        if not 2020<=value.year<=2100: raise ValueError('must be a real date')
        return value


class Upload(BaseModel):
    model_config=ConfigDict(extra='forbid')
    lessons:list[Lesson]=Field(max_length=MAX_LESSONS)


class DevicePoll(BaseModel):
    model_config=ConfigDict(extra='forbid')
    device_code:str=Field(pattern=r'^[A-Za-z0-9_-]{1,200}$')
    name:str=Field(min_length=1,max_length=60)

    @field_validator('name')
    @classmethod
    def printable(cls,value):
        if not value.isprintable() or not value.strip(): raise ValueError('must be printable text')
        return value.strip()


class Limiter:
    """Requests per address per minute, kept in memory only, until the first request of a later minute. One process, so
    one count."""
    def __init__(self,limit): self.limit,self.minute,self.seen,self.lock=limit,None,Counter(),threading.Lock()

    def allow(self,who):
        minute=int(time.time()//60)
        with self.lock:
            if minute!=self.minute: self.minute,self.seen=minute,Counter()
            self.seen[who]+=1
            return self.seen[who]<=self.limit


def log(event,**extra):
    """What happened, without who: no address, username or token is ever logged."""
    print(json.dumps({'at':datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),'event':event,**extra}),flush=True)


def create_app(database_url,client_id,client_secret,base_url,github_url='https://github.com',github_api='https://api.github.com',ip_header=None):
    base_url=base_url.rstrip('/');secure=base_url.startswith('https://')
    if not secure and not base_url.startswith(('http://127.0.0.1:','http://localhost:')): raise ValueError('BASE_URL must be https, except on localhost')
    prefix='__Host-' if secure else ''  # a browser accepts a __Host- cookie only from this exact host, over https
    session_cookie,login_cookie=prefix+'session',prefix+'login'
    db=Database(database_url);github=GitHub(client_id,client_secret,github_url,github_api)
    everything=Limiter(PER_MINUTE)
    pages=Jinja2Templates(directory=HERE/'templates')
    callback=base_url+'/auth/callback'

    @asynccontextmanager
    async def lifespan(app):
        db.open();log('started')
        yield
        github.close();db.close()

    app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    app.state.db=db

    def page(request,name,status=200,**data):
        return pages.TemplateResponse(request,name,{'base_url':base_url,**data},status_code=status)

    def address(request):
        """Who to count requests against. One IPv6 connection usually has a whole /64 to itself, so that counts as one."""
        who=(request.headers.get(ip_header) if ip_header else None) or (request.client.host if request.client else 'unknown')
        try: ip=ip_address(who)
        except ValueError: return who
        if ip.version==4 or ip.ipv4_mapped: return str(getattr(ip,'ipv4_mapped',None) or ip)
        return str(ip_network((int(ip),64),strict=False))

    def set_cookie(response,name,value,seconds):
        response.set_cookie(name,value,max_age=seconds,path='/',secure=secure,httponly=True,samesite='lax')

    @app.middleware('http')
    async def guard(request,call_next):
        length=request.headers.get('content-length','0')
        if request.url.path!='/healthz' and not everything.allow(address(request)): response=JSONResponse({'detail':'Too many requests. Try again in a minute.'},429)
        elif 'transfer-encoding' in request.headers or not length.isdecimal() or int(length)>(MAX_UPLOAD if request.url.path=='/api/lessons' else MAX_BODY): response=JSONResponse({'detail':'Request too large.'},413)
        else:
            try: response=await call_next(request)
            except Exception as error:  # only the kind of error and where: its text can hold someone's data
                frames=traceback.extract_tb(error.__traceback__);where=([f for f in frames if str(HERE) in f.filename] or frames)[-1]
                log('failed',error=type(error).__name__,at=f'{Path(where.filename).name}:{where.lineno}')
                response=JSONResponse({'detail':'Something went wrong here. Try again.'},500)
        for name,value in HEADERS.items(): response.headers[name]=value
        if secure: response.headers['Strict-Transport-Security']='max-age=31536000'
        response.headers.setdefault('Cache-Control','no-store')
        return response

    @app.exception_handler(StarletteHTTPException)
    async def problem(request,error):
        if request.url.path.startswith('/api/'): return JSONResponse({'detail':error.detail},error.status_code)
        return page(request,'message.html',error.status_code,title='That didn’t work',text=error.detail)

    @app.exception_handler(RequestValidationError)
    async def malformed(request,error):
        return await problem(request,HTTPException(422,'That request was not in the expected form.'))  # without repeating it back

    @app.exception_handler(OperationalError)
    async def database_problem(request,error):
        log('database error',error=type(error).__name__)
        return await problem(request,HTTPException(503,'The account service can’t reach its database. Try again in a minute.'))

    @app.exception_handler(GitHubError)
    async def github_problem(request,error):  # 503, not 502: Cloudflare shows its own page in place of a 502 or 504
        log('github error',detail=str(error))
        if request.url.path.startswith('/api/'): return JSONResponse({'detail':f'{error}. Try again.'},503)
        return page(request,'message.html',503,title='GitHub sign-in failed',text=f'{error}. Go back and try again.')

    def at_most(limit):
        """A tighter limit for one route. Async, so that refusing a request never waits for a worker thread."""
        limiter=Limiter(limit)
        async def check(request:Request):
            if not limiter.allow(address(request)): raise HTTPException(429,'Too many attempts. Try again in a minute.')
        return [Depends(check)]

    sign_ins=at_most(SIGN_INS_PER_MINUTE)  # shared by both ways to sign in

    def visitor(request:Request):
        return db.user(request.cookies.get(session_cookie),'web')

    def member(request:Request):
        """The signed-in person, for pages that only read."""
        user=visitor(request)
        if not user: raise HTTPException(401,'Sign in first.')
        return user

    def own_form(request:Request,user=Depends(member)):
        """The signed-in person, for requests that change something. SameSite=Lax stops other sites from sending the
        cookie, but not a sibling subdomain, so the browser must also say the form came from here."""
        if request.headers.get('origin')!=base_url: raise HTTPException(403,'This request did not come from the account page.')
        return user

    def computer(request:Request):
        """The person behind a command-line token."""
        scheme,_,token=request.headers.get('authorization','').partition(' ')
        user=db.user(token.strip(),'cli') if scheme.lower()=='bearer' else None
        if not user: raise HTTPException(401,'Not signed in. Run: orchestra-review login')
        return user

    @app.get('/healthz')
    async def alive(): return {'ok':True}  # asked every 30 seconds, so it leaves the database alone: a query would never let it sleep

    @app.get('/readyz')
    def ready():
        try: db.ready()
        except Exception: return JSONResponse({'ok':False},503)
        return {'ok':True}

    @app.get('/style.css')
    def style(): return FileResponse(WEB/'style.css',media_type='text/css',headers={'Cache-Control':'max-age=3600'})

    @app.get('/account.css')
    def account_style(): return FileResponse(HERE/'account.css',media_type='text/css',headers={'Cache-Control':'max-age=3600'})

    @app.get('/favicon.svg')
    def icon(): return FileResponse(WEB/'favicon.svg',media_type='image/svg+xml',headers={'Cache-Control':'max-age=3600'})

    @app.get('/')
    def home(request:Request):
        return RedirectResponse('/account',303) if visitor(request) else page(request,'home.html')

    @app.get('/privacy')
    def privacy(request:Request): return page(request,'privacy.html',user=visitor(request),days=DAYS)

    # Signing in on the web

    @app.get('/login')
    def login():
        state,verifier=secrets.token_urlsafe(32),secrets.token_urlsafe(48)
        response=RedirectResponse(github.authorize_url(state,verifier,callback),303)
        set_cookie(response,login_cookie,f'{state}.{verifier}',600)
        return response

    @app.get('/auth/callback',dependencies=sign_ins)
    def finish_login(request:Request,code:str='',state:str=''):
        expected,_,verifier=request.cookies.get(login_cookie,'').partition('.')
        if not expected or not hmac.compare_digest(expected.encode(),state.encode()): raise HTTPException(400,'This sign-in link has expired or was not started in this browser. Start again from the home page.')
        if not code: raise HTTPException(400,'GitHub did not complete the sign-in.')
        who,refused=github.exchange(code,verifier,callback)
        if not who:
            log('sign-in refused',reason=refused)
            raise HTTPException(400,'GitHub needs you to verify your primary email address first. Do that in your GitHub email settings, then sign in again.' if refused=='unverified_user_email'
                                else 'This sign-in link was already used or has expired. Go back to the start and sign in again.')
        before=visitor(request)
        if before: db.end_session(before['id'],before['session'])
        response=RedirectResponse('/account',303)
        set_cookie(response,session_cookie,db.sign_in(*who,'web','Web browser'),DAYS['web']*86400)
        response.delete_cookie(login_cookie,path='/',secure=secure,httponly=True,samesite='lax')
        log('signed in',via='web')
        return response

    def signed_out(to):
        response=RedirectResponse(to,303)
        response.delete_cookie(session_cookie,path='/',secure=secure,httponly=True,samesite='lax')
        return response

    @app.post('/logout')
    def logout(user=Depends(own_form)):
        db.end_session(user['id'],user['session'])
        return signed_out('/')

    # The account page

    @app.get('/account')
    def account(request:Request):
        user=visitor(request)
        if not user: return RedirectResponse('/',303)
        return page(request,'account.html',user=user,lessons=db.lessons(user['id']),sessions=db.sessions(user['id']))

    @app.post('/account/sessions/{session}/end')
    def end_session(session:Annotated[int,InPath(ge=1,lt=2**63)],user=Depends(own_form)):
        db.end_session(user['id'],session)
        return signed_out('/') if session==user['session'] else RedirectResponse('/account',303)

    @app.post('/account/lessons/{lesson}/delete')
    def delete_lesson(lesson:LessonId,user=Depends(own_form)):
        db.delete_lesson(user['id'],lesson)
        return RedirectResponse('/account',303)

    @app.get('/account/export')
    def export(user=Depends(member)):
        data={'account':{k:user[k] for k in ('github_id','login','created_at')},'lessons':db.lessons(user['id']),'signed_in':db.sessions(user['id'])}
        return Response(json.dumps(data,indent=2,default=lambda value:value.isoformat()),media_type='application/json',
                        headers={'Content-Disposition':'attachment; filename="orchestra-review-account.json"'})

    @app.post('/account/delete')
    def delete_account(confirm:Annotated[str,Form()]='',user=Depends(own_form)):
        if confirm.strip().lower()!=user['login'].lower(): raise HTTPException(400,'Type your GitHub username exactly to delete the account. Nothing was deleted.')
        db.delete_user(user['id']);log('account deleted')
        return signed_out('/')

    # The command line

    @app.post('/api/device',dependencies=sign_ins)
    def start_device(): return github.start_device()

    @app.post('/api/device/token',dependencies=at_most(POLLS_PER_MINUTE))
    def poll_device(body:DevicePoll):
        who,error=github.poll_device(body.device_code)
        if who:
            log('signed in',via='cli')
            return {'token':db.sign_in(*who,'cli',body.name),'login':who[1]}
        if error in WAITING: return JSONResponse({'waiting':error},202)
        raise HTTPException(400,{'expired_token':'The code expired. Run login again.','access_denied':'The sign-in was cancelled on GitHub.'}.get(error,'GitHub refused the code. Run login again.'))

    @app.post('/api/logout')
    def end_computer(user=Depends(computer)):
        db.end_session(user['id'],user['session'])
        return {'ok':True}

    @app.get('/api/lessons')
    def read_lessons(user=Depends(computer)): return {'login':user['login'],'lessons':db.lessons(user['id'])}

    @app.post('/api/lessons',dependencies=at_most(UPLOADS_PER_MINUTE))
    def save_lessons(body:Upload,user=Depends(computer)):
        try: db.save_lessons(user['id'],[l.model_dump() for l in body.lessons])
        except TooMany: raise HTTPException(409,f'An account holds at most {MAX_LESSONS} rules. Nothing was saved.')
        except Gone: raise HTTPException(401,'This account was deleted.')
        return {'saved':len(body.lessons)}

    return app


def from_environment():
    env=os.environ
    return create_app(env['DATABASE_URL'],env['GITHUB_CLIENT_ID'],env['GITHUB_CLIENT_SECRET'],env['BASE_URL'],
                      env.get('GITHUB_URL','https://github.com'),env.get('GITHUB_API_URL','https://api.github.com'),env.get('CLIENT_IP_HEADER'))
