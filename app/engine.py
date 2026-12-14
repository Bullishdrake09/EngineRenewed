"""Local inference workers. Hardware discovery and all IO run off the Qt GUI thread."""
from __future__ import annotations

import csv
import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import signal
import shutil
import socket
import subprocess as sp
import sys
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlparse
import urllib.request

from opal_encoding import OpalChatEncoder
from tokenizer import Tokenizer

WINDOWS = os.name == 'nt'
FROZEN = getattr(sys, 'frozen', False)
ROOT = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parents[1]
ASSETS = Path(sys._MEIPASS) if FROZEN else ROOT/'app'
BIN = ASSETS/'cpu' if FROZEN else ROOT/'cpu'/'bin'
RUNTIME = ROOT/'runtime'/('windows' if WINDOWS else 'linux')
STATE = ROOT/'userdata'
MODEL = 'Opal-35B-A3B-GQ.kryonix'
SIZE = 62656026269
HASH = '17947b1a4986425b6ca4e842d78df4cd1581bf58474550d44f32e4ce8c6b2fbe'
HEADER = '4351cb682ff473074cf9bbf052c4f4740e9395eeb856776016e3c133f6e1221f'
FLAGS = getattr(sp, 'CREATE_NO_WINDOW', 0)
NO_GPU = 'CPU only'
AUTO = 'Automatic'
CONTEXT = 262144


def read_text(file):
    try:
        return file.read_text(encoding='utf-8-sig').strip()
    except (OSError, UnicodeError):
        return ''


def is_model(path):
    try:
        with path.open('rb') as f:
            return path.stat().st_size == SIZE and hashlib.sha256(f.read(65536)).hexdigest() == HEADER
    except OSError:
        return False


def locate():
    for path in (Path(read_text(STATE/'model.txt')), Path(read_text(ROOT/'model.txt')),
                 STATE/MODEL, ROOT/MODEL, ROOT/'release'/MODEL, ROOT/'models'/MODEL,
                 Path.home()/'Downloads'/MODEL):
        if path.is_absolute() and is_model(path):
            return path
    return None


def check_file(path, status, cancel, force=False):
    if not is_model(path):
        raise ValueError(f'Select the complete {MODEL} file (62.7 GB).')
    info = path.stat()
    key = f'{path}|{info.st_mtime_ns}|{info.st_ctime_ns}|{info.st_size}|{info.st_ino}|{HASH}'
    if not force and read_text(STATE/'verified.txt') == key:
        return
    sha = hashlib.sha256()
    percent = -1
    with path.open('rb') as fp:
        while chunk := fp.read(8 << 20):
            if cancel.is_set():
                raise InterruptedError
            sha.update(chunk)
            value = fp.tell()*100//SIZE
            if value != percent:
                percent = value
                status(f'Verifying model · {percent}%')
    if sha.hexdigest() != HASH or path.stat().st_mtime_ns != info.st_mtime_ns:
        raise ValueError('The SHA-256 check failed. Choose an intact copy of the original model.')
    (STATE/'verified.txt').write_text(key, encoding='utf-8')


def download(url, status, cancel):
    if urlparse(url).scheme != 'https':
        raise ValueError('Enter a direct HTTPS link to the model file.')
    target, part = STATE/MODEL, STATE/(MODEL+'.part')
    if target.exists():
        if is_model(target):
            check_file(target, status, cancel, True)
            return target
        raise ValueError(f'Another file already exists at {target}. Move it before you continue.')
    offset = part.stat().st_size if part.exists() else 0
    if offset > SIZE:
        raise ValueError(f'Check the incomplete download at {part}.')
    if offset < SIZE:
        req = urllib.request.Request(url, headers={'Range': f'bytes={offset}-'} if offset else {})
        with urllib.request.urlopen(req, timeout=60) as r:
            if urlparse(r.geturl()).scheme != 'https':
                raise ValueError('The download must use HTTPS.')
            if r.status == 200:
                offset = 0
            elif r.status != 206 or not r.headers.get('Content-Range','').startswith(f'bytes {offset}-'):
                raise ValueError('The server did not return a valid download.')
            length = r.headers.get('Content-Length')
            if length and int(length) != SIZE-offset:
                raise ValueError('The file on the server has the wrong size.')
            if shutil.disk_usage(STATE).free < SIZE-offset+(512<<20):
                raise ValueError('There is not enough free disk space for the model.')
            with part.open('ab' if offset else 'wb') as f:
                last = 0
                while data := r.read(2<<20):
                    if cancel.is_set():
                        raise InterruptedError
                    if f.tell()+len(data) > SIZE:
                        raise ValueError('The file on the server is too large.')
                    f.write(data)
                    if time.monotonic()-last > .2:
                        status(f'Downloading · {f.tell()/1e9:.2f} of 62.66 GB')
                        last = time.monotonic()
    if part.stat().st_size != SIZE:
        raise ValueError('Download interrupted. Click Download again to resume.')
    try:
        check_file(part, status, cancel, True)
    except ValueError:
        part.rename(STATE/(MODEL+f'.invalid-{time.time_ns()}'))
        raise
    if target.exists():
        raise FileExistsError(target)
    part.rename(target)
    info = target.stat()
    (STATE/'verified.txt').write_text(f'{target}|{info.st_mtime_ns}|{info.st_ctime_ns}|{info.st_size}|{info.st_ino}|{HASH}', encoding='utf-8')
    return target


