"""Minimal stand-in for Assetto Corsa's ac module (testing only).

Tests drive the simulated car by writing to STATE; UI calls are recorded so
tests can read back what the app displayed.
"""

import acsys

STATE = {}
TEXT = {}
COLOR = {}
VISIBLE = {}
LISTENERS = {}
LOG = []
SIZES = {}
TRACK = {"car": "test_car", "track": "test_track", "layout": "", "length": 3000.0}
PIT = {"pitline": False, "pit": False}
_next = [100]

_CS_NAMES = dict((v, k) for k, v in vars(acsys.CS).items() if not k.startswith("_"))


def _id():
    _next[0] += 1
    return _next[0]


def reset():
    STATE.clear(); TEXT.clear(); COLOR.clear(); VISIBLE.clear()
    LISTENERS.clear(); del LOG[:]; SIZES.clear()
    PIT["pitline"] = PIT["pit"] = False


def newApp(name):
    i = _id(); TEXT[i] = name; return i


def setTitle(w, t): pass
def setBackgroundOpacity(w, o): pass
def drawBorder(w, b): pass
def setIconPosition(w, x, y): pass
def setPosition(c, x, y): pass
def setFontSize(c, s): pass
def setFontAlignment(c, a): pass


def setSize(c, w, h):
    SIZES[c] = (w, h)


def addLabel(w, text):
    i = _id(); TEXT[i] = text; return i


def addButton(w, text):
    i = _id(); TEXT[i] = text; return i


def addOnClickedListener(c, fn):
    LISTENERS[c] = fn


def setText(c, text):
    assert isinstance(text, str), text
    TEXT[c] = text


def setFontColor(c, r, g, b, a):
    COLOR[c] = (r, g, b, a)


def setVisible(c, v):
    VISIBLE[c] = v


def log(msg):
    LOG.append(msg)


def console(msg):
    LOG.append(msg)


def getCarName(car): return TRACK["car"]
def getTrackName(car): return TRACK["track"]
def getTrackConfiguration(car): return TRACK["layout"]
def getTrackLength(car): return TRACK["length"]
def isCarInPitline(car): return PIT["pitline"]
def isCarInPit(car): return PIT["pit"]


def getCarState(car, cs, *extra):
    return STATE[_CS_NAMES[cs]]
