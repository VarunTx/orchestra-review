"""Signing in with GitHub: the web flow (with PKCE) for browsers and the device flow for the command line.

No scope is requested, so GitHub shares only the public profile. The access token is used once, to ask who the person
is, and is never stored or logged.
https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps (checked 2026-12-21)"""
import base64
import hashlib
import threading
import urllib.parse

import httpx

WAITING={'authorization_pending','slow_down'}
AT_ONCE=10  # calls to GitHub, so that a slow GitHub can't hold every worker thread


class GitHubError(Exception): pass


def challenge(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()


class GitHub:
    def __init__(self,client_id,client_secret,web='https://github.com',api='https://api.github.com'):
        self.client_id,self.client_secret,self.web,self.api=client_id,client_secret,web.rstrip('/'),api.rstrip('/')
        self.slots=threading.BoundedSemaphore(AT_ONCE)
        self.http=httpx.Client(timeout=5,headers={'Accept':'application/json','User-Agent':'orchestra-review-account'})

    def close(self): self.http.close()

    def _json(self,method,url,**kwargs):
        if not self.slots.acquire(timeout=1): raise GitHubError('GitHub is answering slowly')
        try:
            response=self.http.request(method,url,**kwargs)
            data=response.json()
        except (httpx.HTTPError,ValueError) as error: raise GitHubError(f'GitHub did not answer ({type(error).__name__})') from None
        finally: self.slots.release()
        if response.status_code>=400 or not isinstance(data,dict): raise GitHubError(f'GitHub answered {response.status_code}')
        return data

    def authorize_url(self,state,verifier,redirect_uri):
        return f'{self.web}/login/oauth/authorize?'+urllib.parse.urlencode({
            'client_id':self.client_id,'redirect_uri':redirect_uri,'state':state,
            'code_challenge':challenge(verifier),'code_challenge_method':'S256'})

    def exchange(self,code,verifier,redirect_uri):
        """(who, None), or (None, GitHub's error code) when only the person signing in can put it right."""
        data=self._json('POST',f'{self.web}/login/oauth/access_token',data={
            'client_id':self.client_id,'client_secret':self.client_secret,'code':code,'redirect_uri':redirect_uri,'code_verifier':verifier})
        if data.get('error') in ('bad_verification_code','unverified_user_email'): return None,data['error']
        if not data.get('access_token'): raise GitHubError(f"GitHub refused the sign-in ({str(data.get('error') or 'no reason given')[:60]})")
        return self.who(data['access_token']),None

    def start_device(self):
        data=self._json('POST',f'{self.web}/login/device/code',data={'client_id':self.client_id})
        if not data.get('device_code'): raise GitHubError('GitHub did not issue a code')
        return {k:data.get(k) for k in ('device_code','user_code','verification_uri','expires_in','interval')}

    def poll_device(self,device_code):
        """(who, None) once the person has approved, or (None, GitHub's error code). The code only works with our own
        client id, so a token issued to some other app can never be passed off as a sign-in here."""
        data=self._json('POST',f'{self.web}/login/oauth/access_token',data={
            'client_id':self.client_id,'device_code':device_code,'grant_type':'urn:ietf:params:oauth:grant-type:device_code'})
        if data.get('access_token'): return self.who(data['access_token']),None
        return None,str(data.get('error') or 'unknown')

    def who(self,token):
        data=self._json('GET',f'{self.api}/user',headers={'Authorization':f'Bearer {token}'})
        if not isinstance(data.get('id'),int) or not isinstance(data.get('login'),str): raise GitHubError('GitHub sent no user')
        return data['id'],data['login']
