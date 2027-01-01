"""Send the assistant's own display cues to the companion, off the UI thread."""
from __future__ import annotations

import os
from queue import Queue, Empty, Full
import subprocess
from threading import Thread, Event
from PySide6.QtCore import QObject, QTimer, QProcess, Signal


def _stream(proc, messages, done):
    try:
        with proc.stdin as pipe:
            while True:
                try:
                    item=messages.get(timeout=.1)
                except Empty:
                    if done.is_set() or proc.poll() is not None:break
                    continue
                if item is None:break
                pipe.write(item)
                pipe.flush()
    except (OSError,ValueError):
        pass


class Companion(QObject):
    started=Signal()
    finished=Signal(int)
    errorOccurred=Signal(object)

    def __init__(self,parent,exe,home,*,args=(),owner=None):
        super().__init__(parent)
        self.command=[str(exe),*args]
        self.env=dict(os.environ,MEOW_HOME=str(home),MEOW_PIPE='1',MEOW_OWNER=str(owner or os.getpid()))
        self.proc=None
        self.monitor=QTimer(self,interval=100)
        self.monitor.timeout.connect(self.poll)

    def state(self):
        return QProcess.NotRunning if self.proc is None else QProcess.Running

    def start(self):
        if self.proc is not None:return
        try:
            proc=subprocess.Popen(self.command,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW,env=self.env)
        except OSError:
            self.errorOccurred.emit(QProcess.FailedToStart)
            return
        self.proc=proc
        self.done=Event()
        self.queue=Queue(6)
        self.worker=Thread(target=_stream,args=(proc,self.queue,self.done),daemon=True,name='Meow-display')
        self.worker.start()
        self.monitor.start()
        self.started.emit()

    def bytesToWrite(self):
        if not self.proc:return 0
        with self.queue.mutex:return sum(len(packet) for packet in self.queue.queue if packet)

    def write(self,packet):
        if not self.proc or self.done.is_set() or len(packet)>255990:return 0
        try:self.queue.put_nowait(bytes(packet))
        except Full:return 0
        return len(packet)

    def closeWriteChannel(self):
        if not self.proc:return
        self.done.set()
        try:self.queue.put_nowait(None)
        except Full:pass

    def poll(self):
        p=self.proc
        if not p or p.poll() is None:return
        self.done.set()
        self.monitor.stop()
        self.proc=None
        self.exit_code=p.returncode
        self.finished.emit(p.returncode)

    def waitForFinished(self,ms):
        if not self.proc:return True
        try:self.proc.wait(timeout=ms/1000)
        except subprocess.TimeoutExpired:return False
        self.poll()
        return True

    def kill(self):
        if self.proc and self.proc.poll() is None:
            try:self.proc.kill()
            except OSError:pass
