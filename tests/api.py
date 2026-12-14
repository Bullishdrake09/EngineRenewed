"""External API tests using a real CPU or OpenCL worker or local simulated Basalt."""
from pathlib import Path
import contextlib, http.client, socket, os, sys, json, concurrent.futures, threading, time
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
import engine as E
import options as O
import service as S


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        return sock.getsockname()[1]


def request(port,path,body=None,status=200,key='',extra=None):
    conn=http.client.HTTPConnection('127.0.0.1',port,timeout=100)
    try:
        headers={'Content-Type':'application/json','Authorization':'Bearer '+key}
        headers.update(extra or {})
        conn.request('GET' if body is None else 'POST',path,None if body is None else json.dumps(body).encode(),headers)
        res=conn.getresponse()
        raw=res.read()
        assert res.status==status,(res.status,raw[:500])
        if 'event-stream' in res.getheader('Content-Type',''):
            lines=[l[5:].strip() for l in raw.splitlines() if l.startswith(b'data:')]
            assert lines[-1]==b'[DONE]',raw[:500]
            return [json.loads(l) for l in lines[:-1]]
        return json.loads(raw)
    finally:
        conn.close()


def run(device):
    cfg=dict(O.factory(),port=free_port(),device=device,alias='local-model',threads=6,enable_thinking=False,
             max_tokens=8,seed=12,top_k=10,temperature=0.0)
    key='test-only'
    ready=threading.Event()
    s=S.Service(cfg,key)
    path=E.ROOT/'release'/E.MODEL
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        running=pool.submit(s.run,path,lambda dev:ready.set())
        try:
            while not ready.wait(.1):
                if running.done():
                    running.result()
                    raise RuntimeError('No listener')
            port=cfg['port']
            def get(path,body=None,status=200):
                return request(port,path,body,status,key)
            request(port,'/health',status=401)
            get('/',status=404)
            get('/web/chat.js',status=404)
            print(get('/health'),flush=True)
            assert get('/v1/models')['data'][0]['id']=='local-model'
            get('/v1/completions',{'model':'unknown','prompt':'x'},404)
            if device!='mock':
                get('/v1/completions',{'prompt':'x','temperature':-1},400)
                get('/v1/completions',{'prompt':'x','seed':1.2},400)
                get('/v1/completions',{'prompt':'x','max_tokens':'xyz'},400)
                get('/v1/completions',{'prompt':'x','n':4},400)
                tokens=get('/tokenize',dict(content='Hi 🌍'))['tokens']
                assert get('/detokenize',dict(tokens=tokens))['content']=='Hi 🌍'
            args=dict(model='local-model',prompt='1 + 1 =',max_tokens=4)
            r=get('/v1/completions',args)
            print('Raw',str(r)[:420],flush=True)
            text=r['choices'][0]['text']
            if device!='mock':
                assert text
                r2=get('/v1/completions',dict(args,stop=text[0]))
                assert r2['choices'][0]['text']=='' and r2['choices'][0]['finish_reason']=='stop'
                seedtest=dict(args,temperature=.77,seed=42,top_k=14,top_p=.8,min_p=.04,repetition_penalty=1.1,
                              presence_penalty=.1,frequency_penalty=.2,penalty_last_n=7)
                assert get('/v1/completions',seedtest)['choices']==get('/v1/completions',seedtest)['choices']
            out=get('/v1/chat/completions',dict(messages=[dict(role='user',content='Capital of France? One word.')],
                                              stream=True,enable_thinking=False,max_tokens=12))
            content=''.join(c['delta'].get('content','') for x in out for c in x.get('choices',[]))
            print('Stream',repr(content),flush=True)
            if device!='mock':
                assert 'Paris' in content
            print('API tests passed',flush=True)
        finally:
            s.stop()
            running.result(timeout=15)
    with socket.socket() as sock:
        assert sock.connect_ex(('127.0.0.1',port))!=0

def mock():
    dev=E.Device('cuda','GPU-test','Simulated Blackwell',16384,16384)
    launch=E.sp.Popen
    def shim(cmd,*a,**kw):
        if 'serve' in cmd:
            cmd=cmd+['--mock-engine']
            kw['env'].pop('CUDA_VISIBLE_DEVICES',None)
        return launch(cmd,*a,**kw)
    with patch.object(E,'devices',lambda:[dev,E.CPU]),patch.object(E.sp,'Popen',shim),patch.object(O,'select',lambda *a:dev):
        run('mock')

if __name__=='__main__':
    for device in sys.argv[1:] or ['cpu']:
        mock() if device=='mock' else run(device)