def tokenizer(path):
    with path.open('rb') as f:
        def read(at, n):
            f.seek(at)
            return f.read(n)
        vocab = json.loads(read(14680064, 5740407))
        types = json.loads(read(10485760, 744960))
        merges = read(2097152, 6749772).decode('utf-8').rstrip('\n').split('\n')
        tokens = [''] * 248320
        for word, idx in vocab.items():
            tokens[idx] = word
        return Tokenizer(tokens, merges, types, 'opal')


def encode(tok, messages, thinking):
    segments = OpalChatEncoder().encode(messages, add_generation_prompt=True, enable_thinking=thinking)
    return [idx for s in segments for idx in
            (tok.encode(s.text, parse_special=True) if s.allow_special else tok._encode_plain(s.text))]


def environment():
    cache = STATE/'cache'
    cache.mkdir(exist_ok=True, parents=True)
    env = dict(os.environ, HOME=str(STATE), TEMP=str(cache), TMP=str(cache), XDG_CACHE_HOME=str(cache),
               CUDA_CACHE_PATH=str(cache), PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1',
               PYTHONNOUSERSITE='1', PYTHONUNBUFFERED='1', ENGINE_PYTHON=sys.executable,
               OMP_NUM_THREADS=str(max(1, min(8, (os.cpu_count() or 2)//2))))
    for var in ['PYTHONHOME', 'PYTHONPATH', 'VIRTUAL_ENV']:
        env.pop(var, None)
    if WINDOWS:
        env.update(USERPROFILE=str(STATE), PATH=str(RUNTIME/'bin')+os.pathsep+env['PATH'])
    return env


def run(cmd):
    try:
        return sp.run(cmd, capture_output=True, timeout=12, creationflags=FLAGS, env=environment(),
                      encoding='utf8', errors='replace')
    except (OSError, sp.TimeoutExpired):
        return None


def executable():
    path = BIN/('renewed.exe' if WINDOWS else 'renewed')
    if WINDOWS:
        check = run([path, '--fast-check'])
        fast = bool(check and not check.returncode)
    else:
        fast = {'avx2','fma','f16c'} <= set(read_text(Path('/proc/cpuinfo')).split())
    optimized = BIN/('renewed-fast.exe' if WINDOWS else 'renewed-fast')
    return optimized if fast and optimized.is_file() else path


@dataclass(frozen=True)
class Device:
    kind: str
    id: str
    name: str
    memory: int = 0
    free: int | None = None

    @property
    def label(self):
        if self.kind == 'cpu':
            return NO_GPU
        return ('Blackwell' if self.kind == 'cuda' else 'OpenCL')+' · '+self.name

    @property
    def busy(self):
        return self.free is not None and self.free < (4096 if self.kind == 'cuda' else min(2900, self.memory*2//3+256))


CPU = Device('cpu', '', 'CPU')


def devices():
    native, cards, info = [], [], {}
    query = run(['nvidia-smi','--query-gpu=uuid,name,compute_cap,memory.total,memory.free',
                 '--format=csv,noheader,nounits'])
    if query and not query.returncode:
        for cols in csv.reader(query.stdout.splitlines(), skipinitialspace=True):
            if len(cols) != 5:
                continue
            uid, name, cap, total, free = cols
            if not (free.isdigit() and total.isdigit()):
                continue
            info[name] = int(free)
            if cap == '12.0' and (RUNTIME/'bin'/('basalt.exe' if WINDOWS else 'basalt')).is_file():
                native.append(Device('cuda', uid, name, int(total), int(free)))
    result = run([executable(), '--devices'])
    if result and not result.returncode:
        for row in result.stdout.splitlines():
            cols = row.split('\t', 2)
            if len(cols) == 3 and cols[1].isdigit():
                idx, mem, name = cols
                cards.append(Device('cl', idx, name, int(mem), info.get(name)))
    native.sort(key=lambda d: d.free or 0, reverse=True)
    cards.sort(key=lambda d: (not d.name.lower().startswith(('gfx','intel(r) uhd','intel(r) iris')),
                              min(d.memory,24576)), reverse=True)
    return native + cards + [CPU]


def auto_order(options):
    return [d for d in options if not d.busy and d != CPU] + [CPU]


def config(path, port, settings=None):
    cfg = {'version':2, 'models':[{'model':str(path), 'alias':'opal','gpu':0,
            'max-context':CONTEXT,'answer-room':0}], 'server':{'host':'127.0.0.1','port':port}}

    if settings:
        import options as O
        entry=cfg['models'][0]
        entry['alias']=settings['alias']
        entry['max-context']=settings['max_context']
        for k,v in settings['native'].items():
            group = O.NATIVE[k][0]
            (cfg['server'] if group=='Server' else entry)[k]=v
        for k in ('max_payload_mib','max_queue','queue_timeout'):
            if settings[k]:
                cfg['server'][k.replace('_','-')]=settings[k]
        for k in O.SAMPLING:
            if k!='enable_thinking' and settings[k]!=O.BASE[k]:
                entry[k.replace('_','-')]=settings[k]
    return cfg


class Engine:
    def __init__(self, settings=None):
        self.settings=settings
        self.proc = self.device = self.model = self.tok = self.port = None
        self.stop = threading.Event()
        self.session = STATE/'session'
        self.session.mkdir(parents=True, exist_ok=True)

    def close(self):
        p, self.proc = self.proc, None
        self.device = None
        if p and p.poll() is None:
            try:
                if WINDOWS:
                    p.kill()   # Basalt's native launcher owns a kill-on-close job.
                else:
                    os.killpg(p.pid, signal.SIGTERM)
                p.wait(timeout=3)
            except (OSError, sp.TimeoutExpired):
                if not WINDOWS:
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except OSError:
                        pass
                elif p.poll() is None:
                    p.kill()
                p.wait(timeout=3)
        if p:
            for stream in (p.stdin,p.stdout):
                if stream:
                    stream.close()

    def cancel(self):
        self.stop.set()
        p = self.proc
        if p and p.poll() is None:
            try:
                if WINDOWS:
                    p.kill()
                else:
                    os.killpg(p.pid, signal.SIGTERM)
            except OSError:
                pass

    def start(self, path, dev, status):
        if self.proc and self.proc.poll() is None and self.device and (path,dev.kind,dev.id)==(self.model,self.device.kind,self.device.id):
            return
        self.close()
        if self.stop.is_set():
            raise InterruptedError
        if path!=self.model:
            self.tok = None
        self.model, self.device = path, dev
        env = environment()
        status('Starting · '+dev.label)
        if dev.kind == 'cuda':
            with socket.socket() as sock:
                sock.bind(('127.0.0.1',0))
                self.port = sock.getsockname()[1]
            self.key = secrets.token_hex(24)
            env.update(CUDA_DEVICE_ORDER='PCI_BUS_ID')
            if not self.settings or 'gpu' not in self.settings['native']:
                env.update(CUDA_VISIBLE_DEVICES=dev.id)
            cfg = self.session/'basalt.json'
            cfg.write_text(json.dumps(config(path,self.port,self.settings), ensure_ascii=False),encoding='utf8')
            cmd = ([RUNTIME/'bin'/'basalt.exe','serve'] if WINDOWS else ['sh',RUNTIME/'launch.sh'])
            cmd += ['--config',cfg,'--api-key',self.key]
        else:
            if self.tok is None:
                status('Loading tokenizer')
                self.tok = tokenizer(path)
            if self.settings:
                if self.settings['threads']:
                    env['OMP_NUM_THREADS']=str(self.settings['threads'])
                env['RENEWED_GPU_MIB']=str(self.settings['gpu_mib'])
            optimized=not self.settings or self.settings['fast_cpu']
            cmd = [executable() if optimized else BIN/('renewed.exe' if WINDOWS else 'renewed'),path]
            if dev.kind == 'cl':
                cmd.append(dev.id)
        if self.stop.is_set():
            raise InterruptedError
        with (self.session/'engine.log').open('wb') as log:
            self.proc = p = sp.Popen(cmd, cwd=RUNTIME if dev.kind=='cuda' else self.session, env=env,
                stdin=sp.PIPE if dev.kind!='cuda' else sp.DEVNULL,
                stdout=sp.PIPE if dev.kind!='cuda' else log, stderr=log,
                creationflags=FLAGS, start_new_session=not WINDOWS, text=True, encoding='utf8')
        if dev.kind!='cuda':
            if self.stop.is_set():
                self.cancel()
                raise InterruptedError
            if p.stdout.readline().strip()!='READY':
                raise RuntimeError(f'{dev.label} could not start.')
            return
        start = time.monotonic()
        while p.poll() is None and not self.stop.wait(.35):
            if time.monotonic()-start > 600:
                raise TimeoutError('The Blackwell engine took too long to start.')
            try:
                connection = http.client.HTTPConnection('127.0.0.1',self.port,timeout=2)
                connection.request('GET','/health',headers={'Authorization':'Bearer '+self.key})
                reply = json.loads(connection.getresponse().read())
                if reply.get('service')=='basalt' and (reply.get('loaded') or (self.settings and self.settings['native'].get('lazy'))):
                    return
            except (OSError, ValueError, http.client.HTTPException):
                pass
            finally:
                connection.close()
            status(f'Loading Blackwell · {int(time.monotonic()-start)} s')
        raise RuntimeError('The Blackwell engine stopped. Check your graphics driver and available GPU memory.')
