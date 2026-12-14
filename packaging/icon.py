"""Generate all application icon sizes from the same geometry."""
import struct
from pathlib import Path
from PySide6.QtGui import QImage, QPainter, QPainterPath, QColor, QLinearGradient
from PySide6.QtCore import Qt, QByteArray, QBuffer, QIODevice
out=Path(__file__).resolve().parents[1]/'app'
def draw(n):
    im=QImage(n,n,QImage.Format.Format_ARGB32_Premultiplied)
    im.fill(Qt.GlobalColor.transparent)
    p=QPainter(im)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(n/100,n/100)
    p.setPen(Qt.PenStyle.NoPen)
    # Kryonix identity: architectural navy tile with a brushed-silver K mark.
    base=QLinearGradient(0,0,100,100)
    base.setColorAt(0,QColor('#1d3a5e'))
    base.setColorAt(1,QColor('#0b1931'))
    p.setBrush(base)
    p.drawRoundedRect(1,1,98,98,22,22)
    mark=QPainterPath()
    for i,(x,y) in enumerate([(5,6),(13,6),(13,16),(23,6),(32,6),(19,18),(32,30),(23,30),(13,20),(13,30),(5,30)]):
        (mark.lineTo if i else mark.moveTo)(x,y)
    mark.closeSubpath()
    p.translate(50,50)
    p.scale(2.15,2.15)
    p.translate(-18.5,-18)
    silver=QLinearGradient(5,6,32,30)
    silver.setColorAt(0,QColor('#f4f6f9'))
    silver.setColorAt(.5,QColor('#c4cbd2'))
    silver.setColorAt(1,QColor('#e5eaf1'))
    p.fillPath(mark,silver)
    p.end()
    return im
draw(512).save(str(out/'icon.png'))
sizes=[16,24,32,48,64,128,256]
imgs=[]
for n in sizes:
    buf=QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    draw(n).save(buf,'PNG')
    imgs.append(bytes(buf.data()))
with (out/'icon.ico').open('wb') as f:
    f.write(struct.pack('<HHH',0,1,len(sizes)))
    offset=6+16*len(sizes)
    for n,image in zip(sizes,imgs):
        f.write(struct.pack('<BBBBHHII',n%256,n%256,0,0,1,32,len(image),offset))
        offset+=len(image)
    f.write(b''.join(imgs))
