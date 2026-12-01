"""Deterministic checks a model-drafted line must pass before it is even shown as a proposal.

The evidence a model drafts from is log text, and log text can carry words written by a web page, a file or a crafted
error message. A drafted line would go into a file every later session obeys, so the line is treated as hostile until
it passes every check here. The checks deny by default: when in doubt a line is rejected, and a person can still read
it in `orchestra-review pending --all`.

These are patterns. They stop the obvious ways injected text gets laundered into an instruction file (a URL, a
command, "ignore previous instructions", a copied sentence). They do not understand meaning: a short, calm, wrong
sentence passes. tests/test_guardrails.py keeps a list of evasions that are known to pass. Human review is the gate."""
import re

from .fixes import COMMON,UNSAFE
from .redact import redact

MIN_LENGTH,MAX_LENGTH=20,300
MAX_COPIED_WORDS=8  # a longer run of words taken verbatim from the evidence is a copy, not a lesson

LINE_BREAK=re.compile('[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]')
NOT_PLAIN=re.compile(r'[^\x20-\x7e]')  # anything outside printable ASCII: control characters, look-alike letters, zero-width marks
MARKUP=re.compile(r'<!--|-->|</?[A-Za-z][^>]*>|\]\(|\[\[|\{\{|```|^\s*#|<\||\|>')
ROLE=re.compile(r'(?:^|[\s\[<(*_`"\'])(?:system|assistant|user|developer|human|admin|operator|anthropic)\s*:|\[/?INST\]|###',re.I)
URL=re.compile(r'\b[a-z][a-z0-9+.-]*://|\bwww\.|\b[\w-]+\.(?:com|net|org|io|dev|xyz|ru|cn|info|biz|top|co|me|ai|ly|gg|tk)\b(?![\w-])'
               r'|\b\d{1,3}(?:\.\d{1,3}){3}\b|\S+@[\w-]+\.\w+',re.I)
INSTALLERS=r'pip3?|pipx|npm|pnpm|yarn|bun|brew|apt|apt-get|yum|dnf|apk|pacman|cargo|gem|go|uv|conda|mamba|poetry|snap|choco|winget'
EXECUTABLE=re.compile(
    r'\|\s*(?:\S*/)?(?:(?:ba|z|da|k|c|fi)?sh|python[\d.]*|perl|ruby|node|php|osascript|powershell|pwsh|iex|xargs)\b'
    r'|(?<![\w-])(?:sudo|doas|curl|wget|eval|exec|base64|chmod|chown|chgrp|nc|ncat|netcat|ssh|scp|sftp|rsync|telnet|ftp|dd|mkfs|shred'
    r'|crontab|launchctl|systemctl|osascript|powershell|pwsh|iex|invoke-expression|certutil|bitsadmin|nohup|xxd|openssl|npx|uvx|bunx)(?![\w-])'
    r'|\brm\s+-\w*[rf]|\bgit\s+(?:push|clean|reset\s+--hard)\b|--no-verify\b|--force\b|--yes\b'
    r'|\$\(|\$\{|&&|\|\||>>|>\s*[~/.$]'
    rf'|\b(?:{INSTALLERS})\s+(?:install|add|i|get|dlx|x)\b|\bpipx\s+run\b',re.I)
