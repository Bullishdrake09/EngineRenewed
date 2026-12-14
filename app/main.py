"""Start the EngineRenewed control panel or run headless."""
from __future__ import annotations

import signal
import sys
import os
import engine as E
import options as O
from service import Service

if __name__!='__main__':
    from dashboard import Dashboard, STYLE


def instance_lock():
    # GUI and terminal share one private session directory.
    f=(E.STATE/'server.lock').open('a+b')
    try:
        if E.WINDOWS:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise RuntimeError('EngineRenewed is already running. Close it before starting a second instance.') from None
    return f


def main():
    # Redirected output on Windows uses the ANSI code page; never fail on a character it lacks.
    for stream in (sys.stdout,sys.stderr):
        if stream is not None and hasattr(stream,'reconfigure'):
            stream.reconfigure(errors='replace')
    E.STATE.mkdir(parents=True,exist_ok=True)
    args,cfg,key=O.arguments(sys.argv[1:])
    if args.list_devices:
        for d in E.devices():
            print(d.kind+(':'+d.id if d.id else ''),d.label,'(low VRAM)' if d.busy else '')
        return 0
    with instance_lock():
        path=args.model.resolve() if args.model else E.locate()
        if args.serve:
            svc=Service(cfg,key,lambda msg:print(msg,flush=True))
            signal.signal(signal.SIGTERM,lambda *a:svc.stop())
            try:
                svc.run(path,lambda label:print('Ready on '+label,flush=True))
            except (KeyboardInterrupt,InterruptedError):
                svc.stop()
            return 0
        from dashboard import show_window
        return show_window(cfg,key,path,args.start)


if __name__=='__main__':
    try:
        sys.exit(main())
    except (OSError,ValueError,RuntimeError) as exc:
        if sys.stderr is not None:
            print('EngineRenewed:',exc,file=sys.stderr)
        else:
            from PySide6.QtWidgets import QApplication,QMessageBox
            app=QApplication.instance() or QApplication([])
            QMessageBox.warning(None,'EngineRenewed',str(exc))
        sys.exit(1)
