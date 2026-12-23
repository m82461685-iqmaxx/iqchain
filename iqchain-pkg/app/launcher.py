#!/usr/bin/env python3
import ast, base64, codecs, json, os, re, shutil, socket, subprocess, sys, threading, time, unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

BASE = Path(__file__).resolve().parent
MODS = BASE / "mods"
TEMPLATE = MODS / "template"
DATASETS = TEMPLATE / "data_sets"
CFG = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
NAMES = CFG["modules"]
FILES = dict(zip(NAMES, CFG["files"]))
WIN = os.name == "nt"
ANSI = re.compile(r"\x1b(\][^\x07\x1b]*(\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[()].|.)")
RESET = "\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?2004l\x1b[0m\x1b[?25h"
OUT_LOCK = threading.RLock()

def emit(data):
    with OUT_LOCK:
        if isinstance(data, str):
            data = data.encode("utf-8", "replace")
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()

def command(name):
    f = MODS / FILES[name]
    ext = f.suffix.lower()
    if ext in (".py", ".pyz", ".iqchain", ".iqchan"):
        return [sys.executable, "-u", str(f)]
    if ext == ".sh":
        return [shutil.which("sh") or "sh", str(f)]
    if ext == ".ps1":
        return ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(f)]
    if ext in (".bat", ".cmd"):
        return ["cmd", "/c", str(f)]
    with open(f, "rb") as h:
        head = h.read(120)
    if head.startswith(b"#!") and b"python" in head.split(b"\n")[0]:
        return [sys.executable, "-u", str(f)]
    if WIN:
        return [str(f)] if ext == ".exe" else [sys.executable, "-u", str(f)]
    f.chmod(f.stat().st_mode | 0o111)
    if not head.startswith((b"#!", b"\x7fELF")):
        return [sys.executable, "-u", str(f)]
    return [str(f)]

def environment():
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    env["IQCHAIN_TEMPLATE"] = str(TEMPLATE)
    env["IQCHAIN_DATASETS"] = str(DATASETS)
    return env

# ---------- terminal ----------
class Term:
    def __enter__(self):
        self.pending = ""
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        if WIN:
            import ctypes
            k = ctypes.windll.kernel32
            self.k, self.hin, self.hout = k, k.GetStdHandle(-10), k.GetStdHandle(-11)
            self.old_in, self.old_out = ctypes.c_uint32(), ctypes.c_uint32()
            k.GetConsoleMode(self.hin, ctypes.byref(self.old_in))
            k.GetConsoleMode(self.hout, ctypes.byref(self.old_out))
            k.SetConsoleMode(self.hin, 0x0200 | 0x0080)  # VT input: keys and mouse
            k.SetConsoleMode(self.hout, self.old_out.value | 0x0005)
            emit("\x1b[?1049h")
            return self
        import termios, tty
        self.fd = sys.stdin.fileno()
        self.old = termios.tcgetattr(self.fd)
        tty.setraw(self.fd)
        emit("\x1b[?1049h")
        return self

    def __exit__(self, *exc):
        emit(RESET + "\x1b[?1049l")
        if WIN:
            self.k.SetConsoleMode(self.hin, self.old_in.value)
            self.k.SetConsoleMode(self.hout, self.old_out.value)
            return
        import termios
        termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old)

    def read(self, timeout=0.1):
        if WIN:
            import msvcrt
            end = time.time() + timeout
            while not msvcrt.kbhit():
                if time.time() > end:
                    return b""
                time.sleep(0.02)
            text = ""
            while msvcrt.kbhit():
                text += msvcrt.getwch()
            return text.encode("utf-8", "replace")
        import select
        if not select.select([self.fd], [], [], timeout)[0]:
            return b""
        return os.read(self.fd, 1024)

    def keys(self):
        self.pending += self.decoder.decode(self.read())
        found, s = [], self.pending
        names = {"\x1b[A": "up", "\x1bOA": "up", "\x1b[B": "down", "\x1bOB": "down",
                 "\x1b[5~": "pgup", "\x1b[6~": "pgdn", "\x1b[H": "home", "\x1b[F": "end",
                 "\r": "in", "\n": "in", "\t": "in", "\x0f": "out", "q": "out", "\x03": "quit",
                 "y": "yes", "Y": "yes", "n": "no", "N": "no"}
        while s:
            mouse = re.match(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])", s)
            if mouse:
                button, _, row, kind = mouse.groups()
                if button == "64":
                    found.append(("up", 0))
                elif button == "65":
                    found.append(("down", 0))
                elif button == "0" and kind == "M":
                    found.append(("click", int(row)))
                s = s[mouse.end():]
                continue
            seq = re.match(r"\x1b(\[<[\d;]*$|\[[\d;]*[A-Za-z~]|O[A-Za-z])", s)
            if seq and seq.group(1).startswith("[<"):
                break
            token = seq.group(0) if seq else s[0]
            if token in names:
                found.append((names[token], 0))
            s = s[len(token):]
        self.pending = s
        return found

