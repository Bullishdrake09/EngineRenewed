"""HTTP inference endpoints. No HTML, transcript store or interactive client."""
from __future__ import annotations

import codecs
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import secrets
import socket
import threading
import time
from urllib.parse import urlsplit
import engine as E
import options as O

RAW = '/v1/completions'
MESSAGES = '/v1/chat/completions'
EXTRA_POST = {'/v1/messages','/v1/messages/count_tokens','/v1/responses','/api/v1/generate',
              '/api/extra/generate/stream','/api/extra/tokencount'}
FIELDS = ('temperature','top_k','top_p','min_p','seed','repetition_penalty',
          'frequency_penalty','presence_penalty','penalty_last_n')


def base_url(settings):
    host=settings['host'] if settings['host']!='0.0.0.0' else '127.0.0.1'
    return f"http://{host}:{settings['port']}/v1"


def comma_list(value):
    return {s.strip() for s in value.split(',') if s.strip()}


def valid_ids(ids):
    if not isinstance(ids,list) or not all(type(i) is int and 0<=i<248320 for i in ids):
        raise ValueError('Expected an array of token IDs.')
    return ids


def encode_request(tok,data,chat,settings):
    allowed={'stream','model','stream_options','n','stop','user','max_tokens','max_completion_tokens',*FIELDS}
    allowed.update({'messages','enable_thinking','reasoning_effort'} if chat else {'prompt','echo'})
    unknown=set(data)-allowed
    if unknown:
        raise ValueError('Unsupported portable request fields: '+', '.join(sorted(unknown)))
    if data.get('n',1)!=1:
        raise ValueError('Only one completion per request is supported.')
    for k in ('stream','echo','enable_thinking'):
        if k in data and not isinstance(data[k],bool):
            raise ValueError(k+' must be true or false.')
    if not isinstance(data.get('stream_options') or {},dict):
        raise ValueError('Expected a stream_options object.')
    params=[O.value(k, data.get(k,settings[k])) for k in FIELDS]
    thinking=False
    if chat:
        messages=data.get('messages')
        if not isinstance(messages,list) or not messages:
            raise ValueError('Provide a non-empty messages array.')
        for msg in messages:
            if (not isinstance(msg,dict) or msg.get('role') not in ('user','system','assistant','developer')
                    or not isinstance(msg.get('content'),str) or msg.get('tool_calls')):
                raise ValueError('The portable engine accepts text messages only.')
        encoder=E.OpalChatEncoder()
        effort=data.get('reasoning_effort')
        thinking=data.get('enable_thinking',settings['enable_thinking'] if effort is None else None)
        level=encoder.normalize_thinking_controls(thinking,effort)
        thinking=level!='off'
        segments=encoder.encode(messages,add_generation_prompt=True,enable_thinking=thinking,reasoning_effort=level)
        ids=[t for s in segments for t in (tok.encode(s.text,parse_special=True)
              if s.allow_special else tok._encode_plain(s.text))]
    else:
        text=data.get('prompt')
        ids=tok.encode(text,parse_special=True) if isinstance(text,str) else valid_ids(text)
    if not ids:
        raise ValueError('The prompt is empty.')
    room=settings['max_context']-len(ids)
    if room<1:
        raise ValueError('The input exceeds the context limit.')
    count=data.get('max_completion_tokens',data.get('max_tokens',settings['max_tokens']))
    if type(count) is not int or count < -1:
        raise ValueError('Invalid output token limit.')
    count=room if count<=0 else min(room,count)
    stops=data.get('stop',[])
    if isinstance(stops,str):
        stops=[stops]
    if not isinstance(stops,list) or len(stops)>32 or not all(isinstance(s,str) and 0<len(s)<=4096 for s in stops):
        raise ValueError('Supply up to 32 non-empty stop strings.')
    return ids,params,count,stops,thinking


