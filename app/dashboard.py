"""Desktop control panel for an external-client inference service."""
from __future__ import annotations

import secrets
import sys
import time
from PySide6.QtCore import Qt, QTimer, QSize, QByteArray, QThread, Signal, QUrl
from PySide6.QtGui import QIcon, QPainter, QPixmap, QColor, QFont, QDesktopServices
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication,QWidget,QLabel,QFrame,QVBoxLayout,QHBoxLayout,QPushButton,
    QPlainTextEdit,QDialog,QComboBox,QMessageBox,QFileDialog,QInputDialog,QTabWidget,QCheckBox,QTableWidget,
    QTableWidgetItem,QHeaderView,QLineEdit,QFormLayout,QGridLayout,QScrollArea,QSizePolicy,QAbstractItemView)
import engine as E
import options as O
from service import Service,base_url

Align=Qt.AlignmentFlag
INK='#0b1931'
NAVY='#102543'
FONT=E.ASSETS/'fonts'/'Manrope.ttf'
LOGO=E.ASSETS/'icon.png'
GLYPHS={
 'settings':'<path d="M3 7h3m5 0h10M3 17h10m5 0h3"/><circle cx="8.5" cy="7" r="2.5"/><circle cx="15.5" cy="17" r="2.5"/>',
 'stop':'<rect x="6" y="6" width="12" height="12" rx="2" fill="white" />',
 'chip':'<rect x="5" y="5" width="14" height="14" rx="3"/><path d="M9 5V2m6 3V2m-6 20v-3m6 3v-3M5 9H2m3 6H2m20-6h-3m3 6h-3M9 9h6v6H9z"/>',
 'check':'<path d="m5 12 4 4L19 6"/>',
 'lock':'<rect x="5" y="10" width="14" height="11" rx="3"/><path d="M8 10V7a4 4 0 0 1 8 0v3M12 15v2"/>',
 'file':'<path d="M3 7V5a1 1 0 0 1 1-1h5l2 3h9a1 1 0 0 1 1 1v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
 'copy':'<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M4 16V5a2 2 0 0 1 2-2h10"/>',
 'down':'<path d="M12 3v12m-5-5 5 5 5-5M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4"/>',
 'code':'<path d="m7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16"/>'
}
def glyph(key, color=INK):
    xml=f'<svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">{GLYPHS[key]}</svg>'
    pix=QPixmap(60,60)
    pix.fill(Qt.GlobalColor.transparent)
    painter=QPainter(pix)
    QSvgRenderer(QByteArray(xml.encode())).render(painter)
    painter.end()
    return QIcon(pix)

def label(text,name='sub',center=False):
    item=QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(name)
    if center:item.setAlignment(Align.AlignCenter)
    return item