# ---------- drawing ----------
def char_width(c):
    if unicodedata.category(c) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(c) in "WF" else 1

def clean(text):
    return "".join(c if c.isprintable() or unicodedata.category(c) == "Cf" else " "
                   for c in text.expandtabs(4))

def wrap(text, width):
    width = max(width, 2)
    rows, row, used = [], "", 0
    for c in clean(text):
        w = char_width(c)
        if used + w > width:
            rows.append(row)
            row, used = "", 0
        row += c
        used += w
    return rows + [row]

def fit(text, width, center=False):
    first = wrap(text, width)[0]
    gap = max(width - sum(map(char_width, first)), 0)
    left = gap // 2 if center else 0
    return " " * left + first + " " * (gap - left)

def paint(color, text):
    return "\x1b[1;38;5;%dm%s\x1b[0m" % (color, text)

# same look as the tunnel module: orange accent, white text, grey hints, thin frame
ORANGE = 214
APP_NAME, APP_VERSION, APP_AUTHOR = "IQchain", "v0.01", "IQmaxx (DK)"
WIDE = {"I": ("#####", "  #  ", "  #  ", "  #  ", "#####", "     "),
        "Q": (" ##### ", "##   ##", "##   ##", "## # ##", " ##### ", "    ## "),
        "C": (" ##### ", "##     ", "##     ", "##     ", " ##### ", "       "),
        "H": ("##   ##", "##   ##", "#######", "##   ##", "##   ##", "       "),
        "A": (" ##### ", "##   ##", "#######", "##   ##", "##   ##", "       "),
        "N": ("##   ##", "###  ##", "## # ##", "##  ###", "##   ##", "       ")}
SMALL = {"I": ("###", " # ", " # ", " # ", "###", "   "),
         "Q": (" # ", "# #", "# #", "# #", " ##", "  #"),
         "C": (" ##", "#  ", "#  ", "#  ", " ##", "   "),
         "H": ("# #", "# #", "###", "# #", "# #", "   "),
         "A": (" # ", "# #", "###", "# #", "# #", "   "),
         "N": ("# #", "###", "###", "###", "# #", "   ")}

def frame_width():
    return max(min(shutil.get_terminal_size().columns - 2, 76), 20)

def edge(left, right):
    return paint(ORANGE, left + "\u2500" * (frame_width() - 2) + right)

def row(text, style="97", center=False):
    side = paint(ORANGE, "\u2502")
    return "%s \x1b[%sm%s\x1b[0m %s" % (side, style, fit(text, frame_width() - 4, center), side)

def banner(cols, rows):
    """Framed logo like the tunnel module; shrinks when the screen is zoomed in."""
    brand = "1;38;5;%d" % ORANGE
    if rows >= 24 and frame_width() >= 31:
        font = WIDE if frame_width() - 4 >= 51 else SMALL
        logo = [row(" ".join(font[c][i] for c in "IQCHAIN"), brand, True) for i in range(6)]
        return ([edge("\u250c", "\u2510")] + logo +
                [row("%s  %s" % (APP_NAME, APP_VERSION), "97", True),
                 row("developed by " + APP_AUTHOR, "90", True), edge("\u2514", "\u2518")])
    if rows >= 12:
        return [edge("\u250c", "\u2510"), row("%s  %s" % (APP_NAME, APP_VERSION), brand, True),
                edge("\u2514", "\u2518")]
    return []

