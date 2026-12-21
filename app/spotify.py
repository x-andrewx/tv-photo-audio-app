"""TV photo audio app - Spotify Connect receiver.

Started by server.py in the same container (tv-photo-audio-app). The container uses the
NAS network (host mode), so phones on the home network find the speaker.
librespot makes the NAS appear in the Spotify app as a speaker (name from the settings).
Its sound goes through ffmpeg to an MP3 stream that the TV page plays next to the photos:
    http://NAS:8092/stream.mp3     the sound (silence when nothing plays)
    http://NAS:8092/now            what is playing (JSON)
librespot is unofficial software; Spotify Premium is needed.
"""
import json
import os
import queue
import shutil
import subprocess
import tarfile
import io
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

DATA_DIR = os.environ.get("DATA_DIR", "/data")
PORT = int(os.environ.get("SPOTIFY_PORT", "8092"))   # not PORT: that one belongs to server.py
SPOT_DIR = os.path.join(DATA_DIR, "spotify")
LIBRESPOT_CACHE = os.path.join(SPOT_DIR, "bin", "librespot")   # kept in /data, survives Recreate
LIBRESPOT = "/usr/local/bin/librespot"                         # copy inside the container, run from here
NOW_FILE = os.environ.get("NOW_FILE", "/tmp/spotify-now.json")
EVENT_SCRIPT = "/tmp/spotify-event.sh"
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
# librespot v0.8.0 built for amd64 by the raspotify project (released 2026-10-22)
LIBRESPOT_DEB = ("https://github.com/dtcooper/raspotify/releases/download/0.48.4/"
                 "raspotify_0.48.4.librespot.v0.8.0-99b6088_amd64.deb")

RATE, CHANNELS, SAMPLE_BYTES = 44100, 2, 2
BYTES_PER_SEC = RATE * CHANNELS * SAMPLE_BYTES
TICK = 0.05                                  # mix 50 ms at a time
TICK_BYTES = int(BYTES_PER_SEC * TICK) // 4 * 4

clients = []                                 # one queue of MP3 chunks per listening TV
clients_lock = threading.Lock()
pcm = queue.Queue(maxsize=10)                # ~0.5 s of music waiting; keeps pause responsive
state = {"librespot": None, "name": None}


def log(msg):
    print(msg, flush=True)


# ---------- tools ----------

def ensure_tools():
    if not shutil.which("ffmpeg"):
        log("installing ffmpeg (first start, takes a minute)...")
        subprocess.run(["apt-get", "update", "-qq"], check=True)
        subprocess.run(["apt-get", "install", "-y", "-qq", "--no-install-recommends", "ffmpeg"], check=True)
    if not os.path.exists(LIBRESPOT_CACHE):
        log("downloading librespot from %s" % LIBRESPOT_DEB)
        os.makedirs(os.path.dirname(LIBRESPOT_CACHE), exist_ok=True)
        req = urllib.request.Request(LIBRESPOT_DEB, headers={"User-Agent": "tv-photo-audio-app"})
        with urllib.request.urlopen(req, timeout=120) as r, open("/tmp/raspotify.deb", "wb") as f:
            shutil.copyfileobj(r, f)
        # Take only usr/bin/librespot out of the package. Not "dpkg-deb -x": on QNAP its tar
        # fails to set folder permissions ("Cannot change mode ... Bad address").
        tar_bytes = subprocess.run(["dpkg-deb", "--fsys-tarfile", "/tmp/raspotify.deb"],
                                   check=True, capture_output=True).stdout
        with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tar:
            member = next(m for m in tar.getmembers() if m.name.lstrip("./") == "usr/bin/librespot")
            data = tar.extractfile(member).read()
        with open(LIBRESPOT_CACHE + ".tmp", "wb") as f:
            f.write(data)
        os.replace(LIBRESPOT_CACHE + ".tmp", LIBRESPOT_CACHE)
        os.remove("/tmp/raspotify.deb")
    shutil.copyfile(LIBRESPOT_CACHE, LIBRESPOT)
    os.chmod(LIBRESPOT, 0o755)
    out = subprocess.run([LIBRESPOT, "--version"], capture_output=True, text=True)
    log("librespot ready: %s" % (out.stdout or out.stderr).strip())


