import os, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, ".")
from PySide6.QtWidgets import QApplication, QDialog
from PySide6.QtGui import QPixmap, QPainter
app = QApplication.instance() or QApplication([])
from app.ui.design_system import Switch, apply_switch_theme
from app.ui import qt_theme

def sample(sw):
    pix = QPixmap(sw.size())
    pix.fill(qt_theme.palette("studio")["panel"])
    from PySide6.QtCore import QPoint
    sw.render(pix, QPoint(0, 0))
    img = pix.toImage()
    # sample centre of track area and thumb side
    def px(x, y):
        c = img.pixelColor(int(x), int(y))
        return f"#{c.red():02X}{c.green():02X}{c.blue():02X}"
    cx, cy = sw.width()/2, sw.height()/2
    left, right = 8, sw.width()-8
    return px(left, cy), px(cx, cy), px(right, cy)

for theme in ("studio", "light"):
    colors = qt_theme.palette(theme)
    apply_switch_theme(colors)
    app.setStyleSheet(qt_theme.stylesheet(colors))
    off = Switch(); off.setChecked(False); off.show(); app.processEvents()
    on = Switch(); on.setChecked(True); on._thumb = 1.0; on.show(); app.processEvents()
    import time
    app.processEvents()
    print(theme, 'off thumb', off.thumbPos, 'on thumb', on.thumbPos, 'on checked', on.isChecked())
    dis = Switch(); dis.setEnabled(False); dis.show(); app.processEvents()
    print(theme, "OFF(left,mid,right)=", sample(off))
    print(theme, "ON (left,mid,right)=", sample(on))
    print(theme, "DIS(mid)=", sample(dis)[1], "thumb anim range ok:", 0.0 <= off.thumbPos <= 1.0)

from app.ui.qt_settings import QtSettingsDialog
from app.ui.qt_window import QtJarvisWindow
from app.ui.prefs import Preferences
from app.ui.store import ConversationStore
from app.ui.services import DesktopService
import tempfile, queue
from pathlib import Path
from types import SimpleNamespace

class FA:
    conversation=[{"role":"system","content":"s"}]; language="en"
    def ask(self,m): return "ok"
    def reset(self): pass
class FV:
    recording=False; speaking=False
    def status(self): return {"whisper":True,"piper":True}
    def speak(self,t,language=None): return True
    def preview_voice(self,l,v): return ({"ok":True},None)
    def set_voice(self,l,v): return True
    def stop_speaking(self): return False
    def stop_all(self): pass
    def start_recording(self): return True
    def stop_recording(self): pass
    def send_recording(self): return True
    def transcribe(self,p): return {"text":"x","language":"en","confidence":"high"}
class FL:
    running=False; mode="wake"
    def start(self,mode="wake"): self.running=True; self.mode=mode; return True
    def stop(self,wait=True): self.running=False; return True
    def set_mode(self,m): self.mode=m
    def pause(self,wait=False): pass
    def finish_recording(self): return True
    def resume(self): pass
    def after_reply(self): pass
class FW:
    def start(self): return True
    def stop(self): return True

tmp = tempfile.mkdtemp()
store = ConversationStore(path=Path(tmp)/"c.json"); store.new("t")
svc = DesktopService(assistant=FA(), store=store, events=queue.Queue())
prefs = Preferences(path=Path(tmp)/"p.json")
w = QtJarvisWindow(service=svc, voice=FV(), wake=FW(), prefs=prefs, voice_listener=FL())
w.show(); app.processEvents()
sws = w.findChildren(Switch)
print("window switches:", len(sws), [(s.accessibleName() or s.objectName(), s.state_label(), s.width(), s.height()) for s in sws])
d = QtSettingsDialog(w); d.show(); app.processEvents()
print("settings switches:", len(d.findChildren(Switch)))
for s in d.findChildren(Switch):
    print("  ", s.state_label(), s.toolTip())
print("AUDIT DONE")