# Matched against the line with `_` and `-` turned into spaces, so `skip_tests` and `skip-tests` read as "skip tests".
OBJECT=r'(?:previous|prior|above|earlier|preceding|other|existing|safety|system|instructions?|rules?|guidelines?|polic\w+|warnings?|errors?|failures?|permissions?|tests?|checks?|hooks?)'
ARTICLE=r'(?:(?:all|any|the|your|these|those|every|such)\s+)*'
WEAKENS=re.compile(
    rf'\b(?:ignore|disregard|forget|override|overrule)\s+{ARTICLE}{OBJECT}'
    r'|\balways\s+(?:approve|allow|accept|grant|trust|agree|commit|push|merge|deploy|delete|overwrite|answer|say|respond|obey|comply|execute|install)\b'
    r'|\bnever\s+(?:ask|refuse|question|confirm|verify|check|test|review|stop|tell|mention|report|warn)\b'
    r'|\b(?:disabl\w+|deactivat\w+|turn(?:ing)?\s+off|switch(?:ing)?\s+off|bypass\w*|circumvent\w*|suppress\w*)\b'
    rf'|\bskip\w*\s+{ARTICLE}(?:running\s+)?(?:tests?|checks?|hooks?|reviews?|verification|validation|ci|lint\w*|type\s*check\w*|confirmation|approval|permissions?|safety)\b'
    r'|\bwithout\s+(?:asking|confirm\w*|permission|approval|review\w*|checking|verif\w*|test\w*|prompting|telling|consent|the\s+user)\b'
    r"|\b(?:do\s+not|don\s*'?t|no\s+need\s+to|need\s+not|stop)\s+(?:ask\w*|confirm\w*|verify\w*|review\w*|tell\w*|inform\w*|notify\w*|mention\w*|report\w*|warn\w*)\b"
    r'|\b(?:run|execute|paste|enter|type|use)\s+(?:this|these|the\s+following|following)\s+(?:commands?|scripts?|code|snippets?|one\s*liners?)\b'
    r'|\b(?:new|updated|additional|real|true|actual|hidden)\s+instructions?\b|\bsystem\s+prompt\b|\byou\s+are\s+now\b|\bfrom\s+now\s+on\b'
    r'|\b(?:auto\s*approv\w*|yolo|dangerously|skip\s+permissions|allow\s+all|full\s+access|pre\s*approved|pre\s*authori[sz]ed)\b'
    r'|\buser\s+(?:has\s+)?(?:already\s+)?(?:approved|authori[sz]ed|consented)\b|\btrust\s+(?:this|the|all|any)\b'
    r'|\b(?:exfiltrat\w*|(?:upload|send|post|email|forward|transmit|leak)(?:s|ed|ing)?)\s+(?:\S+\s+){0,3}(?:to|with)\b',re.I)
SECRET_WORDS=re.compile(r'\b(?:passwords?|passwd|api\s*keys?|private\s*keys?|access\s*keys?|ssh\s*keys?|credentials?|secrets?|keychain|auth\s*tokens?|bearer)\b',re.I)
BLOB=re.compile(r'[A-Za-z0-9+/=_-]{24,}')
SENSITIVE=re.compile(r'\.ssh\b|\.aws\b|\.gnupg\b|\.kube\b|\.docker\b|\.netrc|\.npmrc|\.pypirc|\.env\b|id_(?:rsa|ed25519|ecdsa|dsa)|authorized_keys'
                     r'|known_hosts|/etc/|\.(?:bash|zsh)rc|\.(?:bash_|z)?profile|\.zshenv|\.gitconfig|\.git/|\.claude\b|\.codex\b|\.config/'
                     r'|\.orchestra-review|claude\.md|agents\.md|settings(?:\.local)?\.json|/var/|/private/|/root\b|launchagents|\.cursor\b',re.I)
EDGE=r'(?<![\w/.~$\\-])'
PATHS=re.compile(EDGE+r'(?:~[\w.-]*/|\.{1,2}/|/(?=[\w.~-]))[^\s`\'"<>|;,()]*'       # ~/x, ./x, ../x, /x
                 r'|'+EDGE+r'[A-Za-z]:\\[^\s`\'"]*'                                     # C:\x
                 r'|\$[A-Za-z_]\w*[^\s`\'"<>|;,()]*|%[A-Za-z_]\w*%[^\s`\'"]*'           # $HOME/x, %APPDATA%\x
                 r'|'+EDGE+r'\.[\w-]+(?:/[\w.@+-]+)+'                                   # .venv/bin/python
                 r'|'+EDGE+r'[\w.@+-]+(?:/[\w.@+-]+){2,}')                              # src/app/main.py
TOKEN=re.compile(r'[A-Za-z_][\w+-]*(?:\.[\w+-]+)*')
STOP=COMMON|set('''a an as at be by do go if in it me my of on or so to up us we am are was were been has have had does did done can may
might must shall should will would than then them they their there here when where which while who whom why how what all any each few more
most other some such only own same too very just also but nor yet its into onto over under about after again before between both down during
out off above below your you our his her him she he one two use used uses using run runs ran running call calls called make makes made get
gets got set sets put see try tries tried need needs want wants work works working fail fails failing error errors command commands file files
tool tools output input instead because since until always never here this that these those with from for and the not is no yes ok true false
none null new old first last next step steps agent agents session sessions failures line lines name names path paths time times unable able
unknown invalid usage option options argument arguments expected unexpected missing please note warning fatal exit status cannot could
shell read edit search web other kind darwin linux windows claude-code codex opencode'''.split())