def running(pid_file):
    try:
        with open(pid_file) as f:
            os.kill(int(f.read().strip()), 0)
        return True
    except (OSError, ValueError):
        return False


def start_avahi():
    """librespot from raspotify announces the speaker only through Avahi (it has no built-in
    libmdns), so the container runs its own Avahi. QNAP's own Bonjour keeps working."""
    if not shutil.which("avahi-daemon"):
        log("installing avahi-daemon for announcing the speaker on the home network...")
        subprocess.run(["apt-get", "update", "-qq"], check=True)
        subprocess.run(["apt-get", "install", "-y", "-qq", "--no-install-recommends",
                        "avahi-daemon", "dbus"], check=True)
    with open("/etc/avahi/avahi-daemon.conf", "w") as f:
        # announce only the Spotify speaker, not the NAS itself (QNAP already does that)
        f.write("[server]\nuse-ipv6=no\nenable-dbus=yes\ndisallow-other-stacks=no\n"
                "[publish]\npublish-workstation=no\npublish-hinfo=no\n")
    if running("/run/avahi-daemon/pid"):
        log("Avahi already running")
        return
    os.makedirs("/run/dbus", exist_ok=True)
    for pid in ("/run/dbus/pid", "/run/avahi-daemon/pid"):
        if os.path.exists(pid):
            os.remove(pid)   # left over from a previous run
    subprocess.Popen(["dbus-daemon", "--system", "--nofork"])
    time.sleep(2)
    subprocess.Popen(["avahi-daemon", "--no-chroot", "--no-drop-root", "--no-rlimits"])
    time.sleep(3)


def write_event_script():
    """librespot runs this on every player event; it records what is playing."""
    with open(EVENT_SCRIPT, "w") as f:
        f.write("#!/bin/sh\nexec %s %s --event\n" % (sys.executable, os.path.abspath(__file__)))
    os.chmod(EVENT_SCRIPT, 0o755)


def handle_event():
    """Called by librespot (through EVENT_SCRIPT) with details in environment variables."""
    try:
        with open(NOW_FILE) as f:
            now = json.load(f)
    except (OSError, ValueError):
        now = {}
    ev = os.environ.get("PLAYER_EVENT", "")
    if ev == "track_changed":
        covers = [c for c in os.environ.get("COVERS", "").split("\n") if c]
        now.update(name=os.environ.get("NAME", ""),
                   artists=", ".join(a for a in os.environ.get("ARTISTS", "").split("\n") if a),
                   album=os.environ.get("ALBUM", ""), cover=covers[0] if covers else "")
    elif ev in ("playing", "started"):
        now["state"] = "playing"
    elif ev in ("paused",):
        now["state"] = "paused"
    elif ev in ("stopped", "session_disconnected", "end_of_track"):
        now["state"] = "stopped" if ev != "end_of_track" else now.get("state", "playing")
    elif ev == "session_connected":
        now["user"] = os.environ.get("USER_NAME", "")
    now["event"], now["time"] = ev, time.time()
    with open(NOW_FILE + ".tmp", "w") as f:
        json.dump(now, f)
    os.replace(NOW_FILE + ".tmp", NOW_FILE)


# ---------- audio chain: librespot -> mixer (adds silence) -> ffmpeg -> listeners ----------

def speaker_name():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return (json.load(f).get("spotify_name") or "TV Photos").strip()
    except (OSError, ValueError):
        return "TV Photos"


