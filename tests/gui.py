"""Offscreen test of the control panel: start the server, serve an external client, stop and free the port."""
from pathlib import Path
import os,sys,time,json,socket,http.client
os.environ['QT_QPA_PLATFORM']='offscreen'
root=Path(__file__).resolve().parents[1]
(root/'work').mkdir(exist_ok=True)
sys.path.insert(0,str(root/'app'))
import main  # noqa: F401  (imports the GUI modules the same way the app does)
from dashboard import Dashboard,Settings,apply_theme
from PySide6.QtWidgets import QApplication
import engine as E
import options as O

app=QApplication([])
app.setStyle('Fusion')
apply_theme(app)
print('Font:',app.font().family(),flush=True)
with socket.socket() as s:
    s.bind(('127.0.0.1',0))
    port=s.getsockname()[1]
device=sys.argv[1] if len(sys.argv)>1 else 'cpu'
cfg=dict(O.factory(),port=port,threads=6,device=device)
key='gui-test-key'
panel=Dashboard(cfg,key,root/'release'/E.MODEL)
panel.show()

def wait(f=lambda:True,delay=0,timeout=300):
    t=time.monotonic()
    while time.monotonic()-t<delay or not f():
        assert time.monotonic()-t<timeout,'timeout'
        app.processEvents()
        time.sleep(.01)

def shot(name,widget=panel):
    wait(delay=.2)
    widget.grab().save(str(root/'work'/f'{name}.png'))

wait(lambda:'Hardware scan complete' in panel.logs.toPlainText())
print('Devices:',[d.label for d in panel.options],flush=True)
assert panel.pick.currentData()!=E.AUTO or device=='auto'
shot('panel-stopped')
dlg=Settings(panel)
dlg.show()
for i in range(dlg.tabs.count()):
    dlg.tabs.setCurrentIndex(i)
    shot('settings-'+dlg.tabs.tabText(i).split()[0].lower(),dlg)
assert dlg.collect()['port']==port
dlg.reject()
# Quick settings: invalid input is rejected, valid input is saved, defaults are 262,144 context.
assert panel.quick['max_context'].text()=='262,144'
panel.quick['temperature'].setText('abc'); panel.quick_changed('temperature')
assert panel.cfg['temperature']==1.0 and panel.quick['temperature'].property('invalid')
shot('panel-invalid')
panel.quick['temperature'].setText('0.6'); panel.quick_changed('temperature')
panel.quick['max_context'].setText('32 768'); panel.quick_changed('max_context')
assert panel.cfg['temperature']==0.6 and panel.cfg['max_context']==32768
assert O.read(O.PROFILE)['max_context']==32768
panel.quick['max_context'].setText(''); panel.quick_changed('max_context')
assert panel.cfg['max_context']==E.CONTEXT
panel.quick['temperature'].setText('1.0'); panel.quick_changed('temperature')

panel.toggle()
wait(lambda:panel.running or panel.job is None)
assert panel.running,panel.logs.toPlainText()
assert panel.url.text()==f'http://127.0.0.1:{port}/v1',panel.url.text()
assert not panel.quick['temperature'].isEnabled()
shot('panel-running')

def post(body):
    # The UI thread must keep running while the request is served.
    import threading
    out={}
    def call():
        c=http.client.HTTPConnection('127.0.0.1',port,timeout=300)
        c.request('POST','/v1/chat/completions',json.dumps(body),{'Authorization':'Bearer '+key,'Content-Type':'application/json'})
        r=c.getresponse()
        out['status']=r.status
        out['data']=json.loads(r.read())
        c.close()
    t=threading.Thread(target=call)
    t.start()
    wait(lambda:not t.is_alive())
    return out

r=post(dict(messages=[dict(role='user',content='What is the capital of France? One word.')],max_tokens=10,enable_thinking=False,temperature=0))
print(r,flush=True)
assert r['status']==200 and 'Paris' in r['data']['choices'][0]['message']['content']
wait(delay=.7)
assert panel.metrics[2].text()=='1',panel.metrics[2].text()
shot('panel-served')

panel.toggle()
wait(lambda:panel.job is None)
assert not panel.running
with socket.socket() as s:
    assert s.connect_ex(('127.0.0.1',port))!=0,'port still open'
print(panel.logs.toPlainText(),flush=True)
panel.close()
print('GUI test passed',flush=True)
