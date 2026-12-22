"""The account service: signing in both ways, keeping people's data apart, and really deleting it."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import re
import time

import httpx
import psycopg
from psycopg_pool import PoolTimeout
import pytest

import fake_github
from account.app import PER_MINUTE,POLLS_PER_MINUTE,SIGN_INS_PER_MINUTE,UPLOADS_PER_MINUTE,create_app
from account.db import MAX_LESSONS

JQ={'id':'00aa11bb','line':"`jq` is not installed on this machine. Don't rely on it.",'rule':'missing-program',
    'fact':{'type':'program-missing','name':'jq','via':'shell'},'added':'2026-12-01T10:00:00Z'}


def rows(service,query,*values):
    with psycopg.connect(service.database) as c: return c.execute(query,values).fetchall()


def as_person(service,number,login): service.github.state.person={'id':number,'login':login}


def cli_token(service,client,number=1001,login='octo-sam',name='macOS'):
    code=client.post('/api/device').json()['device_code']
    service.github.state.devices[code]['person']={'id':number,'login':login}
    return client.post('/api/device/token',json={'device_code':code,'name':name}).json()['token']


def bearer(token): return {'Authorization':f'Bearer {token}'}


def own(service): return {'Origin':service.base}


def test_web_sign_in_shows_the_account_and_sign_out_ends_it(service,browser):
    client,old=browser(),browser()
    assert 'Sign in with GitHub' in client.get('/').text
    page=client.get('/login')
    assert page.url.path=='/account' and 'octo-sam' in page.text and 'No rules yet' in page.text
    old.cookies.set('session',client.cookies['session'])
    assert old.get('/account').url.path=='/account'
    assert client.post('/logout',headers=own(service)).url.path=='/' and 'session' not in client.cookies
    assert old.get('/account').url.path=='/'  # a copy of the cookie is dead too


def test_the_database_cannot_sign_anyone_in_and_the_github_token_is_not_kept(service,browser):
    client=browser();client.get('/login');token=client.cookies['session']
    stored=rows(service,'SELECT token_hash FROM sessions')
    assert [bytes(r[0]) for r in stored]==[hashlib.sha256(token.encode()).digest()]
    everything=''.join(str(rows(service,f'SELECT * FROM {t}')) for t in ('users','sessions','lessons'))
    assert token not in everything and 'gho_' not in everything


def test_cookies_are_locked_down(service,browser):
    client=browser();client.follow_redirects=False
    first=client.get('/login').headers['set-cookie']
    assert 'HttpOnly' in first and 'SameSite=lax' in first and 'Max-Age=600' in first
    async def over_https():
        app=create_app(service.database,'a','b','https://account.example')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='https://account.example') as c: return await c.get('/login')
    reply=asyncio.run(over_https());cookie=reply.headers['set-cookie']
    assert cookie.startswith('__Host-login=') and 'Secure' in cookie and 'Path=/' in cookie and 'Domain' not in cookie
    assert reply.headers['strict-transport-security']
    with pytest.raises(ValueError): create_app(service.database,'a','b','http://account.example')


def test_a_sign_in_not_started_in_this_browser_is_refused(service,browser):
    victim,attacker=browser(),browser()
    attacker.follow_redirects=False
    link=attacker.get(attacker.get('/login').headers['location']).headers['location']  # the attacker's own finished sign-in
    assert victim.get(link).status_code==400 and 'session' not in victim.cookies
    victim.get('/login')
    assert victim.get('/auth/callback',params={'code':'x','state':'wrong'}).status_code==400
    assert victim.get('/auth/callback').status_code==400


def test_a_code_without_the_matching_verifier_is_refused(service,browser):
    client=browser();client.follow_redirects=False
    link=client.get(client.get('/login').headers['location']).headers['location']
    state=client.cookies['login'].split('.')[0]
    client.cookies.clear();client.cookies.set('login',state+'.another-verifier')
    reply=client.get(link)
    assert reply.status_code==400 and 'already used or has expired' in reply.text and not rows(service,'SELECT 1 FROM users')


def test_a_sign_in_link_opened_twice_says_to_start_again(service,browser):
    """A browser warning can throw away the first answer, cookies included, and then load the same link again. The answer
    must not be a 502 or 504: Cloudflare puts its own error page in place of those, so nobody would see ours."""
    client=browser();client.follow_redirects=False
    link=client.get(client.get('/login').headers['location']).headers['location'];started=client.cookies['login']
    assert client.get(link).status_code==303
    client.cookies.clear();client.cookies.set('login',started)
    again=client.get(link)
    assert again.status_code==400 and 'already used or has expired' in again.text and 'href="/"' in again.text and 'session' not in client.cookies
    client.cookies.clear();client.follow_redirects=True
    assert 'octo-sam' in client.get('/login').text and len(rows(service,'SELECT 1 FROM users'))==1


def test_an_unverified_github_email_says_what_to_do(service,browser):
    service.github.state.refuse='unverified_user_email'
    reply=browser().get('/login')
    assert reply.status_code==400 and 'verify your primary email address' in reply.text and not rows(service,'SELECT 1 FROM users')


def test_a_wrong_client_secret_is_our_fault_and_is_logged(service,browser,monkeypatch,capfd):
    monkeypatch.setattr(fake_github,'CLIENT_SECRET','changed-on-github')
    reply=browser().get('/login')
    assert reply.status_code==503 and 'already used' not in reply.text and not rows(service,'SELECT 1 FROM users')
    assert 'incorrect_client_credentials' in capfd.readouterr().out


def test_a_renamed_person_keeps_their_account_and_a_reused_name_gets_a_new_one(service,browser):
    browser().get('/login')
    as_person(service,1001,'sam-renamed');assert 'sam-renamed' in browser().get('/login').text
    as_person(service,2002,'octo-sam');browser().get('/login')
    assert sorted(rows(service,'SELECT github_id,login FROM users'))==[(1001,'sam-renamed'),(2002,'octo-sam')]


def test_command_line_sign_in(service,browser):
    client=browser()
    start=client.post('/api/device').json()
    poll=lambda:client.post('/api/device/token',json={'device_code':start['device_code'],'name':'Work laptop'})
    assert (poll().status_code,poll().json())==(202,{'waiting':'authorization_pending'})
    service.github.state.devices[start['device_code']]['person']={'id':1001,'login':'octo-sam'}
    done=poll().json()
    assert done['login']=='octo-sam' and client.get('/api/lessons',headers=bearer(done['token'])).json()=={'login':'octo-sam','lessons':[]}
    assert poll().status_code==400  # a code works once
    assert client.post('/api/logout',headers=bearer(done['token'])).status_code==200
    assert client.get('/api/lessons',headers=bearer(done['token'])).status_code==401


@pytest.mark.parametrize('error,words',[('expired_token','expired'),('access_denied','cancelled'),('odd','refused')])
def test_a_failed_device_sign_in_says_why(service,browser,error,words):
    client=browser();code=client.post('/api/device').json()['device_code']
    service.github.state.devices[code]['error']=error
    reply=client.post('/api/device/token',json={'device_code':code,'name':'x'})
    assert reply.status_code==400 and words in reply.json()['detail']


def test_a_browser_cookie_and_a_command_line_token_are_not_interchangeable(service,browser):
    client=browser();client.get('/login');cookie=client.cookies['session'];token=cli_token(service,client)
    assert client.get('/api/lessons').status_code==401 and browser().get('/api/lessons',headers=bearer(cookie)).status_code==401
    swapped=browser();swapped.cookies.set('session',token)
    assert swapped.get('/account').url.path=='/'
    for bad in ({},{'Authorization':'Bearer'},{'Authorization':'Basic '+token},bearer('x'*43)): assert browser().get('/api/lessons',headers=bad).status_code==401


def test_rules_are_saved_updated_shown_and_removed(service,browser):
    client=browser();token=cli_token(service,client)
    nasty={**JQ,'id':'00aa11cc','line':'<script>alert(1)</script> & "quotes"','fact':None}
    assert client.post('/api/lessons',headers=bearer(token),json={'lessons':[JQ,nasty]}).json()=={'saved':2}
    client.post('/api/lessons',headers=bearer(token),json={'lessons':[{**JQ,'line':'Changed.'}]})
    got=client.get('/api/lessons',headers=bearer(token)).json()['lessons']
    assert [(l['id'],l['line']) for l in got]==[(JQ['id'],'Changed.'),(nasty['id'],nasty['line'])] and got[0]['fact']['name']=='jq'
    page=client.get('/login').text
    assert 'Your rules (2)' in page and '<script>' not in page and '&lt;script&gt;' in page
    assert 'Your rules (1)' in client.post(f"/account/lessons/{nasty['id']}/delete",headers=own(service)).text


@pytest.mark.parametrize('change',[{'id':'x'},{'line':'a\nb'},{'line':'a\u202eb'},{'line':'a\u3164b'},{'line':'a\U000e0101b'},{'added':'0001-01-01T00:00:00+14:00'},{'added':'9999-12-31T23:59:00-14:00'},{'line':''},{'line':'x'*401},{'rule':'A B'},{'added':'2026-12-01'},
    {'fact':{'type':'other'}},{'fact':{'type':'program-missing','name':'../sh'}},{'fact':{'type':'program-missing','name':'jq\n'}},{'project':'secret'}])
def test_anything_but_a_rule_is_refused_and_nothing_is_saved(service,browser,change):
    client=browser();token=cli_token(service,client)
    assert client.post('/api/lessons',headers=bearer(token),json={'lessons':[JQ,{**JQ,'id':'00aa11cc',**change}]}).status_code==422
    assert not rows(service,'SELECT 1 FROM lessons')


def test_an_account_has_a_size_limit(service,browser):
    client=browser();token=cli_token(service,client)
    many=lambda start,n:{'lessons':[{**JQ,'id':f'{i:08x}'} for i in range(start,start+n)]}
    assert client.post('/api/lessons',headers=bearer(token),json=many(0,MAX_LESSONS)).status_code==200
    assert client.post('/api/lessons',headers=bearer(token),json=many(MAX_LESSONS,1)).status_code==409
    assert client.post('/api/lessons',headers=bearer(token),json=many(0,MAX_LESSONS+1)).status_code==422
    assert rows(service,'SELECT count(*) FROM lessons')==[(MAX_LESSONS,)]
    assert client.post('/api/lessons',headers=bearer(token),content=b' '*600_000).status_code==413
    assert client.post('/api/lessons',headers=bearer(token),content=iter([b'{}'])).status_code==413  # no declared length


def test_one_person_cannot_reach_anothers_data(service,browser):
    sam,eve=browser(),browser()
    sam_token=cli_token(service,sam);sam.post('/api/lessons',headers=bearer(sam_token),json={'lessons':[JQ]});sam.get('/login')
    as_person(service,6666,'eve');eve.get('/login');eve_token=cli_token(service,eve,6666,'eve')
    assert eve.get('/api/lessons',headers=bearer(eve_token)).json()['lessons']==[]
    for (session,) in rows(service,'SELECT s.id FROM sessions s JOIN users u ON u.id=s.user_id WHERE u.github_id=1001'):
        eve.post(f'/account/sessions/{session}/end',headers=own(service))
    eve.post(f"/account/lessons/{JQ['id']}/delete",headers=own(service))
    eve.post('/api/lessons',headers=bearer(eve_token),json={'lessons':[{**JQ,'line':'Eve was here.'}]})
    export=eve.get('/account/export').json()
    assert export['account']['login']=='eve' and [l['line'] for l in export['lessons']]==['Eve was here.'] and 'octo-sam' not in json.dumps(export)
    eve.post('/account/delete',headers=own(service),data={'confirm':'eve'})
    assert sam.get('/account').url.path=='/account' and sam.get('/api/lessons',headers=bearer(sam_token)).json()['lessons'][0]['line']==JQ['line']


def test_a_form_sent_from_anywhere_else_is_refused(service,browser):
    client=browser();client.get('/login')
    for headers in ({},{'Origin':'null'},{'Origin':'https://review.varuntx.us'}):
        for path in ('/logout','/account/sessions/1/end',f"/account/lessons/{JQ['id']}/delete",'/account/delete'):
            assert client.post(path,headers=headers,data={'confirm':'octo-sam'}).status_code==403
    assert client.get('/account').url.path=='/account' and rows(service,'SELECT count(*) FROM users')==[(1,)]


def test_deleting_an_account_leaves_nothing(service,browser):
    client=browser();token=cli_token(service,client);client.post('/api/lessons',headers=bearer(token),json={'lessons':[JQ]});client.get('/login')
    assert client.post('/account/delete',headers=own(service),data={'confirm':'wrong'}).status_code==400
    assert rows(service,'SELECT count(*) FROM users')==[(1,)]
    assert client.post('/account/delete',headers=own(service),data={'confirm':' Octo-Sam '}).url.path=='/'
    for table in ('users','sessions','lessons'): assert rows(service,f'SELECT count(*) FROM {table}')==[(0,)]
    assert client.get('/api/lessons',headers=bearer(token)).status_code==401


def test_signing_out_another_computer_and_expired_sign_ins(service,browser):
    client=browser();token=cli_token(service,client,name='Old laptop');page=client.get('/login').text
    assert 'Old laptop' in page and '(this browser)' in page
    old=rows(service,"SELECT id FROM sessions WHERE kind='cli'")[0][0]
    assert 'Old laptop' not in client.post(f'/account/sessions/{old}/end',headers=own(service)).text
    assert client.get('/api/lessons',headers=bearer(token)).status_code==401
    with psycopg.connect(service.database) as c: c.execute("UPDATE sessions SET expires_at=now()-interval '1 second'")
    assert client.get('/account').url.path=='/'
    client.get('/login');assert rows(service,'SELECT count(*) FROM sessions')==[(1,)]  # expired ones are cleared away


def test_rate_limits_are_per_address(service,browser):
    busy,calm=browser('busy'),browser('calm')
    codes=[busy.post('/api/device').status_code for _ in range(SIGN_INS_PER_MINUTE+3)]
    if 429 not in codes: codes=[busy.post('/api/device').status_code for _ in range(SIGN_INS_PER_MINUTE+3)]  # the minute turned over
    assert 429 in codes and calm.post('/api/device').status_code==200
    poller,uploader=browser('poller'),browser('uploader')  # twice the limit and more, in case the minute turns over
    assert 429 in [poller.post('/api/device/token',json={'device_code':'x','name':'x'}).status_code for _ in range(2*POLLS_PER_MINUTE+2)]
    assert 429 in [uploader.post('/api/lessons',json={'lessons':[]}).status_code for _ in range(2*UPLOADS_PER_MINUTE+2)]
    codes=[busy.get('/privacy').status_code for _ in range(2*PER_MINUTE+2)]
    assert 429 in codes and calm.get('/privacy').status_code==200 and busy.get('/healthz').status_code==200


def test_one_ipv6_connection_counts_once(service,browser):
    codes=[browser(f'2001:db8:1:2::{i:x}').post('/api/device').status_code for i in range(2*SIGN_INS_PER_MINUTE+2)]  # enough even if the minute turns over
    assert 429 in codes and browser('2001:db8:1:3::1').post('/api/device').status_code==200
    assert {browser(f'::ffff:198.51.100.{i}').post('/api/device').status_code for i in range(SIGN_INS_PER_MINUTE+2)}=={200}  # IPv4 written as IPv6


def test_a_slow_github_does_not_stop_the_rest(service,browser):
    client=browser();code=client.post('/api/device').json()['device_code'];service.github.state.delay=1.5
    try:
        with ThreadPoolExecutor(60) as pool:
            polls=[pool.submit(client.post,'/api/device/token',json={'device_code':code,'name':'x'}) for _ in range(70)]
            time.sleep(.3);start=time.monotonic()
            assert browser().get('/healthz').status_code==200 and time.monotonic()-start<.5
            codes=[p.result().status_code for p in polls]
    finally: service.github.state.delay=0
    assert set(codes)=={202,503,429}


def test_a_database_that_is_down_gives_a_short_answer(service,browser,monkeypatch):
    client=browser();client.get('/login');token=cli_token(service,client)
    def down(*args,**kwargs): raise PoolTimeout
    monkeypatch.setattr(service.app.state.db.pool,'connection',down)
    page,api=client.get('/account'),client.get('/api/lessons',headers=bearer(token))
    assert (page.status_code,api.status_code)==(503,503) and 'reach its database' in page.text and 'reach its database' in api.json()['detail']
    assert client.get('/healthz').status_code==200


def test_a_malformed_request_is_answered_briefly_and_not_repeated_back(service,browser):
    client=browser();client.get('/login')
    reply=client.post('/api/device/token',json={'device_code':'x','name':'y','secret-key':'secret-value'})
    assert reply.status_code==422 and len(reply.content)<200 and 'secret' not in reply.text
    assert client.post('/api/device/token',json={f'k{i}':1 for i in range(1000)}).status_code==413
    for path in ('/account/lessons/%00/delete','/account/sessions/99999999999999999999/end','/account/sessions/x/end'):
        assert client.post(path,headers=own(service)).status_code==422


def test_an_unexpected_error_says_nothing_and_keeps_the_headers(service,browser,monkeypatch,capfd):
    client=browser();client.get('/login')
    def broken(user): raise RuntimeError('octo-sam did this')
    monkeypatch.setattr(service.app.state.db,'lessons',broken)
    reply=client.get('/account')
    assert reply.status_code==500 and 'octo' not in reply.text and "default-src 'none'" in reply.headers['content-security-policy']
    out=''.join(capfd.readouterr());assert '"error": "RuntimeError"' in out and 'app.py:' in out and 'octo-sam' not in out


def test_a_push_that_races_a_deletion_saves_nothing(service,browser,monkeypatch):
    client=browser();token=cli_token(service,client);db=service.app.state.db;save=db.save_lessons
    def late(user,lessons): db.delete_user(user);save(user,lessons)
    monkeypatch.setattr(db,'save_lessons',late)
    reply=client.post('/api/lessons',headers=bearer(token),json={'lessons':[JQ]})
    assert reply.status_code==401 and 'deleted' in reply.json()['detail'] and not rows(service,'SELECT 1 FROM lessons')


def test_the_download_holds_every_stored_column_but_row_numbers_and_hashes(service,browser):
    client=browser();token=cli_token(service,client);client.post('/api/lessons',headers=bearer(token),json={'lessons':[JQ]});client.get('/login')
    export=client.get('/account/export').json()
    for table,row,left in (('users',export['account'],{'id'}),('lessons',export['lessons'][0],{'user_id'}),('sessions',export['signed_in'][0],{'user_id','token_hash'})):
        assert {c for c, in rows(service,'SELECT column_name FROM information_schema.columns WHERE table_name=%s',table)}-left==set(row)


def test_every_page_sends_the_security_headers(service,browser):
    client=browser()
    for path,status in (('/',200),('/privacy',200),('/healthz',200),('/nope',404),('/api/lessons',401),('/account/export',401),('/style.css',200)):
        reply=client.get(path)
        assert reply.status_code==status and "default-src 'none'" in reply.headers['content-security-policy'] and reply.headers['x-content-type-options']=='nosniff'
        assert ('no-store' in reply.headers['cache-control'])==(path!='/style.css')
    assert client.get('/docs').status_code==404 and client.get('/openapi.json').status_code==404


def test_pages_use_no_inline_code_the_policy_would_block(service,browser):
    client=browser();token=cli_token(service,client);client.post('/api/lessons',headers=bearer(token),json={'lessons':[JQ]})
    for path in ('/privacy','/','/login'):
        assert not re.search(r'<script|<style|\sstyle=|\son\w+=',client.get(path).text)


def test_starting_twice_applies_each_migration_once(service):
    service.app.state.db.migrate()
    assert rows(service,'SELECT count(*) FROM schema_migrations')==[(1,)]


def test_the_service_recovers_when_the_database_drops_its_connections(service,browser):
    client=browser();client.get('/login')
    with psycopg.connect(service.database,autocommit=True) as c:
        c.execute('SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()')
    assert client.get('/account').url.path=='/account' and client.get('/readyz').json()=={'ok':True}


def test_the_health_check_does_not_need_the_database_and_the_readiness_check_does(service,browser,monkeypatch):
    def down(): raise psycopg.OperationalError
    monkeypatch.setattr(service.app.state.db,'ready',down)
    assert browser().get('/healthz').status_code==200 and browser().get('/readyz').status_code==503


def test_logs_name_nobody(service,browser,capfd):
    client=browser('203.0.113.9');client.get('/login');token=cli_token(service,client)
    out=''.join(capfd.readouterr())
    assert '"event": "signed in"' in out
    for private in ('octo-sam','203.0.113.9',token,client.cookies['session'],'gho_'): assert private not in out
