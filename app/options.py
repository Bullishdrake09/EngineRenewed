"""Shared GUI, terminal and API settings for the inference service."""
from __future__ import annotations

import argparse
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import engine as E

PROFILE = E.STATE / 'server.json'
# key -> display name, factory value, minimum, maximum, help
SERVER = {
    'host': ('Listen address', '127.0.0.1', None, None, 'Use 127.0.0.1 for this PC. Other IPv4 interfaces require an API key.'),
    'port': ('Port', 8081, 1, 65535, 'TCP port used by external clients.'),
    'alias': ('Model alias', 'opal', None, None, 'Model ID returned by /v1/models.'),
    'max_context': ('Context tokens', E.CONTEXT, 2, E.CONTEXT, 'Includes both input and output tokens. Large contexts use more RAM.'),
    'max_tokens': ('Output tokens', 0, 0, E.CONTEXT, 'Default when the client omits the limit. Set 0 for the available context.'),
    'max_queue': ('Queue length', 8, 0, 100000, 'Maximum waiting inference requests. Set 0 to reject waiting requests.'),
    'queue_timeout': ('Queue timeout (s)', 300, 0, 86400, 'Set 0 to wait without a deadline.'),
    'max_payload_mib': ('Request limit (MiB)', 16, 1, 2048, 'Maximum JSON request size.'),
    'allowed_host': ('Additional hosts', '', None, None, 'Comma-separated hostnames to accept in the Host header.'),
    'cors_origin': ('Allowed web origins', '', None, None, 'Comma-separated origins for browser clients, e.g. http://localhost:3000.'),
}
PORTABLE = {
    'threads': ('CPU threads', 0, 0, 1024, '0 selects up to eight workers automatically.'),
    'gpu_mib': ('OpenCL memory (MiB)', 0, 0, 1048576, '0 selects the automatic budget. The driver also needs memory.'),
    'prefix_cache': ('Reuse exact prefixes', True, None, None, 'Skip processing an identical cached input prefix.'),
    'fast_cpu': ('Optimized CPU kernels', True, None, None, 'Use AVX2, FMA and F16C when available. Turn off to use baseline x64.'),
}
SAMPLING = {
    'temperature': ('Temperature', 1.0, 0, 100, '0 selects the most likely token.'),
    'top_k': ('Top K', 20, -1, 248320, '0 or -1 disables the candidate count limit.'),
    'top_p': ('Top P', 0.95, 0.000001, 1, 'Keep the smallest set reaching this cumulative probability.'),
    'min_p': ('Min P', 0.0, 0, 1, 'Minimum probability relative to the most likely token.'),
    'seed': ('Seed', -1, -1, 4294967295, '-1 selects a random seed.'),
    'repetition_penalty': ('Repetition penalty', 1.0, 0.000001, 100, '1 disables the multiplicative penalty.'),
    'frequency_penalty': ('Frequency penalty', 0.0, -100, 100, 'Amount subtracted per occurrence in the recent window.'),
    'presence_penalty': ('Presence penalty', 0.0, -100, 100, 'Amount subtracted for tokens already in the recent window.'),
    'penalty_last_n': ('Penalty window', 64, 0, 4096, 'Recent tokens included in repetition, frequency and presence penalties.'),
    'enable_thinking': ('Thinking', True, None, None, 'Default for requests using the Opal message template. Raw completions bypass the template.'),
}
ALL = {**SERVER, **PORTABLE, **SAMPLING}
BASE = {k: spec[1] for k, spec in ALL.items()}
BASE['device'] = E.AUTO
schema = json.loads((E.ASSETS / 'basalt_config.schema.json').read_text(encoding='utf-8-sig'))
# Public listener, model and shared sampling controls have dedicated fields.
# The special one-shot CLI, mock, scripting and web UI modes are not server options.
RESERVED = {k.replace('_','-') for k in ALL} | {
    'web-port','web-host','open','mock-engine','script','serve','tokens','tokens-file',
    'image','image-at','image-pad-id','prefill-until'
}
NATIVE = {}
for group, node in [('Server',schema['properties']['server']),
                    ('Model',schema['$defs']['modelSettings']),
                    ('Engine',schema['$defs']['engineFlags'])]:
    for k, spec in node['properties'].items():
        if k not in RESERVED:
            NATIVE[k] = (group,spec)


def factory():
    return dict(BASE, native={})


def value(key, v):
    label, default, low, high, _ = ALL[key]
    if type(default) is bool:
        if type(v) is not bool:
            raise ValueError(f'{label} must be true or false.')
    elif type(default) is str:
        if not isinstance(v, str) or any(ord(c)<32 for c in v):
            raise ValueError(f'Invalid {label.lower()}.')
        v = v.strip()
    elif (type(v) not in (int,float) or (type(default) is int and type(v) is not int)
          or not low <= v <= high or not math.isfinite(v)):
        kind = 'a whole number' if type(default) is int else 'a number'
        raise ValueError(f'{label} must be {kind} between {low} and {high}.')
    return v


