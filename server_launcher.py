
import os
import sys
import app

DATA = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "QchatNetwork"
)

os.makedirs(DATA, exist_ok=True)

app.BASE = getattr(sys, "_MEIPASS", os.path.dirname(__file__))
app.DB = os.path.join(DATA, "qchat.db")
app.UP = os.path.join(DATA, "uploads")
app.CRT = os.path.join(DATA, "qchat.crt")
app.KEY = os.path.join(DATA, "qchat.key")

os.makedirs(app.UP, exist_ok=True)

app.main()