class Service:
    def __init__(self,cfg,key='',progress=print):
        self.cfg=O.checked(cfg)
        O.check_key(self.cfg,key)
        self.key=key
        self.progress=progress
        self.engine=E.Engine(self.cfg)
        self.gate=threading.Lock()
        self.counters=threading.Lock()
        self.active=self.waiting=self.requests=self.tokens=0
        self.started=None
        self.device=None
        self.http=None
        self.last_rate=0.0
        self.finished=threading.Event()

    def stop(self):
        self.engine.cancel()

    def check_worker(self):
        p=self.engine.proc
        return p is not None and p.poll() is None

    def start_worker(self,path):
        cfg=self.cfg
        E.check_file(path,self.progress,self.engine.stop)
        pref=cfg['device']
        choices=[E.CPU] if pref in (E.NO_GPU,'cpu') else E.devices()
        requested=O.select(pref,choices)
        if requested and requested.busy:
            raise ValueError('GPU memory is low. Free the card or choose another processing device.')
        for dev in ([requested] if requested else E.auto_order(choices)):
            if self.engine.stop.is_set():
                raise InterruptedError
            try:
                self.engine.start(path,dev,self.progress)
                self.device=dev
                if dev.kind!='cuda' and cfg['native']:
                    self.progress('Blackwell settings are inactive on this device.')
                return
            except (RuntimeError,OSError,http.client.HTTPException) as exc:
                self.engine.close()
                if self.engine.stop.is_set():
                    raise InterruptedError
                with (self.engine.session/'errors.log').open('a',encoding='utf-8') as log:
                    log.write(dev.label+' · '+str(exc)+'\n'+E.read_text(self.engine.session/'engine.log')[-2500:]+'\n')
                if requested or dev==E.CPU or (dev.kind=='cuda' and cfg['native']):
                    raise RuntimeError(f'{exc} See {self.engine.session / "errors.log"}') from exc
                self.progress(dev.label+' failed to start. Trying the next device.')

    def run(self,path,ready=None):
        listener=None
        try:
            if not path:
                raise ValueError('Choose a model file first.')
            class Listener(ThreadingHTTPServer):
                daemon_threads=True
                allow_reuse_address=not E.WINDOWS
                request_queue_size=64
                def server_bind(self):
                    if E.WINDOWS:
                        self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
                    super().server_bind()
                def handle_error(self,*_):
                    self.service.progress('Client connection closed.')
            try:
                listener=Listener((self.cfg['host'],self.cfg['port']),Handler)
            except OSError as exc:
                raise ValueError(f"Cannot bind {self.cfg['host']}:{self.cfg['port']}. Choose a free port and a local address. {exc}") from exc
            listener.service=self
            listener.timeout=.2
            self.http=listener
            self.start_worker(path)
            if self.engine.stop.is_set():
                return
            self.started=time.monotonic()
            if ready:
                ready(self.device.label)
            self.progress('Listening at '+base_url(self.cfg))
            while not self.engine.stop.is_set():
                listener.handle_request()
                if (not self.engine.stop.is_set() and not self.check_worker()
                        and (self.device.kind=='cuda' or not self.gate.locked())):
                    raise RuntimeError('The inference worker exited. See '+str(self.engine.session/'engine.log'))
        finally:
            if listener:
                listener.server_close()
            self.engine.cancel()
            with self.gate:
                self.engine.close()
            self.finished.set()