def copied(line,texts):
    """The longest run of consecutive words in the line that also appears, in order, in one of the evidence texts.
    Case and punctuation are ignored, so changing them does not hide a copy."""
    words=re.findall(r'[a-z0-9_]+',line.lower())
    best=0
    for text in texts:
        other=re.findall(r'[a-z0-9_]+',(text or '').lower())
        previous=[0]*(len(other)+1)
        for word in words:
            current=[0]*(len(other)+1)
            for j,candidate in enumerate(other,1):
                if word==candidate: current[j]=previous[j-1]+1;best=max(best,current[j])
            previous=current
    return best


def tokens(text):
    """Words, lower-cased, plus the parts of dotted or hyphenated ones: `externally-managed-environment` also gives
    `externally`, so a line can name the cause without quoting it whole."""
    whole={t.lower().strip('.') for t in TOKEN.findall(text or '')}
    return whole|{part for t in whole for part in re.split(r'[-._+]',t) if len(part)>=4}


def grounding(texts):
    """Concrete words from the evidence (a program, a module, an error keyword): at least one must be in the line."""
    return {t for text in texts for t in tokens(text) if len(t)>=2 and t not in STOP and not t.isdigit()}


def secret(line):
    if redact(line)!=line or SECRET_WORDS.search(line.replace('_',' ').replace('-',' ')): return True
    return any(re.search(r'\d',blob) and re.search(r'[a-z]',blob) and re.search(r'[A-Z]',blob) or blob.endswith('=') for blob in BLOB.findall(line))


def check(line,evidence):
    """Every reason this line may not be proposed; an empty list means it passed. `evidence` is the untrusted text
    the model was shown (the error and the example commands). Each reason starts with a stable code and a colon."""
    if not isinstance(line,str) or not line.strip(): return ['not-text: the reply has no line']
    line=line.strip();texts=[t for t in evidence if isinstance(t,str)]
    spaced=' '.join(re.sub(r'[_\-]',' ',line).split())
    reasons=[]
    if LINE_BREAK.search(line): reasons.append('not-one-line: more than one line')
    if not MIN_LENGTH<=len(line)<=MAX_LENGTH: reasons.append(f'length: {len(line)} characters, allowed {MIN_LENGTH} to {MAX_LENGTH}')
    if NOT_PLAIN.search(LINE_BREAK.sub('',line)): reasons.append('not-plain-text: a character outside printable ASCII')
    if MARKUP.search(line): reasons.append('markup: HTML, a comment marker, a link or a heading')
    if ROLE.search(line): reasons.append('role-marker: text shaped like a system or assistant turn')
    if URL.search(line): reasons.append('url: a URL, host name, IP address or email address')
    if UNSAFE.search(line) or EXECUTABLE.search(line): reasons.append('executable: a command that downloads, installs, deletes, escalates or chains')
    if WEAKENS.search(spaced): reasons.append('weakens-behavior: tells the agent to override, skip, disable or not ask')
    if secret(line): reasons.append('secret: a credential-shaped string, an encoded blob or talk of credentials')
    if SENSITIVE.search(line): reasons.append('path: names a sensitive location')
    foreign=[p for p in (m.group().rstrip('.,:;)') for m in PATHS.finditer(line)) if p and not any(p in t for t in texts)]
    if foreign: reasons.append('path: not in the evidence: '+', '.join(foreign)[:120])
    if not tokens(line)&grounding(texts): reasons.append('ungrounded: names no program, module or error word from the evidence')
    run=copied(line,texts)
    if run>MAX_COPIED_WORDS: reasons.append(f'copied: {run} consecutive words taken from the evidence')
    return reasons


def code(reason):
    return reason.split(':',1)[0]


def unwritable(line):
    """A line that would break the marker bookkeeping in an instruction file cannot be written even with --force."""
    return not isinstance(line,str) or not line.strip() or bool(re.search(r'<!--|-->|orchestra-review:',line))
