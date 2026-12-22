"""A stand-in for GitHub's sign-in endpoints that checks what the real one checks: the client id and secret, the
redirect address, one-time codes, PKCE, and that a device code belongs to the app polling with it."""
import asyncio
import base64
import hashlib
import secrets
import urllib.parse

from fastapi import FastAPI,Request
from fastapi.responses import JSONResponse,RedirectResponse

CLIENT_ID,CLIENT_SECRET='test-client','test-secret'


def create(redirect_uri):
    app=FastAPI()
    app.state.person={'id':1001,'login':'octo-sam'}  # who is "at the keyboard" on GitHub
    app.state.codes,app.state.tokens,app.state.devices={}, {}, {}
    app.state.delay=0  # seconds GitHub takes to answer
    app.state.refuse=None  # an error code to answer a web sign-in with
    state=app.state

    @app.get('/login/oauth/authorize')
    def authorize(request:Request):
        q=request.query_params
        assert q['client_id']==CLIENT_ID and q['redirect_uri']==redirect_uri and q['code_challenge_method']=='S256' and 'scope' not in q
        code=secrets.token_hex(10);state.codes[code]=(q['code_challenge'],dict(state.person))
        return RedirectResponse(redirect_uri+'?'+urllib.parse.urlencode({'code':code,'state':q['state']}),302)

    @app.post('/login/device/code')
    async def device(request:Request):
        form=await request.form()
        assert form['client_id']==CLIENT_ID
        code=secrets.token_hex(20);user_code=f'{secrets.token_hex(2)}-{secrets.token_hex(2)}'.upper()
        state.devices[code]={'user_code':user_code,'person':None,'error':'authorization_pending'}
        return {'device_code':code,'user_code':user_code,'verification_uri':'https://github.com/login/device','expires_in':900,'interval':1}

    @app.post('/login/oauth/access_token')
    async def token(request:Request):
        form=await request.form();await asyncio.sleep(state.delay)
        if form.get('client_id')!=CLIENT_ID or 'device_code' not in form and form.get('client_secret')!=CLIENT_SECRET: return {'error':'incorrect_client_credentials'}
        if 'device_code' in form:
            entry=state.devices.get(form['device_code'])
            if not entry: return {'error':'incorrect_device_code'}
            if not entry['person']: return {'error':entry['error']}
            person=state.devices.pop(form['device_code'])['person']
        else:
            if state.refuse: return {'error':state.refuse}
            found=state.codes.pop(form.get('code'),None)  # a code works once
            digest=base64.urlsafe_b64encode(hashlib.sha256(form.get('code_verifier','').encode()).digest()).rstrip(b'=').decode()
            if form.get('redirect_uri')!=redirect_uri or not found or found[0]!=digest: return {'error':'bad_verification_code'}
            person=found[1]
        value='gho_'+secrets.token_hex(18);state.tokens[value]=person
        return {'access_token':value,'token_type':'bearer','scope':''}

    @app.get('/user')
    def user(request:Request):
        person=state.tokens.get(request.headers.get('authorization','').removeprefix('Bearer '))
        return person or JSONResponse({'message':'Bad credentials'},401)

    return app