class Handler(BaseHTTPRequestHandler):
    server_version='EngineRenewed/1.1'
    sys_version=''
    protocol_version='HTTP/1.0'

    def log_message(self,*_):
        pass

    def setup(self):
        self.request.settimeout(60)
        super().setup()
        self.sent=False
        self.cors=None
        self.s=self.server.service
        self.cfg=self.s.cfg

    def headers_out(self,status,mime='application/json; charset=utf-8',length=None):
        self.sent=True
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Cache-Control','no-store')
        self.send_header('Connection','close')
        self.send_header('X-Content-Type-Options','nosniff')
        if length is not None:
            self.send_header('Content-Length',str(length))
        if self.cors:
            self.send_header('Access-Control-Allow-Origin',self.cors)
            self.send_header('Vary','Origin')
            self.send_header('Access-Control-Allow-Headers','Content-Type, Authorization, X-API-Key')
            self.send_header('Access-Control-Allow-Methods','POST, GET, OPTIONS')
        if status==429:
            self.send_header('Retry-After','1')
        self.end_headers()

    def send(self,data,status=200):
        body=json.dumps(data,ensure_ascii=False,allow_nan=False).encode('utf-8')
        self.headers_out(status,length=len(body))
        self.wfile.write(body)

    def error(self,status,message):
        if not self.sent:
            self.send({'error':{'message':message,'type':'server_error' if status>=500 else 'invalid_request_error','code':status}},status)

    def allowed(self):
        host=self.headers.get('Host','').lower().split(':')[0]
        if host not in {'localhost','127.0.0.1',self.cfg['host'],self.connection.getsockname()[0],
                        *comma_list(self.cfg['allowed_host'].lower())}:
            self.error(403,'Unknown Host header.')
            return False
        origin=self.headers.get('Origin')
        if origin:
            if origin not in comma_list(self.cfg['cors_origin']):
                self.error(403,'Origin is not allowed.')
                return False
            self.cors=origin
        if self.command!='OPTIONS' and self.s.key:
            token=self.headers.get('Authorization','')
            provided=token[7:] if token.startswith('Bearer ') else self.headers.get('X-API-Key','')
            if not secrets.compare_digest(provided.encode(),self.s.key.encode()):
                self.error(401,'An API key is required.')
                return False
        return True

    def dispatch(self):
        try:
            if not self.allowed():
                return
            if self.s.engine.stop.is_set():
                return self.error(503,'Stopping.')
            if self.command=='OPTIONS':
                return self.headers_out(204,length=0)
            path=urlsplit(self.path).path.rstrip('/')
            dev=self.s.device
            if self.command=='GET':
                if path=='/health':
                    return self.send({'status':'ok','device':dev.label,'model':self.cfg['alias'],
                                      'active':self.s.active,'queued':self.s.waiting,'requests':self.s.requests})
                if path=='/v1/models':
                    return self.send({'object':'list','data':[{'id':self.cfg['alias'],'object':'model','created':0,
                            'owned_by':'local','context_length':self.cfg['max_context']}]})
                if dev.kind=='cuda' and path in ('/props','/metrics'):
                    return self.proxy(path,None)
                return self.error(404,'Unknown API endpoint.')
            if not (path in (MESSAGES,RAW,'/tokenize','/detokenize') or dev.kind=='cuda' and path in EXTRA_POST):
                return self.error(404,'Unknown API endpoint.')
            if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length',[]))!=1:
                return self.error(411,'A single Content-Length is required.')
            size=int(self.headers['Content-Length'])
            if not 0<size<=self.cfg['max_payload_mib']*1048576:
                return self.error(413,'Request size is outside the configured limit.')
            if self.headers.get_content_type()!='application/json':
                return self.error(415,'Use application/json.')
            raw=self.rfile.read(size)
            if len(raw)!=size:
                return self.error(400,'Incomplete request.')
            data=json.loads(raw)
            if not isinstance(data,dict):
                raise ValueError('Expected a JSON object.')
            data={k:v for k,v in data.items() if v is not None}
            if data.get('model',self.cfg['alias'])!=self.cfg['alias']:
                return self.error(404,'Unknown model ID. Check /v1/models.')
            with self.s.counters:
                self.s.requests+=1
            if dev.kind=='cuda':
                if path in (RAW,MESSAGES):
                    if 'max_tokens' not in data and 'max_completion_tokens' not in data and self.cfg['max_tokens']:
                        data['max_tokens']=self.cfg['max_tokens']
                    if path==MESSAGES and 'reasoning_effort' not in data:
                        if not self.cfg['native'].get('reasoning-effort'):
                            data.setdefault('enable_thinking',self.cfg['enable_thinking'])
                return self.proxy(path,data)
            self.portable(path,data)
        except (BrokenPipeError,ConnectionError,TimeoutError,InterruptedError):
            return
        except (ValueError,TypeError,KeyError,OverflowError,IndexError,RecursionError) as exc:
            self.error(400,str(exc)[:400])
        except Exception as exc:
            if not self.s.engine.stop.is_set():
                self.s.progress('Inference failed · '+type(exc).__name__)
                self.error(503,'Inference failed. Check the engine log.')

    do_GET=do_POST=do_OPTIONS=dispatch

    def proxy(self,path,data):
        engine=self.s.engine
        conn=http.client.HTTPConnection('127.0.0.1',engine.port,timeout=3600)
        headers={'Authorization':'Bearer '+engine.key,'Content-Type':'application/json'}
        for name in ('anthropic-version','anthropic-beta','X-Session-Id','X-Request-Id'):
            if name in self.headers:
                headers[name]=self.headers[name]
        with self.s.counters:
            self.s.active+=1
        try:
            conn.request(self.command,path,None if data is None else json.dumps(data,allow_nan=False).encode(),headers)
            res=conn.getresponse()
            mime=res.getheader('Content-Type','application/json')
            self.headers_out(res.status,mime)
            if 'event-stream' in mime:
                for line in res:
                    self.wfile.write(line)
            else:
                while piece:=res.read1(65536):
                    self.wfile.write(piece)
        except (OSError,http.client.HTTPException):
            self.error(503,'The Blackwell service is unavailable.')
        finally:
            conn.close()
            with self.s.counters:
                self.s.active-=1

    def portable(self,path,data):
        s=self.s
        if not s.gate.acquire(blocking=False):
            with s.counters:
                if s.waiting>=self.cfg['max_queue']:
                    return self.error(429,'The inference queue is full.')
                s.waiting+=1
            try:
                deadline=time.monotonic()+self.cfg['queue_timeout']
                while not s.gate.acquire(timeout=.2):
                    if s.engine.stop.is_set():
                        return self.error(503,'Stopping.')
                    if self.cfg['queue_timeout'] and time.monotonic()>=deadline:
                        return self.error(503,'Inference queue timeout.')
            finally:
                with s.counters:
                    s.waiting-=1
        try:
            if s.engine.stop.is_set():
                return self.error(503,'Stopping.')
            s.active=1
            tok=s.engine.tok
            if path=='/tokenize':
                text=data.get('content',data.get('text'))
                if not isinstance(text,str):
                    raise ValueError('Provide text in content.')
                return self.send({'tokens':tok.encode(text,parse_special=True)})
            if path=='/detokenize':
                return self.send({'content':tok.decode(valid_ids(data.get('tokens')))})
            self.generate(data,path==MESSAGES)
        finally:
            s.active=0
            s.gate.release()

    def generate(self,data,chat):
        s=self.s
        e=s.engine
        tok=e.tok
        ids,params,count,stops,thinking=encode_request(tok,data,chat,self.cfg)
        stream=data.get('stream',False)
        meta={'id':('chatcmpl-' if chat else 'cmpl-')+secrets.token_hex(12),
              'created':int(time.time()),'model':self.cfg['alias'],
              'object':('chat.completion.chunk' if stream else 'chat.completion') if chat else 'text_completion'}
        output={'content':[],'reasoning_content':[]}
        def event(choices,**more):
            chunk=json.dumps(dict(meta,choices=choices,**more),ensure_ascii=False).encode('utf8')
            self.wfile.write(b'data: '+chunk+b'\n\n')
        def emit(key,text):
            if not text:
                return
            if stream:
                part={'delta':{key:text}} if chat else {'text':text}
                event([dict(part,index=0,finish_reason=None)])
            else:
                output[key].append(text)
        if stream:
            self.headers_out(200,'text/event-stream; charset=utf-8')
            if chat:
                event([dict(index=0,delta={'role':'assistant'},finish_reason=None)])
        if data.get('echo') and not chat:
            emit('content',data['prompt'] if isinstance(data['prompt'],str) else tok.decode(ids))
        p=e.proc
        complete=False
        channel='reasoning_content' if thinking else 'content'
        pending=''
        decoder=codecs.getincrementaldecoder('utf8')('replace')
        n=0
        first=None
        finish='length'
        try:
            if not self.cfg['prefix_cache']:
                p.stdin.write('RESET\n')
            p.stdin.write('GENERATE '+str(count)+' '+' '.join(map(str,params))+' '+' '.join(map(str,ids))+'\n')
            p.stdin.flush()
            for line in p.stdout:
                if e.stop.is_set():
                    raise InterruptedError
                fields=line.split()
                if not fields:
                    continue
                tag=fields[0]
                if tag=='ERROR':
                    complete=True
                    raise ValueError('Invalid '+fields[1]+' parameters.')
                if tag=='END':
                    complete=True
                    finish=fields[1]
                    emit(channel,pending+decoder.decode(b'',final=True))
                    break
                if tag!='T':
                    continue
                if not first:
                    first=time.monotonic()
                n+=1
                s.tokens+=1
                t=int(fields[1])
                if chat and t in (tok.ids['<think>'],tok.ids['</think>']):
                    emit(channel,pending+decoder.decode(b'',final=True))
                    decoder.reset()
                    pending=''
                    channel='content' if t==tok.ids['</think>'] else 'reasoning_content'
                    continue
                pending+=decoder.decode(tok.token_bytes(t))
                end=min((pending.index(seq) for seq in stops if seq in pending),default=-1)
                if end>=0:
                    emit(channel,pending[:end])
                    finish='stop'
                    break
                hold=0
                for seq in stops:
                    for length in range(min(len(pending),len(seq)-1),hold,-1):
                        if pending.endswith(seq[:length]):
                            hold=length
                            break
                emit(channel,pending[:len(pending)-hold])
                pending=pending[len(pending)-hold:]
            else:
                raise RuntimeError('Worker closed.')
            s.last_rate=(n-1)/max(1e-6,time.monotonic()-first) if first and n>1 else 0
            usage={'prompt_tokens':len(ids),'completion_tokens':n,'total_tokens':len(ids)+n}
            if stream:
                event([dict({'delta':{}} if chat else {'text':''},index=0,finish_reason=finish)])
                if (data.get('stream_options') or {}).get('include_usage'):
                    event([],usage=usage)
                self.wfile.write(b'data: [DONE]\n\n')
            else:
                message={'role':'assistant','content':''.join(output['content'])}
                if output['reasoning_content']:
                    message['reasoning_content']=''.join(output['reasoning_content'])
                item={'message':message} if chat else {'text':message['content']}
                self.send(dict(meta,choices=[dict(item,index=0,finish_reason=finish)],usage=usage))
        finally:
            # Aborted generations must never feed stale output to a later request.
            if not complete and not e.stop.is_set():
                e.close()
                e.start(e.model,s.device,s.progress)