def box(title, body, footer):
    """body: (text, selected) pairs. Returns the screen row of the first body line."""
    cols, rows = shutil.get_terminal_size()
    pad = " " * max((cols - frame_width()) // 2, 0)
    head = banner(cols, rows)
    lines = head + [edge("\u250c", "\u2510"), row(title, "1;38;5;%d" % ORANGE, True), edge("\u251c", "\u2524")]
    first = len(lines) + 1
    for i in range(max(rows - len(head) - 5, 1)):
        text, lit = body[i] if i < len(body) else ("", False)
        lines.append(row(text, "1;38;5;%d" % ORANGE if lit else "97"))
    lines.append(edge("\u2514", "\u2518"))
    lines = [pad + l for l in lines] + ["\x1b[90m%s\x1b[0m" % fit(footer, cols - 1, True)]
    emit("\x1b[r\x1b[?25l\x1b[H\x1b[2J" + "\r\n".join(lines))
    return first

def room():
    cols, rows = shutil.get_terminal_size()
    return max(rows - len(banner(cols, rows)) - 5, 1)

def pick(term, title, items, pos=0, empty="(empty)", hook=None):
    """items: a function returning labels. Returns the chosen index, None (back) or -1 (Ctrl+C)."""
    last, first = None, 1
    emit("\x1b[?1000h\x1b[?1006h")
    while True:
        if hook:
            hook()
        labels = items()
        size = shutil.get_terminal_size()
        step_rows = 2 if len(labels) * 2 <= room() else 1
        visible = max(room() // step_rows, 1)
        pos = max(0, min(pos, len(labels) - 1))
        top = max(0, min(pos - visible // 2, len(labels) - visible))
        state = (tuple(labels), pos, size)
        if state != last:
            last = state
            body = []
            for i in range(top, min(top + visible, len(labels))):
                body.append((" %s %s" % ("\u203a" if i == pos else " ", labels[i]), i == pos))
                body += [("", False)] * (step_rows - 1)
            if not labels:
                body = [(" " + l, False) for l in wrap(empty, frame_width() - 5)]
            first = box(title, body, "↑↓/wheel · Enter/tap/^I in · ^O out")
        for key, row in term.keys():
            move = {"up": -1, "down": 1, "pgup": -visible, "pgdn": visible}.get(key)
            if move and labels:
                pos = (pos + move) % len(labels) if abs(move) == 1 else max(0, min(pos + move, len(labels) - 1))
            elif key in ("home", "end"):
                pos = 0 if key == "home" else len(labels) - 1
            elif key == "click":
                offset = row - first
                index = top + offset // step_rows
                if 0 <= offset < visible * step_rows and index < len(labels):
                    emit(RESET)
                    return index
            elif key == "in" and labels:
                emit(RESET)
                return pos
            elif key in ("out", "quit"):
                emit(RESET)
                return -1 if key == "quit" else None

def confirm(term):
    """Ctrl+C question. True = continue (start again), False = stop everything."""
    last, pos, first = None, 0, 1
    emit("\x1b[?1000h\x1b[?1006h")
    while True:
        size = shutil.get_terminal_size()
        if (size, pos) != last:
            last = (size, pos)
            body = [(fit("Do you need to continue?", frame_width() - 4, True).rstrip(), False), ("", False),
                    ("  Y  -  start again from templates", pos == 0),
                    ("  N  -  stop everything", pos == 1)]
            if room() < 4:
                body = body[2:]
            first = box("STOP?", body, "Press Y or N")
            question = len(body) - 2
        for key, row in term.keys():
            if key in ("yes", "no"):
                emit(RESET)
                return key == "yes"
            if key in ("up", "down"):
                pos = 1 - pos
            elif key == "in" or (key == "click" and 0 <= row - first - question < 2):
                emit(RESET)
                return (row - first - question if key == "click" else pos) == 0

# ---------- datasets ----------
def view(term, path):
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raw = str(e)
    try:
        raw = json.dumps(json.loads(raw), indent=2, ensure_ascii=False)
    except ValueError:
        pass
    top, last = 0, None
    emit("\x1b[?1000h\x1b[?1006h")
    while True:
        size = shutil.get_terminal_size()
        visible = room()
        if (top, size) != last:
            if last is None or size != last[1]:
                lines = [r for l in raw.split("\n") for r in wrap(l, frame_width() - 4)]
            top = max(0, min(top, len(lines) - visible))
            last = (top, size)
            box(path.stem, [(l, False) for l in lines[top:top + visible]],
                "%d/%d · ↑↓/wheel · ^O back" % (min(top + visible, len(lines)), len(lines)))
        for key, _ in term.keys():
            if key in ("out", "quit"):
                emit(RESET)
                return
            top += {"up": -1, "down": 1, "pgup": -visible, "pgdn": visible,
                    "home": -len(lines), "end": len(lines)}.get(key, 0)
            top = max(0, min(top, len(lines) - visible))

def datasets(term, hook):
    pos = 0
    while True:
        snapshot = sorted(DATASETS.glob("*_data.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        choice = pick(term, "DATASETS (%d)" % len(snapshot), lambda: [p.stem for p in snapshot],
                      pos, "No data yet. It appears when " + NAMES[0] + " creates a JSON file.", hook)
        if choice is None or choice < 0:
            return
        pos = choice
        view(term, snapshot[choice])

def choose_template(term):
    files = sorted(p for p in TEMPLATE.iterdir() if p.is_file() and not p.name.startswith("."))
    labels = []
    for p in files:
        n = sum(1 for q in files[:len(labels)] if q.stem == p.stem)
        labels.append(p.stem + (" (%d)" % (n + 1) if n else ""))
    choice = pick(term, "SELECT TEMPLATE", lambda: labels, 0, "No files. Put them in " + str(TEMPLATE))
    return None if choice is None or choice < 0 else files[choice]

# ---------- clipboard ----------
def copy(text):
    """Windows: clip. Linux desktop: wl-copy/xclip/xsel. Termux and others: OSC 52."""
    tools = []
    if WIN:
        tools = [["clip"]]
    elif os.environ.get("WAYLAND_DISPLAY"):
        tools = [["wl-copy"]]
    if not WIN and os.environ.get("DISPLAY"):
        tools += [["xclip", "-selection", "clipboard"], ["xsel", "-ib"]]
    for tool in tools:
        if shutil.which(tool[0]):
            try:
                data = text.encode("utf-16" if WIN else "utf-8")
                if subprocess.run(tool, input=data, timeout=3, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL).returncode == 0:
                    return "Copied!"
            except (OSError, subprocess.TimeoutExpired):
                pass
    emit("\x1b]52;c;%s\x07" % base64.b64encode(text.encode("utf-8")).decode("ascii"))
    if "com.termux" in os.environ.get("PREFIX", ""):
        return "Copied!"
    return "Copy sent (if paste fails, install xclip)"

LOCAL = re.compile(r"(?:https?://)?(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]):\d{2,5}(?:/[^\s\"'<>)\]]*)?")
# only the link that follows "public:", never the text after it
PUBLIC = re.compile(r"\bpublic\s*:\s*((?:https?://)?(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}"
                    r"(?::\d{1,5})?(?:/[A-Za-z0-9\-._~%!$&*+=:@/?#]*)?)", re.I)

def public_link(raw):
    # colours vanish; cursor movements become a space so neighbouring words don't glue to the link
    text = ANSI.sub(lambda m: "" if m.group(0).endswith("m") else " ", raw)
    found = PUBLIC.findall(text)
    return found[-1].rstrip(".,:;!?") if found else None

# ---------- module data ----------
def json_files():
    """Every JSON a module could have written, with a change stamp. Our own data files are left out."""
    found = {}
    for f in MODS.rglob("*.json"):
        if f.parent == DATASETS and f.name.endswith("_data.json") or DATASETS / "old" in f.parents:
            continue
        try:
            st = f.stat()
            found[f] = (st.st_mtime_ns, st.st_size)
        except OSError:
            pass
    return found

def takes_url(name):
    """True when the module accepts the local URL on its command line (the tunnel does)."""
    try:
        return b'add_argument("local_url"' in (MODS / FILES[name]).read_bytes()
    except OSError:
        return False

def listening(url):
    target = urlparse(url)
    try:
        with socket.create_connection((target.hostname, target.port or 80), timeout=0.3):
            return True
    except (OSError, ValueError):
        return False

# ---------- background sessions ----------
class Session:
    def __init__(self, name, value=None, record=False, args=()):
        """value: text typed into the module's first prompt. record: save a dataset."""
        self.name, self.value = name, value
        self.buffer, self.attached, self.done, self.code = bytearray(), False, False, None
        self.local, self.public, self.chained, self.changed = None, None, False, 0.0
        self.local_since = 0.0
        self.lock = threading.Lock()
        self.note = ""
        self.started = datetime.now()
        self.record = None
        self.before = json_files() if record else {}
        if record:
            DATASETS.mkdir(parents=True, exist_ok=True)
            # one file per template; every run saves into the same file
            self.record = DATASETS / (Path(value).stem + "_data.json")
        cols, rows = shutil.get_terminal_size()
        if WIN:
            self.proc = subprocess.Popen(command(name) + list(args), cwd=str(MODS), env=environment(), bufsize=0,
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        else:
            import pty
            self.master, slave = pty.openpty()
            self.resize(cols, rows - 3)
            try:
                self.proc = subprocess.Popen(
                    [sys.executable, str(Path(__file__).resolve()), "_tty", *command(name), *args],
                    stdin=slave, stdout=slave, stderr=slave, cwd=str(MODS), env=environment(),
                    start_new_session=True)
            finally:
                os.close(slave)
        self.save()
        self.thread = threading.Thread(target=self.pump, daemon=True)
        self.thread.start()
        if WIN and value:
            threading.Timer(0.8, self.send, [(value + "\n").encode("utf-8")]).start()

    def resize(self, cols, rows):
        if not WIN and not self.done:
            import fcntl, struct, termios
            try:
                fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", max(rows, 2), cols, 0, 0))
            except OSError:
                pass

    def send(self, data):
        try:
            if WIN:
                self.proc.stdin.write(data)
                return
            while data:
                data = data[os.write(self.master, data):]
        except (OSError, ValueError):
            pass

    def text(self):
        with self.lock:
            return ANSI.sub("", self.buffer.decode("utf-8", "replace"))

    def scan(self, idle):
        text = self.text()
        if not idle:
            text = text[:text.rfind("\n") + 1]
        if not self.local:
            found = LOCAL.search(text)
            if found:
                url = found.group(0).rstrip(".,;").replace("0.0.0.0", "localhost")
                self.local = url if "://" in url else "http://" + url
                self.local_since = time.time()
        with self.lock:
            raw = self.buffer[-20000:].decode("utf-8", "replace")
        if not idle:
            raw = raw[:raw.rfind("\n") + 1]
        link = public_link(raw)
        if link and self.name == NAMES[1] and link != self.public:
            self.public = link
            self.note = copy(self.public)  # automatic, even while in the background
            self.changed = time.time()

    def feed(self, data):
        if WIN:
            data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        with self.lock:
            self.buffer += data
            del self.buffer[:-1000000]
            self.changed = time.time()
            if self.attached:
                emit(data)

    def pump(self):
        inject = None if WIN else self.value
        begin = last_data = last_save = time.time()
        got, unscanned = False, False
        while True:
            data = b""
            try:
                if WIN:
                    data = os.read(self.proc.stdout.fileno(), 4096)
                    if not data:
                        break
                else:
                    import select
                    if select.select([self.master], [], [], 0.1)[0]:
                        data = os.read(self.master, 4096)
                        if not data:
                            break
                    elif self.proc.poll() is not None:
                        break
            except OSError:
                break
            now = time.time()
            if data:
                got, unscanned, last_data = True, True, now
                self.feed(data)
                self.scan(False)
            elif unscanned and now - last_data > 0.5:
                self.scan(True)
                unscanned = False
            # type the value and press Enter once the module's prompt has appeared
            if inject and ((got and now - last_data > 0.4) or now - begin > 5):
                self.send((inject + "\r").encode("utf-8"))
                inject = None
            if now - last_save > 1:
                self.save()
                last_save = now
        self.scan(True)
        self.code = self.proc.wait()
        self.done = True
        self.save()

    def save(self):
        """Put only the JSON data the module created or changed into <template>_data.json.
        Nothing from the screen is ever stored."""
        if not self.record:
            return
        new = {}
        for f, stamp in json_files().items():
            if self.before.get(f) == stamp:
                continue
            try:
                value = json.loads(f.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue  # still being written; picked up on the next pass
            new[f.relative_to(MODS).with_suffix("").as_posix().replace("template/data_sets/", "")] = value
        if not new:
            return
        try:
            data = json.loads(self.record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if all(data.get(k) == v for k, v in new.items()):
            return
        data.update(new)
        try:
            tmp = self.record.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.record)
        except OSError:
            pass

    def footer(self, local):
        """Three fixed rows under the module output."""
        cols, rows = shutil.get_terminal_size()
        if self.public:
            info = [self.note] + wrap(self.public, cols - 1)[:2]
        else:
            info = ["\u2500" * (cols - 1), ("local: " + local) if local else self.name, "^O menu \u00b7 ^C stop"]
        out = "\x1b7\x1b[1;%dr" % max(rows - 3, 2)
        for i in range(3):
            line = wrap(info[i] if i < len(info) else "", cols - 1)[0]
            out += "\x1b[%d;1H\x1b[2K%s" % (rows - 2 + i, paint(214, line))
        emit(out + "\x1b8")

    def stop(self):
        """Stop the module together with everything it started."""
        try:
            if WIN:
                if self.proc.poll() is None:
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    self.proc.kill()
                self.thread.join(timeout=3)
                return
            import signal
            os.killpg(self.proc.pid, signal.SIGHUP)
            os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                pass
            os.killpg(self.proc.pid, signal.SIGKILL)
        except OSError:
            pass
        self.thread.join(timeout=3)

# ---------- boot loader ----------
class App:
    def __init__(self, term):
        self.term, self.sessions, self.local = term, {}, None

    def start(self, index, value=None):
        name = NAMES[index]
        args = []
        if index == 1 and value and takes_url(name):
            args, value = [value], None  # handed over directly: nothing to type, install can take its time
        try:
            self.sessions[name] = Session(name, value, record=index == 0 and value is not None, args=args)
        except OSError as e:
            pick(self.term, "CANNOT START", lambda: [str(e)])
            return False
        return True

    def advance(self):
        """Module 1 printed a localhost address: start module 2 with it."""
        first = self.sessions.get(NAMES[0])
        if not first or first.chained or not first.local:
            return False
        # give module 1's server a moment to really start listening
        if not first.done and time.time() - first.local_since < 15 and not listening(first.local):
            return False
        first.chained, self.local = True, first.local
        old = self.sessions.pop(NAMES[1], None)
        if old:
            old.stop()
        return self.start(1, self.local)

    def stop_all(self):
        for s in self.sessions.values():
            s.stop()
        self.sessions.clear()
        self.local = None

    def show(self, index):
        """Show a module screen until the user leaves it."""
        session = self.sessions[NAMES[index]]
        term = self.term

        def redraw():
            size = shutil.get_terminal_size()
            session.resize(size.columns, size.lines - 3)
            with session.lock:
                emit(RESET + "\x1b[r\x1b[H\x1b[2J\x1b[1;%dr\x1b[H" % max(size.lines - 3, 2))
                emit(bytes(session.buffer[-65536:]))
                session.attached = True
            return size

        size = redraw()
        told, drawn = False, None
        line = ""
        try:
            while True:
                data = term.read(0.05)
                if index == 0 and self.advance():
                    return "chain"
                if shutil.get_terminal_size() != size:  # zoom in / zoom out
                    size, drawn = redraw(), None
                if session.done and not told:
                    session.thread.join()
                    told, drawn = True, None
                    emit("\r\n" + paint(208, "[finished, code %s] Press Enter" % session.code))
                state = (session.changed, session.public, self.local or session.local)
                if state != drawn and (time.time() - session.changed > 0.1 or drawn is None):
                    drawn = state
                    session.footer(self.local or session.local)
                if b"\x03" in data:
                    return "interrupt"
                if b"\x0f" in data:
                    return "finished" if told else "menu"
                if told:
                    if b"\r" in data:
                        return "finished"
                    continue
                if data and not WIN:
                    session.send(data)
                elif data:
                    for c in data.decode("utf-8", "replace"):
                        if c == "\r":
                            emit("\r\n")
                            session.send((line + "\n").encode("utf-8"))
                            line = ""
                        elif c in "\b\x7f":
                            if line:
                                line = line[:-1]
                                emit("\b \b")
                        elif c.isprintable():
                            line += c
                            emit(c)
        finally:
            with session.lock:
                session.attached = False
            emit(RESET + "\x1b[r\x1b[?1049h")

    def open(self, index):
        """Run module `index`, follow the chain, handle Ctrl+C."""
        while True:
            if NAMES[index] not in self.sessions:
                value = None
                if index == 0:
                    source = choose_template(self.term)
                    if source is None:
                        return
                    value = str(source)
                else:
                    value = self.local
                if not self.start(index, value):
                    return
            result = self.show(index)
            if result == "chain":
                index = 1
            elif result == "interrupt":
                again = confirm(self.term)
                self.stop_all()
                if not again:
                    return
                index = 0
            else:
                if result == "finished":
                    self.sessions.pop(NAMES[index], None)
                return

    def labels(self):
        out = []
        for n in NAMES:
            s = self.sessions.get(n)
            state = "" if not s else "   ✔ done" if s.done else "   ● running"
            out.append(n + state)
        return out + ["Datasets", "Exit"]

def tidy_datasets():
    """Move records of earlier versions (dated names, or holding screen text) out of the list."""
    for f in DATASETS.glob("*.json"):
        old = re.fullmatch(r".+-\d{8}-\d{6}(-\d+)?\.json", f.name)
        if not old and f.name.endswith("_data.json"):
            try:
                value = json.loads(f.read_text(encoding="utf-8"))
                old = isinstance(value, dict) and {"module", "output"} <= value.keys()
            except (OSError, ValueError):
                pass
        if old:
            (DATASETS / "old").mkdir(exist_ok=True)
            os.replace(f, DATASETS / "old" / f.name)

def boot():
    if not sys.stdin.isatty():
        print("iqchain needs a terminal")
        return 1
    TEMPLATE.mkdir(parents=True, exist_ok=True)
    DATASETS.mkdir(parents=True, exist_ok=True)
    tidy_datasets()
    pos = 0
    with Term() as term:
        app = App(term)
        try:
            while True:
                choice = pick(term, "MAIN MENU", app.labels, pos, hook=app.advance)
                running = any(not s.done for s in app.sessions.values())
                if choice == -1 and running:  # Ctrl+C in the menu
                    again = confirm(term)
                    app.stop_all()
                    if again:
                        app.open(0)
                    continue
                if choice is None or choice < 0 or choice == len(NAMES) + 1:
                    if running:
                        answer = pick(term, "MODULES ARE RUNNING", lambda: ["Stay", "Stop all and exit"])
                        if answer != 1:
                            continue
                    return 0
                pos = choice
                if choice == len(NAMES):
                    datasets(term, app.advance)
                else:
                    app.open(choice)
        finally:
            app.stop_all()

# ---------- command line ----------
def functions(name):
    f = MODS / FILES[name]
    try:
        tree = ast.parse(f.read_bytes())
        return [n.name for n in tree.body if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")]
    except (OSError, SyntaxError, ValueError):
        return []

HELP = """IQCHAIN - Module Launcher
  iqchain              boot menu
  iqchain <name>       run module
  iqchain list         show modules
  iqchain --help       help
  iqchain --uninstall  remove"""

def uninstall(yes):
    app = BASE.parent
    note = app / "command.txt"
    if app.name != "iqchain" or not note.is_file():
        return 1
    cmd = Path(note.read_text(encoding="utf-8-sig").strip())
    if not yes:
        try:
            if input("Remove iqchain (template and datasets too)? (y/N): ").strip().lower() != "y":
                return 0
        except (EOFError, KeyboardInterrupt):
            return 0
    try:
        if WIN:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_ALL_ACCESS) as k:
                value, kind = winreg.QueryValueEx(k, "Path")
                kept = [x for x in value.split(";") if x and Path(x) != cmd.parent]
                winreg.SetValueEx(k, "Path", 0, kind, ";".join(kept))
            subprocess.Popen('cmd /c ping 127.0.0.1 -n 3 >nul & rmdir /s /q "%s"' % app,
                             creationflags=0x08000000, cwd=str(app.parent))
            return 0
        if cmd.name == "iqchain" and cmd.is_file():
            cmd.unlink()
        shutil.rmtree(app)
    except OSError:
        return 1
    return 0

def main(a):
    if a and a[0] in ("--help", "-h"):
        print(HELP)
        return 0
    if a and a[0] == "--uninstall":
        return uninstall("-y" in a[1:])
    if a and a[0] == "list":
        for n in NAMES:
            print(n + ": " + (", ".join(functions(n)) or "(no introspection)"))
        return 0
    if a and a[0] in NAMES:
        return subprocess.call(command(a[0]) + a[1:], cwd=str(MODS), env=environment())
    if not a:
        return boot()
    print(HELP)
    return 2

if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "_tty":
        import fcntl, termios
        try:
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        except OSError:
            pass
        os.execvp(sys.argv[2], sys.argv[2:])
    sys.exit(main(sys.argv[1:]))