def native_value(flag, raw):
    if flag not in NATIVE:
        raise ValueError('Unknown Blackwell option --'+str(flag))
    spec = NATIVE[flag][1]
    if not raw.strip():
        return None
    try:
        v = json.loads(raw)
    except ValueError:
        v = raw.strip()
    if 'enum' in spec and v not in spec['enum'] and raw in spec['enum']:
        v = raw
    if 'enum' in spec and v not in spec['enum']:
        raise ValueError(f'--{flag} accepts '+', '.join(map(str,spec['enum'])))
    if spec.get('type')=='boolean' and type(v) is not bool:
        raise ValueError(f'--{flag} must be true or false.')
    if spec.get('type')=='array' and not isinstance(v,list):
        raise ValueError(f'--{flag} requires an array such as [1, 2].')
    if not isinstance(v,(str,float,int,list)) or isinstance(v,list) and not all(type(x) in (str,int,float) for x in v):
        raise ValueError('Invalid value for --'+flag)
    json.dumps(v,allow_nan=False)
    return v


def raw_value(v):
    return v if isinstance(v,str) else json.dumps(v,ensure_ascii=False)


def checked(data):
    if not isinstance(data,dict):
        raise ValueError('Expected a settings object.')
    result = factory()
    for k,v in data.items():
        if k == 'native' and isinstance(v,dict):
            for flag, arg in v.items():
                opt = native_value(flag,raw_value(arg))
                if opt is not None:
                    result[k][flag] = opt
        elif k in ALL:
            result[k] = value(k,v)
        elif k=='device' and isinstance(v,str):
            result[k]=v
        else:
            raise ValueError('Unknown or invalid setting '+str(k))
    if not re.fullmatch(r'[A-Za-z0-9._/-]{1,128}', result['alias']):
        raise ValueError('Use letters, numbers, dots, slashes, dashes or underscores in the alias.')
    if result['host']=='localhost':
        result['host']='127.0.0.1'
    try:
        ipaddress.IPv4Address(result['host'])
    except ValueError:
        raise ValueError('Enter an IPv4 listen address such as 127.0.0.1 or 0.0.0.0.') from None
    if result['max_tokens']>result['max_context']:
        raise ValueError('Output tokens cannot exceed the context size.')
    return result


def check_key(cfg,key):
    if key and (not key.isascii() or not key.isprintable() or ' ' in key):
        raise ValueError('Use an API key without spaces or non-ASCII characters.')
    if not ipaddress.IPv4Address(cfg['host']).is_loopback and len(key)<16:
        raise ValueError('Network access requires an API key of at least 16 characters.')


def read(path):
    return checked(json.loads(Path(path).read_text(encoding='utf-8-sig')))


def save(path,cfg):
    path=Path(path)
    if path.suffix.lower()!='.json':
        raise ValueError('Save settings as a .json file.')
    data=json.dumps(checked(cfg),indent=2,ensure_ascii=False)+'\n'
    temp=path.with_name(path.name+'.tmp')
    temp.write_text(data,encoding='utf8')
    temp.replace(path)


def select(pref,devices):
    if pref in (E.AUTO,'auto'):
        return None
    for d in devices:
        if pref in (d.label, d.kind+':'+d.id, d.kind if d.kind=='cpu' else d.label):
            return d
    raise ValueError(f'The selected device is unavailable ({pref}). Choose another processing device.')


def arguments(argv):
    p=argparse.ArgumentParser(description='EngineRenewed local Opal inference server',allow_abbrev=False)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument('--serve', action='store_true',help='Run without a window until interrupted.')
    mode.add_argument('--start', action='store_true',help='Start the server when the window opens.')
    mode.add_argument('--list-devices',action='store_true',help='List the device IDs and exit.')
    p.add_argument('--config',type=Path,help='Load an exported JSON profile.')
    p.add_argument('--model',type=Path,help='Path to the .kryonix model.')
    p.add_argument('--api-key-file', type=Path,help='Read the first line as the API key. Alternatively set ENGINERENEWED_API_KEY.')
    p.add_argument('--device',help='auto, cpu, cl:INDEX or cuda:UUID')
    for k,(label,default,_,_,hint) in ALL.items():
        kwargs={'action':argparse.BooleanOptionalAction} if type(default) is bool else {'type':type(default)}
        p.add_argument('--'+k.replace('_','-'),help=hint,**kwargs)
    extra=p.add_argument_group('Blackwell options')
    for k,(_,spec) in sorted(NATIVE.items()):
        kw={'nargs':'?', 'const':'true'} if spec.get('type')=='boolean' else {}
        extra.add_argument('--'+k,dest='basalt_'+k,help=spec.get('description','').replace('%','%%'),**kw)
    args=p.parse_args(argv)
    cfg=read(args.config) if args.config else (read(PROFILE) if PROFILE.exists() and not (args.serve or args.list_devices) else factory())
    for k,v in vars(args).items():
        if v is not None:
            if k.startswith('basalt_'):
                cfg['native'][k[7:]]=native_value(k[7:],v)
            elif k in BASE:
                cfg[k]=v
    key=os.environ.get('ENGINERENEWED_API_KEY','')
    if args.api_key_file:
        with args.api_key_file.open(encoding='utf-8-sig') as file:
            key=file.readline().strip()
    return args,checked(cfg),key
