"""What every *2VR window remembers in the same way: the width of the menu, the page it opens on, the closed groups of the menu.

`kitprefs.start(channel, folder)` next to the app's own bridge; the page takes it with `K.prefs(channel.objects.kit)`
before K.frame. The master is Kit2VR/kit/kitprefs.py: change it there, then copy it to the apps.
"""
import json, os
from PySide6.QtCore import Property, QObject, Slot


class Prefs(QObject):
    def __init__(self, folder, parent=None):
        super().__init__(parent)
        self.path = os.path.join(os.environ.get("KIT_PREFS") or str(folder), "window.json")

    def read(self):
        try:
            with open(self.path, encoding="utf-8") as f: d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError): return {}

    @Property(str, constant=True)
    def saved(self): return json.dumps(self.read())

    @Slot(str, str)
    def keep(self, key, value):
        if key not in ("width", "start", "closed") or len(value) > 2000: return
        d = self.read(); d[key] = json.loads(value); os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path + ".new", "w", encoding="utf-8") as f: json.dump(d, f)
        os.replace(self.path + ".new", self.path)


def start(channel, folder):
    channel.kitprefs = Prefs(folder, channel)            # kept: the channel does not own what it shows
    channel.registerObject("kit", channel.kitprefs)
    return channel.kitprefs