def logo(size):
    item=QLabel()
    item.setPixmap(QPixmap(str(LOGO)).scaled(size*2,size*2,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
    item.setFixedSize(size,size)
    item.setScaledContents(True)
    return item

def button(text,icon,callback,style='',hint='',color=INK):
    item=QPushButton(text)
    item.setObjectName(style)
    if icon:
        item.setIcon(glyph(icon,color))
        item.setIconSize(QSize(17,17))
    if hint:
        item.setToolTip(hint)
        item.setAccessibleName(hint)
    item.setCursor(Qt.CursorShape.PointingHandCursor)
    item.clicked.connect(callback)
    return item

def box(owner=None,vertical=True,pad=0,gap=0):
    layout=(QVBoxLayout if vertical else QHBoxLayout)(owner)
    layout.setContentsMargins(pad,pad,pad,pad)
    layout.setSpacing(gap)
    return layout

def pick_model(widget):
    file,_=QFileDialog.getOpenFileName(widget,'Choose your Opal model',str(E.Path.home()/'Downloads'),'Opal (*.kryonix)')
    if file:
        path=E.Path(file)
        if E.is_model(path):
            return path
        QMessageBox.warning(widget,'Incompatible model',f'Select the complete {E.MODEL} file (62.7 GB).')



GLYPHS.update({
 'play':'<path d="M7 4.5v15l12-7.5Z" fill="white"/>',
 'refresh':'<path d="M20 5v6h-6M4 19v-6h6M5 8a8 8 0 0 1 14 1M5 15a8 8 0 0 0 14 1"/>',
 'log':'<path d="M4 6l6 6-6 6m9 0h7"/>',
 'key':'<circle cx="7" cy="15" r="4.7"/><path d="M10 12 20 2m-4 4 3 3m-6 0 2 2"/>'
})
STYLE="""
QWidget {color:#0b1931;font-family:"Manrope","Segoe UI","DejaVu Sans",sans-serif;font-size:14px;}
QWidget#shell,QDialog {background:#fbfcfd;}
QLabel {background:transparent;}
QFrame#top {background:white;border-bottom:1px solid #e4e8ed;}
QFrame#card {background:white;border:1px solid #dce2e9;border-radius:10px;}
QFrame#hero {background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #17304e,stop:1 #0b1931);border-radius:10px;}
QFrame#rule {background:#e4e8ed;max-height:1px;min-height:1px;}
QLabel#brand {font-size:19px;font-weight:600;letter-spacing:-.6px;}
QLabel#brandSmall {font-size:11px;font-weight:500;color:#586679;border-left:1px solid #d3dce5;padding-left:10px;}
QLabel#headline {font-size:24px;font-weight:600;letter-spacing:-.8px;}
QLabel#title {font-size:30px;font-weight:600;letter-spacing:-1.2px;color:white;}
QLabel#sub {font-size:13px;color:#586679;}
QLabel#bad {font-size:12px;color:#a32640;}
QLabel#tag {font-size:10px;letter-spacing:1.3px;font-weight:600;color:#647286;}
QLabel#heroTag {font-size:10px;letter-spacing:1.5px;font-weight:600;color:#b4c5da;}
QLabel#heroSub {font-size:13px;color:#c6d2e1;}
QLabel#field {font-size:13px;font-weight:600;}
QLabel#url {font-family:"Cascadia Mono","Consolas","DejaVu Sans Mono",monospace;font-size:15px;color:#102543;}
QLabel#counter {font-size:19px;font-weight:500;letter-spacing:-.4px;}
QPushButton {border:1px solid transparent;border-radius:4px;padding:9px 13px;font-size:13px;background:transparent;font-weight:600;color:#0b1931;}
QPushButton:hover {background:#edf1f6;}
QPushButton:pressed {background:#e2e8f0;}
QPushButton:disabled {color:#9aa6b5;}
QPushButton#outline {background:white;border:1px solid #d0d8e2;}
QPushButton#outline:hover {background:#edf1f6;border-color:#aebccb;}
QPushButton#primary {background:#102543;border-color:#102543;color:white;padding:10px 18px;}
QPushButton#primary:hover {background:#294765;}
QPushButton#run {background:white;color:#102543;padding:13px 22px;font-size:14px;border:0;}
QPushButton#run:hover {background:#e8edf4;}
QPushButton#run:disabled {background:#31465f;color:#a0b1c7;}
QPushButton#stop {background:#a32640;color:white;padding:13px 22px;font-size:14px;border:0;}
QPushButton#stop:hover {background:#861d33;}
QPushButton#small {color:#586679;font-size:12px;padding:6px 9px;}
QComboBox,QLineEdit {background:white;border:1px solid #cbd4df;border-radius:4px;padding:8px 11px;selection-background-color:#c6d2e1;selection-color:#0b1931;}
QLineEdit:disabled,QComboBox:disabled {background:#f0f3f7;color:#69768a;}
QLineEdit[invalid="true"] {border:1px solid #a32640;background:#fff0f2;}
QLineEdit:focus,QComboBox:focus {border:1px solid #526f94;}
QComboBox::drop-down {width:27px;border:none;}
QComboBox QAbstractItemView {background:white;color:#0b1931;selection-background-color:#e9eff6;selection-color:#102543;padding:5px;border:1px solid #dce2e9;}
QCheckBox {spacing:8px;}
QCheckBox::indicator {width:16px;height:16px;border:1px solid #aebccb;border-radius:3px;background:white;}
QCheckBox::indicator:checked {background:#102543;border-color:#102543;image:url(CHECK);}
QCheckBox::indicator:disabled {background:#f0f3f7;}
QScrollArea {border:0;background:white;}
QScrollArea > QWidget > QWidget {background:white;}
QPlainTextEdit {background:#0f2038;color:#d5e0ee;font-family:"Cascadia Mono","Consolas","DejaVu Sans Mono",monospace;font-size:12px;border:0;border-radius:8px;padding:14px;}
QTabWidget::pane {border:1px solid #dce2e9;background:white;border-radius:6px;top:-1px;}
QTabBar::tab {padding:10px 15px;background:transparent;color:#586679;font-weight:500;}
QTabBar::tab:selected {border-bottom:2px solid #102543;color:#0b1931;font-weight:600;}
QTabBar::tab:hover {color:#0b1931;}
QScrollBar:vertical {border:0;background:transparent;width:10px;}
QScrollBar::handle:vertical {background:#cbd5e1;border-radius:5px;min-height:32px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QTableWidget {border:1px solid #dce2e9;background:white;alternate-background-color:#f8fafc;gridline-color:#e4e8ed;selection-background-color:#e9eff6;selection-color:#102543;}
QTableWidget QLineEdit {padding:2px;border-radius:2px;}
QHeaderView::section {background:#f2f5f9;color:#0b1931;font-size:12px;font-weight:600;border:0;border-bottom:1px solid #dce2e9;padding:7px;}
QMessageBox,QInputDialog {background:white;}
QToolTip {color:#0b1931;background:white;padding:6px;border:1px solid #dce2e9;}
"""


def frame(name,vertical=True,pad=0,gap=0):
    panel=QFrame()
    panel.setObjectName(name)
    return panel,box(panel,vertical,pad,gap)


def separator():
    item=QFrame()
    item.setObjectName('rule')
    return item


def set_style(item,name):
    item.setObjectName(name)
    item.style().unpolish(item)
    item.style().polish(item)


class Job(QThread):
    progress=Signal(str)
    ready=Signal(str)

    def __init__(self,func,owner):
        super().__init__(owner)
        self.func=func
        self.error=''
        self.result=None

    def run(self):
        try:
            self.result=self.func(self)
        except InterruptedError:
            pass
        except Exception as exc:
            self.error=str(exc) or type(exc).__name__


class Settings(QDialog):
    def __init__(self,window):
        super().__init__(window)
        self.setWindowTitle('Engine settings')
        self.resize(790,690)
        self.setMinimumSize(660,500)
        self.fields={}
        root=box(self,pad=22,gap=12)
        top=box(vertical=False,gap=4)
        top.addWidget(label('Engine settings','headline'))
        top.addStretch()
        top.addWidget(button('Import',None,self.load_file,'outline'))
        top.addWidget(button('Export',None,self.save_file,'outline'))
        root.addLayout(top)
        self.tabs=QTabWidget()
        root.addWidget(self.tabs,1)
        self.device=QComboBox()
        self.device.addItem(E.AUTO,E.AUTO)
        for d in window.options:
            self.device.addItem(d.label,d.label)
        for name,group,caption in (
            ('Server',O.SERVER,'The API key is kept in memory and excluded from profiles. Use a trusted network or a TLS proxy for remote access.'),
            ('Sampling',O.SAMPLING,'Defaults apply when the client omits a field. Set temperature to 0 for greedy decoding.'),
            ('CPU & OpenCL',O.PORTABLE,'These settings apply to the portable engine. Configure CUDA worker threads under Blackwell.')):
            view=QScrollArea()
            view.setWidgetResizable(True)
            pane=QWidget()
            view.setWidget(pane)
            self.tabs.addTab(view,name.replace('&','&&'))  # a single & would become a mnemonic
            stack=box(pane,pad=18,gap=15)
            note=label(caption)
            note.setWordWrap(True)
            stack.addWidget(note)
            grid=QFormLayout()
            grid.setHorizontalSpacing(18)
            grid.setVerticalSpacing(9)
            grid.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            grid.setLabelAlignment(Align.AlignLeft | Align.AlignVCenter)
            stack.addLayout(grid)
            if group is O.SERVER:
                grid.addRow(label('Processing device','field'),self.device)
                line=box(vertical=False,gap=4)
                self.key=QLineEdit(window.key)
                self.key.setPlaceholderText('Optional on this PC')
                self.key.setEchoMode(QLineEdit.EchoMode.Password)
                line.addWidget(self.key,1)
                line.addWidget(button('Generate',None,lambda:self.key.setText(secrets.token_urlsafe(27)),'outline'))
                line.addWidget(button('','copy',lambda:QApplication.clipboard().setText(self.key.text()),hint='Copy API key'))
                grid.addRow(label('API key','field'),line)
            for k,(title,default,low,high,hint) in group.items():
                field=QCheckBox('Enabled') if type(default) is bool else QLineEdit()
                field.setAccessibleName(title)
                lab=label(title,'field')
                tooltip=hint+'\n--'+k.replace('_','-')
                field.setToolTip(tooltip)
                lab.setToolTip(tooltip)
                if isinstance(field,QLineEdit):
                    field.setPlaceholderText('Optional' if low is None else str(default))
                self.fields[k]=field
                grid.addRow(lab,field)
            stack.addStretch()
        page=QWidget()
        native=box(page,pad=14,gap=10)
        self.tabs.addTab(page,'Blackwell')
        note=label('Overrides for the native Basalt server. Double-click a value to edit it. Leave it blank for the original setting. Some flags require specific hardware or engine modes.')
        note.setWordWrap(True)
        native.addWidget(note)
        tools=box(vertical=False,gap=10)
        self.search=QLineEdit()
        self.search.setPlaceholderText('Search flags, e.g. kv, expert-cache, prefill, spec')
        self.changed=QCheckBox('Overrides only')
        tools.addWidget(self.search,1)
        tools.addWidget(self.changed)
        native.addLayout(tools)
        self.flags=sorted(O.NATIVE)
        table=self.table=QTableWidget(len(self.flags),3)
        table.setHorizontalHeaderLabels(['Option','Section','Value'])
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(32)
        table.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(1,100)
        table.setColumnWidth(2,225)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        for i,k in enumerate(self.flags):
            section,spec=O.NATIVE[k]
            for j,text in enumerate(('--'+k,section,'')):
                cell=QTableWidgetItem(text)
                if j!=2:
                    cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                cell.setToolTip(spec.get('description',''))
                table.setItem(i,j,cell)
        native.addWidget(table,1)
        self.help=label('')
        self.help.setWordWrap(True)
        self.help.setMinimumHeight(59)
        native.addWidget(self.help)
        table.currentCellChanged.connect(self.describe)
        self.search.textChanged.connect(self.filter)
        self.changed.toggled.connect(self.filter)
        table.setCurrentCell(0,2)
        footer=box(vertical=False,gap=10)
        footer.addWidget(button('Restore defaults','refresh',self.reset))
        footer.addStretch()
        footer.addWidget(button('Cancel',None,self.reject))
        footer.addWidget(button('Save settings','check',self.apply,'primary',color='white'))
        root.addLayout(footer)
        self.fill(window.cfg)

    def describe(self,row,*_):
        if row<0:return
        spec=O.NATIVE[self.flags[row]][1]
        typ='Use true or false. ' if spec.get('type')=='boolean' else ''
        if 'enum' in spec:
            typ='Options: '+', '.join(map(str,spec['enum']))+'. '
        text=typ+spec.get('description','')
        self.help.setText(text[:275]+('…' if len(text)>275 else ''))
        self.help.setToolTip(text)

    def filter(self,*_):
        term=self.search.text().lower().strip().lstrip('-')
        first=None
        for i,k in enumerate(self.flags):
            hide=(self.changed.isChecked() and not self.table.item(i,2).text().strip()) or term not in k
            self.table.setRowHidden(i,bool(hide))
            if not hide and first is None:first=i
        if first is not None:
            self.table.setCurrentCell(first,2)
            self.describe(first)
        else:
            self.help.setText('No matching options.')

    def fill(self,cfg):
        idx=self.device.findData(cfg['device'])
        if idx<0:
            try:
                d=O.select(cfg['device'],self.parent().options)
                idx=self.device.findData(d.label if d else E.AUTO)
            except ValueError:
                self.device.addItem(cfg['device']+' (unavailable)',cfg['device'])
                idx=self.device.count()-1
        self.device.setCurrentIndex(idx)
        for k,f in self.fields.items():
            if isinstance(f,QCheckBox):f.setChecked(cfg[k])
            else:f.setText(str(cfg[k]))
        for i,k in enumerate(self.flags):
            self.table.item(i,2).setText(O.raw_value(cfg['native'].get(k,'')))
        self.filter()

    def collect(self):
        cfg=O.factory()
        cfg['device']=self.device.currentData()
        for k,f in self.fields.items():
            try:
                cfg[k]=f.isChecked() if isinstance(f,QCheckBox) else type(O.BASE[k])(f.text().strip())
                O.value(k,cfg[k])
            except ValueError as exc:
                f.setFocus()
                raise ValueError(f'Check {O.ALL[k][0]}. {exc}') from None
        for i,k in enumerate(self.flags):
            text=self.table.item(i,2).text().strip()
            if text:cfg['native'][k]=O.native_value(k,text)
        return O.checked(cfg)

    def reset(self):
        self.fill(O.factory())
        self.key.clear()

    def apply(self):
        try:
            self.result_cfg=self.collect()
            O.check_key(self.result_cfg,self.key.text())
            O.save(O.PROFILE,self.result_cfg)
            self.accept()
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,'Check settings',str(exc))

    def load_file(self):
        path,_=QFileDialog.getOpenFileName(self,'Load a trusted settings file','','Engine profile (*.json)')
        if path:
            try:self.fill(O.read(path))
            except (ValueError,OSError) as exc:QMessageBox.warning(self,'Import failed',str(exc))

    def save_file(self):
        path,_=QFileDialog.getSaveFileName(self,'Export settings','EngineRenewed.json','Engine profile (*.json)')
        if path:
            try:O.save(path,self.collect())
            except (ValueError,OSError) as exc:QMessageBox.warning(self,'Export failed',str(exc))


class Dashboard(QWidget):
    def __init__(self,cfg=None,key='',path=None,autostart=False):
        super().__init__()
        self.setWindowTitle('EngineRenewed · Inference server')
        self.setObjectName('shell')
        self.setMinimumSize(700,700)
        self.resize(860,820)
        self.cfg=O.checked(cfg or O.factory())
        self.key=key
        self.path=path or E.locate()
        self.autostart=autostart
        self.job=self.svc=None
        self.options=[E.CPU]
        self.running=self.closing=self.downloading=self.stopping=False
        self.cancel=E.threading.Event()
        outer=box(self)
        header,top=frame('top',False,gap=10)
        top.setContentsMargins(25,13,20,13)
        top.addWidget(logo(31))
        top.addWidget(label('EngineRenewed','brand'))
        top.addSpacing(4)
        top.addWidget(label('Opal inference server','brandSmall'))
        top.addStretch()
        self.logs=QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setMaximumBlockCount(400)
        self.logs.setPlaceholderText('Server events will appear here.')
        top.addWidget(button(' Logs','log',self.show_logs))
        self.advanced=button(' Settings','settings',self.settings,'outline')
        top.addWidget(self.advanced)
        outer.addWidget(header)
        page=box(vertical=False)
        page.setContentsMargins(23,18,23,17)
        sheet=QWidget()
        sheet.setMaximumWidth(940)
        page.addStretch()
        page.addWidget(sheet,1)
        page.addStretch()
        outer.addLayout(page,1)
        body=box(sheet,gap=13)
        hero,flex=frame('hero',False,pad=23,gap=10)
        left=box(gap=5)
        left.addWidget(label('INFERENCE SERVER','heroTag'))
        self.title=label('Stopped','title')
        self.info=label('Detecting hardware…','heroSub')
        self.info.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        left.addWidget(self.title)
        left.addWidget(self.info)
        flex.addLayout(left,1)
        self.run_button=button(' Start server','play',self.toggle,'run',color=INK)
        self.run_button.setMinimumWidth(159)
        flex.addWidget(self.run_button,0,Align.AlignVCenter)
        body.addWidget(hero,3)
        setup,group=frame('card',True,pad=17,gap=12)
        row=box(vertical=False,gap=8)
        text=box(gap=4)
        text.addWidget(label('MODEL','tag'))
        self.filename=label('','field')
        text.addWidget(self.filename)
        row.addLayout(text,1)
        self.browse=button(' Choose','file',self.choose,'outline','Choose model file')
        self.fetch=button(' Download','down',self.download,'outline')
        row.addWidget(self.fetch)
        row.addWidget(self.browse)
        group.addLayout(row)
        group.addWidget(separator())
        row=box(vertical=False,gap=9)
        row.addWidget(label('Processing device','field'))
        row.addStretch()
        self.pick=QComboBox()
        self.pick.setMinimumWidth(270)
        self.pick.setAccessibleName('Processing device')
        self.pick.addItem(E.AUTO,E.AUTO)
        self.pick.currentIndexChanged.connect(self.update_device)
        row.addWidget(self.pick,2)
        self.scan=button('','refresh',self.detect,hint='Refresh hardware')
        row.addWidget(self.scan)
        group.addLayout(row)
        body.addWidget(setup,3)
        body.addWidget(self.quick_card(),3)
        api,group=frame('card',True,pad=17,gap=11)
        row=box(vertical=False,gap=8)
        link=box(gap=4)
        link.addWidget(label('API BASE URL','tag'))
        self.url=label('','url')
        self.url.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        link.addWidget(self.url)
        row.addLayout(link,1)
        self.auth=button(' Copy key','key',self.copy_key,'outline')
        row.addWidget(self.auth)
        self.copy=button(' Copy URL','copy',self.copy_url,'outline')
        row.addWidget(self.copy)
        group.addLayout(row)
        group.addWidget(separator())
        stats=box(vertical=False,gap=15)
        self.metrics=[]
        for title in ('Model ID','Context','Requests','Active','Uptime'):
            col=box(gap=1)
            col.addWidget(label(title))
            metric=label('–','counter')
            metric.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
            self.metrics.append(metric)
            col.addWidget(metric)
            stats.addLayout(col,2 if len(self.metrics)<=2 else 1)
        group.addLayout(stats)
        body.addWidget(api,3)
        foot=box(vertical=False,gap=8)
        self.privacy=label('','sub')
        foot.addWidget(self.privacy)
        foot.addStretch()
        self.aux=label('EngineRenewed 1.1')
        foot.addWidget(self.aux)
        body.addLayout(foot)
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(500)
        self.detect()

    # Most-used options on the main screen; Settings has every option.
    QUICK=(('max_context','Context length'),('max_tokens','Max output (0 = auto)'),('temperature','Temperature'),
           ('top_p','Top P'),('top_k','Top K'),('enable_thinking','Thinking'))

    def quick_card(self):
        card,group=frame('card',True,pad=17,gap=12)
        row=box(vertical=False,gap=8)
        row.addWidget(label('QUICK SETTINGS','tag'),1)
        row.addWidget(button('All settings',None,self.settings,'small',hint='Open every engine option'))
        group.addLayout(row)
        grid=QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(5)
        self.quick={}
        for i,(k,title) in enumerate(self.QUICK):
            hint=O.ALL[k][4]
            name=label(title)
            name.setToolTip(hint)
            if type(O.BASE[k]) is bool:
                field=QCheckBox('Enabled')
                field.toggled.connect(lambda _,k=k:self.quick_changed(k))
            else:
                field=QLineEdit()
                field.setPlaceholderText(str(O.BASE[k]))
                field.editingFinished.connect(lambda k=k:self.quick_changed(k))
            field.setToolTip(hint+'\nDefault: '+str(O.BASE[k])+'   ·   --'+k.replace('_','-'))
            field.setAccessibleName(title)
            self.quick[k]=field
            col=i%3
            grid.addWidget(name,(i//3)*2,col)
            grid.addWidget(field,(i//3)*2+1,col)
            grid.setColumnStretch(col,1)
        group.addLayout(grid)
        self.quick_note=label('Changes apply the next time the server starts. Clients can override sampling per request.')
        self.quick_note.setWordWrap(True)
        group.addWidget(self.quick_note)
        self.fill_quick()
        return card

    def fill_quick(self):
        for k,field in self.quick.items():
            field.blockSignals(True)
            if isinstance(field,QCheckBox):
                field.setChecked(self.cfg[k])
            else:
                v=self.cfg[k]
                field.setText(f'{v:,}' if k=='max_context' else str(v))
                field.setProperty('invalid',False)
                set_style(field,'')
            field.blockSignals(False)

    def quick_changed(self,k):
        field=self.quick[k]
        try:
            if isinstance(field,QCheckBox):
                v=field.isChecked()
            else:
                text=field.text().strip().replace(',','').replace('_','').replace(' ','')
                v=type(O.BASE[k])(text) if text else O.BASE[k]
            cfg=O.checked(dict(self.cfg,**{k:v}))
            O.save(O.PROFILE,cfg)
        except (ValueError,OSError) as exc:
            msg=str(exc)
            if msg.startswith(('invalid literal','could not convert')):
                msg=f'{O.ALL[k][0]} must be a number.'
            field.setProperty('invalid',True)
            set_style(field,'')
            set_style(self.quick_note,'bad')
            self.quick_note.setText(msg)
            return
        self.cfg=cfg
        set_style(self.quick_note,'sub')
        self.quick_note.setText('Saved. Changes apply the next time the server starts. Clients can override sampling per request.')
        self.fill_quick()
        self.refresh()

    def detect(self):
        self.probe=Job(lambda _:E.devices(),self)
        self.probe.finished.connect(self.detected)
        self.probe.start()
        self.refresh()

    def detected(self):
        self.options=self.probe.result or [E.CPU]
        self.populate_devices()
        self.log(f'Hardware scan complete · {len(self.options)-1} GPU options')
        self.refresh()
        if self.closing:self.close()
        elif self.autostart:
            self.autostart=False
            self.toggle()

    def populate_devices(self):
        self.pick.blockSignals(True)
        self.pick.clear()
        self.pick.addItem(E.AUTO,E.AUTO)
        for d in self.options:
            self.pick.addItem(d.label+('  (busy)' if d.busy else ''),d.label)
        try:
            d=O.select(self.cfg['device'],self.options)
            selected=d.label if d else E.AUTO
        except ValueError:
            selected=self.cfg['device']
            self.pick.addItem(selected+' (unavailable)',selected)
        self.pick.setCurrentIndex(self.pick.findData(selected))
        self.pick.blockSignals(False)

    def update_device(self,index):
        if index>=0:
            self.cfg['device']=self.pick.currentData()
            self.refresh()

    def choose(self):
        path=pick_model(self)
        if path:self.set_path(path)

    def set_path(self,path):
        self.path=path
        (E.STATE/'model.txt').write_text(str(path),encoding='utf-8')
        self.refresh()

    def download(self):
        url=E.read_text(E.ROOT/'model-url.txt')
        if not url:
            url,ok=QInputDialog.getText(self,'Download model','Direct HTTPS link to the 62.7 GB .kryonix file')
            if not ok or not url.strip():return
        elif QMessageBox.question(self,'Download model','Download the 62.7 GB model to this computer?')!=QMessageBox.StandardButton.Yes:
            return
        self.downloading=True
        self.cancel.clear()
        self.begin(lambda job:E.download(url.strip(),job.progress.emit,self.cancel))

    def settings(self):
        dlg=Settings(self)
        if dlg.exec():
            self.cfg=dlg.result_cfg
            self.key=dlg.key.text()
            self.populate_devices()
            self.fill_quick()
            self.refresh()
            self.log('Settings saved.')
        dlg.deleteLater()

    def show_logs(self):
        view=QDialog(self)
        view.setWindowTitle('Server log')
        view.resize(740,475)
        layout=box(view,pad=20,gap=12)
        layout.addWidget(label('Server log','headline'))
        layout.addWidget(self.logs,1)
        foot=box(vertical=False)
        foot.addWidget(button('Open log folder','file',self.open_logs,'outline'))
        foot.addStretch()
        foot.addWidget(button('Close',None,view.accept,'primary'))
        layout.addLayout(foot)
        view.exec()
        self.logs.setParent(None)
        view.deleteLater()

    def open_logs(self):
        directory=E.STATE/'session'
        directory.mkdir(parents=True,exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))

    def log(self,text):
        self.logs.appendPlainText(time.strftime('%H:%M:%S')+'   '+text)

    def copy_url(self):
        QApplication.clipboard().setText(self.url.text())
        self.copy.setText(' Copied')
        QTimer.singleShot(1300,lambda:self.copy.setText(' Copy URL'))

    def copy_key(self):
        QApplication.clipboard().setText(self.key)
        self.auth.setText(' Copied')
        QTimer.singleShot(1300,lambda:self.auth.setText(' Copy key'))

    def refresh(self):
        busy=self.job is not None
        scanning=self.probe.isRunning()
        for w in (self.advanced,self.browse,self.fetch,self.pick,self.scan,*self.quick.values()):
            w.setEnabled(not busy and not scanning)
        self.filename.setText(E.MODEL if self.path else 'Choose or download Opal')
        self.filename.setToolTip(str(self.path or ''))
        self.fetch.setVisible(not self.path)
        self.url.setText(base_url(self.cfg))
        self.auth.setVisible(bool(self.key))
        self.privacy.setText(('This PC only' if self.cfg['host'].startswith('127.') else 'Network access · '+self.cfg['host'])
                             +('   ·   API key required' if self.key else '   ·   No API key'))
        self.metrics[0].setText(self.cfg['alias'])
        self.metrics[0].setToolTip(self.cfg['alias'])
        self.metrics[1].setText(f"{self.cfg['max_context']:,}")
        self.run_button.setEnabled(not scanning and not self.stopping)
        if busy:
            set_style(self.run_button,'stop')
            self.run_button.setIcon(glyph('stop','white'))
            self.run_button.setText(' Pause' if self.downloading else ' Stop server' if self.running else ' Cancel')
            self.title.setText('Stopping…' if self.stopping else 'Downloading' if self.downloading else 'Running' if self.running else 'Starting…')
            if self.running:self.info.setText(self.svc.device.label)
        else:
            set_style(self.run_button,'run')
            self.run_button.setIcon(glyph('play',INK))
            self.run_button.setText(' Start server' if self.path else ' Choose model')
            self.title.setText('Stopped' if self.path else 'Model required')
            note='Ready to start' if self.path else 'Select your Opal model to get started.'
            if self.path and not scanning:
                if self.pick.currentData()==E.AUTO:
                    note='Automatic · '+E.auto_order(self.options)[0].label
                else:note=self.pick.currentText()
            self.info.setText('Detecting hardware…' if scanning else note)
        self.tick()

    def tick(self):
        s=self.svc
        elapsed=int(time.monotonic()-s.started) if self.running and s and s.started else 0
        self.metrics[2].setText(str(s.requests if s else 0))
        self.metrics[3].setText(str(s.active if self.running else 0))
        self.metrics[4].setText(f'{elapsed//3600:d}:{elapsed//60%60:02d}:{elapsed%60:02d}' if self.running else '–')
        extra=''
        if self.running:
            if s.waiting:extra=f'{s.waiting} queued'
            elif s.last_rate:extra=f'Last decode · {s.last_rate:.1f} tokens/s'
        self.aux.setText(extra or 'EngineRenewed 1.1')

    def begin(self,func):
        self.job=job=Job(func,self)
        job.finished.connect(self.done)
        job.ready.connect(self.ready)
        job.progress.connect(self.progress)
        self.info.setText('Preparing…')
        self.refresh()
        job.start()

    def toggle(self):
        if self.job:
            self.stopping=True
            if self.downloading:self.cancel.set()
            else:self.svc.stop()
            self.refresh()
            return
        if not self.path:
            self.choose()
            return
        try:
            self.svc=Service(self.cfg,self.key)
            O.save(O.PROFILE,self.cfg)
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,'Check settings',str(exc))
            return
        def start(job):
            self.svc.progress=job.progress.emit
            self.svc.run(self.path,job.ready.emit)
        self.begin(start)

    def ready(self,text):
        if self.stopping:return
        self.running=True
        self.log('Ready · '+text)
        self.refresh()

    def progress(self,text):
        if not self.running:
            self.info.setText(text)
        if not text.startswith(('Verifying model','Downloading ·','Loading Blackwell ·')):
            self.log(text)

    def done(self):
        job=self.job
        cancelled=self.stopping
        self.job=None
        if self.downloading and job.result:
            self.set_path(job.result)
        self.log(job.error or ('Download paused.' if self.downloading and cancelled else 'Download verified.' if self.downloading else 'Server stopped.'))
        self.stopping=self.running=self.downloading=False
        self.refresh()
        job.deleteLater()
        if self.closing:self.close()
        elif job.error and not cancelled:
            QMessageBox.warning(self,'EngineRenewed',job.error[:800])

    def closeEvent(self,event):
        if self.job or self.probe.isRunning():
            self.closing=True
            if self.job and not self.stopping:self.toggle()
            event.ignore()
        else:
            event.accept()


def apply_theme(app):
    # Manrope (SIL OFL 1.1) is bundled; fall back to the system UI font if it cannot load.
    from PySide6.QtGui import QFontDatabase
    families=QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(FONT)))
    family=families[0] if families else ('Segoe UI' if E.WINDOWS else 'DejaVu Sans')
    font=QFont(family,10)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(font)
    app.setWindowIcon(QIcon(str(LOGO)))
    app.setStyleSheet(STYLE.replace('CHECK',(E.ASSETS/'check.svg').as_posix()))


def show_window(cfg,key,path,autostart):
    app=QApplication(sys.argv[:1])
    app.setStyle('Fusion')
    apply_theme(app)
    panel=Dashboard(cfg,key,path,autostart)
    panel.show()
    return app.exec()

