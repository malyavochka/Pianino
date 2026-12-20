"""
MIDI -> E2 text converter for "Pianino MaLyAvOchKa".

Output format (plain text, sorted by start time):
    start_ms,note,velocity,duration_ms;start_ms,note,velocity,duration_ms;...

- start_ms    : when the key goes down (tempo changes are handled)
- note        : MIDI note number (21..108 = piano keys)
- velocity    : 1..127
- duration_ms : how long the key is held (note_on -> note_off)
Chords are simply several rows with the same (or very close) start_ms.

Usage:
    /?file=Tokyo.mid              -> file from ./midi/ folder
    /?url=https://site/song.mid   -> download .mid by link and convert
Optional params:
    pedal=1   extend notes while sustain pedal (CC64) is held
    min=60    minimum duration in ms (default 60)
    tmax=0    cut the song after N seconds (0 = full)
"""
import io
import os
import requests
import mido
from flask import Flask, request, Response

app = Flask(__name__)
MIDI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "midi")
MAX_BYTES = 5 * 1024 * 1024


def midi_to_rows(data: bytes, use_pedal=False, min_dur=60, tmax=0):
    mid = mido.MidiFile(file=io.BytesIO(data))

    t = 0.0  # seconds, mido already applies tempo changes
    active = {}      # (channel, note) -> [start_ms, velocity]
    rows = []        # [start, note, vel, dur]
    pedal = {}       # channel -> bool
    held_by_pedal = {}  # channel -> list of row indexes waiting for pedal release

    def close(key, end_ms):
        start, vel = active.pop(key)
        rows.append([start, key[1], vel, max(min_dur, end_ms - start)])
        return len(rows) - 1

    for msg in mid:  # iterating a MidiFile yields merged tracks with delta in seconds
        t += msg.time
        ms = int(round(t * 1000))
        if tmax and t > tmax:
            break
        if msg.type == "note_on" and msg.velocity > 0:
            key = (msg.channel, msg.note)
            if key in active:  # retrigger -> close the previous one
                close(key, ms)
            if msg.channel == 9:  # drums, skip
                continue
            active[key] = [ms, msg.velocity]
        elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
            key = (msg.channel, msg.note)
            if key in active:
                idx = close(key, ms)
                if use_pedal and pedal.get(msg.channel):
                    held_by_pedal.setdefault(msg.channel, []).append(idx)
        elif msg.type == "control_change" and msg.control == 64 and use_pedal:
            down = msg.value >= 64
            pedal[msg.channel] = down
            if not down:
                for idx in held_by_pedal.pop(msg.channel, []):
                    r = rows[idx]
                    r[3] = max(r[3], ms - r[0])

    end_ms = int(round(t * 1000))
    for key in list(active):  # notes that never got note_off
        close(key, end_ms)

    rows = [r for r in rows if 21 <= r[1] <= 108]
    rows.sort(key=lambda r: (r[0], r[1]))
    return rows


def rows_to_text(rows):
    return "".join(f"{s},{n},{v},{d};" for s, n, v, d in rows)


@app.route("/")
def convert():
    try:
        pedal = request.args.get("pedal") == "1"
        min_dur = int(request.args.get("min", 60))
        tmax = float(request.args.get("tmax", 0))

        if request.args.get("file"):
            name = os.path.basename(request.args["file"])  # no path traversal
            with open(os.path.join(MIDI_DIR, name), "rb") as f:
                data = f.read()
        elif request.args.get("url"):
            r = requests.get(request.args["url"], timeout=15, stream=True)
            r.raise_for_status()
            data = r.raw.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                return Response("file too big", status=413)
        else:
            return Response("use ?file=name.mid or ?url=link", status=400)

        text = rows_to_text(midi_to_rows(data, pedal, min_dur, tmax))
        return Response(text, mimetype="text/plain")
    except FileNotFoundError:
        return Response("file not found", status=404)
    except Exception as e:
        return Response(f"error: {e}", status=500)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
