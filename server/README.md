# The account service

The optional account behind `orchestra-review login`. It stores approved rules so another computer can be offered them. It never receives logs. [`templates/privacy.html`](account/templates/privacy.html) lists everything it stores, and has to stay true.

FastAPI, Postgres and GitHub sign-in. It is separate from the `orchestra-review` package, which keeps zero dependencies.

| File | What it does |
| --- | --- |
| [`account/app.py`](account/app.py) | routes, cookies, limits, input checks |
| [`account/db.py`](account/db.py) | every query; each one about a person's data takes their user id |
| [`account/github.py`](account/github.py) | web sign-in (with PKCE) and the device code for the command line |
| [`migrations/`](migrations/) | applied in name order at start, once each |

## Test

The tests run the real service against a real Postgres, with a strict stand-in for GitHub. **They erase the database they are given.**

```sh
pip install -r server/requirements.txt pytest
TEST_DATABASE_URL=postgresql://… pytest server/tests
```

## Run

```sh
docker build -f server/Dockerfile -t orchestra-review-account .
```

| Setting | Value |
| --- | --- |
| `DATABASE_URL` | the Postgres address |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | from a GitHub OAuth app with callback `<BASE_URL>/auth/callback` and **Enable Device Flow** ticked |
| `BASE_URL` | the public address, such as `https://account.varuntx.us` |
| `CLIENT_IP_HEADER` | `CF-Connecting-IP` behind Cloudflare. Leave it unset if anyone can reach the service without passing through that proxy: they could fake the address and dodge the rate limits. Behind any other proxy, set it to that proxy's header, or all visitors share one limit |

Run one process: the rate limits are counted in memory. `/healthz` says the process is up and never touches the database, so a free database can sleep; `/readyz` also checks the database.

## Design choices

- **Nothing from the account is trusted by the command line.** Pulled rules become proposals that a person approves by id.
- **The service starts GitHub's device flow itself,** so a token issued to some other GitHub app can't be passed off as a sign-in here.
- **Two kinds of token.** A browser's cookie can't call the API, and a computer's token can't open the account page or delete the account.
- **Only hashes of tokens are stored,** and GitHub's token is dropped as soon as it has said who the person is.
- **Forms check the `Origin` header.** `SameSite=Lax` alone would still accept a form from another `varuntx.us` subdomain.

## Not done yet

- Not deployed. Real GitHub sign-in is untested: only the stand-in has been used.
- Backups, and a restore from one, need setting up with the hosted database.
- The privacy page has to name the companies that host the service and its database once they are chosen, and any cookie that Cloudflare turns out to add.
