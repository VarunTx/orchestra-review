"""A reader for the small part of YAML the Archon pack is written in, so the tests need no YAML library.

Block mappings and block lists by indentation, `|` and `>` block text, double- or single-quoted strings, whole
numbers, true/false and plain one-line strings. Anything else (flow `[...]` and `{...}`, anchors, tags, inline
comments, multi-line plain text) raises, which keeps the pack's files inside what this reader understands."""
import json
import re

KEY=re.compile(r'([A-Za-z_][\w.-]*):(?:\s+(.*))?$')


class NotInSubset(ValueError):
    pass


def load(text):
    lines=text.split('\n')
    if any('\t' in line[:len(line)-len(line.lstrip())] for line in lines): raise NotInSubset('tab indentation')
    start=skip(lines,0)
    if start>=len(lines): return None
    value,end=block(lines,start,indent(lines[start]))
    if skip(lines,end)<len(lines): raise NotInSubset(f'line {end+1}: unexpected indentation')
    return value


def indent(line):
    return len(line)-len(line.lstrip(' '))


def skip(lines,i):
    while i<len(lines) and (not lines[i].strip() or lines[i].lstrip().startswith('#')): i+=1
    return i


def block(lines,i,depth):
    return sequence(lines,i,depth) if lines[i][depth:].startswith('- ') else mapping(lines,i,depth)


def mapping(lines,i,depth):
    out={}
    while True:
        i=skip(lines,i)
        if i>=len(lines) or indent(lines[i])<depth: return out,i
        match=KEY.match(lines[i][depth:]) if indent(lines[i])==depth else None
        if not match: raise NotInSubset(f'line {i+1}: expected `key: value` at column {depth+1}')
        key,rest=match[1],(match[2] or '').strip()
        if key in out: raise NotInSubset(f'line {i+1}: duplicate key {key}')
        if rest in ('|','|-','>','>-'): out[key],i=text_block(lines,i+1,depth,rest)
        elif rest: out[key]=scalar(rest,i);i+=1
        else:
            child=skip(lines,i+1)
            if child>=len(lines) or indent(lines[child])<=depth: raise NotInSubset(f'line {i+1}: {key} has no value')
            out[key],i=block(lines,child,indent(lines[child]))


def sequence(lines,i,depth):
    out=[]
    while True:
        i=skip(lines,i)
        if i>=len(lines) or indent(lines[i])<depth: return out,i
        if indent(lines[i])>depth or not lines[i][depth:].startswith('- '): raise NotInSubset(f'line {i+1}: expected a list item')
        item=lines[i][depth+2:]
        if item[:1] not in ('"',"'") and KEY.match(item.strip()):  # `- key: value` opens a mapping two columns in
            lines[i]=' '*(depth+2)+item
            value,i=mapping(lines,i,depth+2+indent(item))
            out.append(value)
        else: out.append(scalar(item.strip(),i));i+=1


def text_block(lines,i,depth,style):
    body=[]
    while i<len(lines) and (not lines[i].strip() or indent(lines[i])>depth): body.append(lines[i]);i+=1
    while body and not body[-1].strip(): body.pop()
    if not body: raise NotInSubset(f'line {i}: empty text block')
    margin=min(indent(line) for line in body if line.strip())
    body=[line[margin:] for line in body]
    if style.startswith('|'): text='\n'.join(body)
    else: text='\n'.join(' '.join(part.split('\n')) for part in '\n'.join(body).split('\n\n'))
    return text+('' if style.endswith('-') else '\n'),i


def scalar(text,i):
    if text.startswith('"'):
        try: return json.loads(text)
        except ValueError: raise NotInSubset(f'line {i+1}: a double-quoted string must also be valid JSON')
    if text.startswith("'"):
        if len(text)<2 or not text.endswith("'"): raise NotInSubset(f'line {i+1}: unclosed quote')
        return text[1:-1].replace("''","'")
    if text[0] in '[{&*!|>%@`#,?-' or ': ' in text or ' #' in text or text.endswith(':'):
        raise NotInSubset(f'line {i+1}: quote this value: {text}')
    if re.fullmatch(r'-?\d+',text): return int(text)
    if text in ('true','false'): return text=='true'
    if text in ('null','~','yes','no','on','off') or re.fullmatch(r'[-+]?(\d*\.\d+|\d+\.\d*)([eE][-+]?\d+)?',text):
        raise NotInSubset(f'line {i+1}: ambiguous plain value, quote it: {text}')
    return text
