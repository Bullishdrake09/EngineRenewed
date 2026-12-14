"""Fast checks of device selection, defaults and interrupted-download handling."""
from pathlib import Path
import tempfile, hashlib, io, sys, threading
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
(ROOT/'work').mkdir(exist_ok=True)
sys.path.insert(0,str(ROOT/'app'))
import engine as e

def check_selection():
    native=e.Device('cuda','GPU-1','Test GPU A',16384,15220)
    old=e.Device('cl','0','Test GPU B',8192,7200)
    busy=e.Device('cuda','GPU-1','Test GPU A',16384,1050)
    assert e.auto_order([native,old,e.CPU])==[native,old,e.CPU]
    assert e.auto_order([busy,old,e.CPU])==[old,e.CPU]
    assert e.auto_order([e.CPU])==[e.CPU]
    assert e.config(Path('test'),12456)=={'version':2,'models':[{'model':'test','alias':'opal','gpu':0,'max-context':262144,'answer-room':0}],'server':{'host':'127.0.0.1','port':12456}}

def check_download(directory):
    data=bytes(range(256))*401
    offset=321
    url='https://example.invalid/'+e.MODEL
    target=directory/e.MODEL
    part=directory/(e.MODEL+'.part')
    part.write_bytes(data[:offset])
    class Response(io.BytesIO):
        status=206
        headers={'Content-Range':f'bytes {offset}-{len(data)-1}/{len(data)}','Content-Length':len(data)-offset}
        def geturl(self):return url
    def fetch(req,timeout):
        assert req.headers['Range']==f'bytes={offset}-'
        return Response(data[offset:])
    with patch.multiple(e, STATE=directory,SIZE=len(data),HASH=hashlib.sha256(data).hexdigest(),
                        HEADER=hashlib.sha256(data[:65536]).hexdigest()),patch('urllib.request.urlopen',fetch):
        assert e.download(url,lambda msg:None,threading.Event())==target
        assert target.read_bytes()==data and not part.exists()
        target.write_bytes(data[:-1]+b'z')
        try:e.check_file(target,print,threading.Event(),True)
        except ValueError:pass
        else:raise AssertionError('Invalid data accepted')

check_selection()
with tempfile.TemporaryDirectory(dir=ROOT/'work') as d:check_download(Path(d))
print('Device order, settings, resume, digest and damaged-file checks passed.')