def run_librespot():
    """Keep librespot running; restart it when the speaker name changes in the settings."""
    while True:
        name = speaker_name()
        state["name"] = name
        cmd = [LIBRESPOT, "--name", name, "--device-type", "speaker", "--backend", "pipe",
               "--format", "S16", "--bitrate", "320", "--initial-volume", "80",
               "--cache", SPOT_DIR, "--disable-audio-cache", "--onevent", EVENT_SCRIPT]
        log("starting Spotify speaker \"%s\"" % name)
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=sys.stderr, bufsize=0)
        state["librespot"] = proc
        reader = threading.Thread(target=read_pcm, args=(proc,), daemon=True)
        reader.start()
        while proc.poll() is None:
            time.sleep(5)
            if speaker_name() != name:
                log("speaker name changed, restarting librespot")
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
        log("librespot stopped (code %s), restarting in 5 s" % proc.returncode)
        time.sleep(5)


def read_pcm(proc):
    while True:
        chunk = proc.stdout.read(TICK_BYTES)
        if not chunk:
            return
        pcm.put(chunk)   # blocks when full, which holds librespot back to real time


def run_mixer(ffmpeg):
    """Feed ffmpeg exactly real time: music when there is some, silence otherwise."""
    silence = bytes(TICK_BYTES)
    nxt = time.monotonic()
    leftover = b""
    while True:
        buf = leftover
        while len(buf) < TICK_BYTES:
            try:
                buf += pcm.get_nowait()
            except queue.Empty:
                break
        if len(buf) >= TICK_BYTES:
            out, leftover = buf[:TICK_BYTES], buf[TICK_BYTES:]
        else:
            out, leftover = buf + silence[len(buf):], b""
        with clients_lock:
            listening = bool(clients)
        if listening:
            try:
                ffmpeg.stdin.write(out)
            except (BrokenPipeError, OSError):
                return
        nxt += TICK
        delay = nxt - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        elif delay < -1:
            nxt = time.monotonic()   # fell behind (NAS busy): do not try to catch up


def run_ffmpeg():
    while True:
        ff = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "s16le", "-ar", str(RATE),
             "-ac", str(CHANNELS), "-i", "pipe:0", "-f", "mp3", "-b:a", "192k", "-flush_packets", "1", "pipe:1"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        threading.Thread(target=run_mixer, args=(ff,), daemon=True).start()
        while True:
            chunk = ff.stdout.read(4096)
            if not chunk:
                break
            with clients_lock:
                for q in clients:
                    try:
                        q.put_nowait(chunk)
                    except queue.Full:
                        pass   # this TV is too slow: skip, it resyncs on the next MP3 frame
        log("ffmpeg stopped, restarting")
        time.sleep(2)


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "tv-photo-audio-app-spotify"

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/now":
            try:
                with open(NOW_FILE) as f:
                    now = json.load(f)
            except (OSError, ValueError):
                now = {}
            proc = state["librespot"]
            now.update(speaker=state["name"], running=bool(proc and proc.poll() is None))
            body = json.dumps(now, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")   # the TV page lives on port 8090
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/stream.mp3":
            q = queue.Queue(maxsize=200)
            with clients_lock:
                clients.append(q)
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                while True:
                    self.wfile.write(q.get(timeout=30))
            except Exception:
                pass
            finally:
                with clients_lock:
                    if q in clients:
                        clients.remove(q)
            return
        self.send_response(404)
        self.end_headers()


def main():
    if "--event" in sys.argv:
        handle_event()
        return
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    os.makedirs(SPOT_DIR, exist_ok=True)
    if os.environ.get("SPOTIFY_TEST") == "1":
        state["name"] = speaker_name()   # local test without librespot and ffmpeg
    else:
        ensure_tools()
        start_avahi()
        write_event_script()
        threading.Thread(target=run_ffmpeg, daemon=True).start()
        threading.Thread(target=run_librespot, daemon=True).start()
    log("Spotify stream on port %d" % PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
