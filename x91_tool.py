#!/usr/bin/env python3
"""
x91_tool.py — émettre des commandes au CHC X91+ (câble ou Bluetooth SPP) et lire les réponses.

Basé sur la reconstitution de SurvPC (voir huace_x91.py / huace_trimble.py).
NON TESTÉ sur un récepteur réel. Commandes de LECTURE seules par défaut.

Exemples :
  python x91_tool.py ports                              # liste les ports série (USB, Bluetooth)
  python x91_tool.py --port COM5 scan                   # câble : essaie 9600…115200 bauds avec 'SD'
  python x91_tool.py --port COM8 --bt listen            # écoute passive 10 s, décode ce qui arrive
  python x91_tool.py --port COM8 --bt heartbeat         # CHC  'SD'
  python x91_tool.py --port COM8 --bt model_info        # CHC  'SI'  (texte : modèle, module BT, réseau…)
  python x91_tool.py --port COM8 --bt ping              # Trimble 0x4B dans RZ
  python x91_tool.py --port COM8 --bt info              # Trimble 0x07 dans RZ
  python x91_tool.py --port COM8 --bt --direct ping     # envoie d'abord 'ST 01' (mode direct)
  python x91_tool.py --port COM8 --bt raw "24 24 53 44 38 00 2f 0d 0a"
Option --bt : liaison Bluetooth (octet de type 0x38) ; sans elle : câble (0x18).
Option --baud : vitesse du port (câble ; sans effet en SPP Bluetooth). Défaut 115200.
Tout ce qui est envoyé / reçu est affiché en hexadécimal.
"""
import argparse, sys, os, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import huace_x91 as H
import huace_trimble as T

def hx(b): return " ".join("%02x" % x for x in b)

def decode_si(blob):
    """Interprétation PARTIELLE de la réponse 'SI' (déduite d'une capture réelle, non documentée)."""
    import re
    m = re.search(rb"(\d{4}) (\d+) (\d{4}-\d\d-\d\d)", blob)
    if m: print("  >> code modèle=%s  n° de série=%s  date=%s" % tuple(x.decode() for x in m.groups()))
    words = [w.decode() for w in re.findall(rb"[\x20-\x7e]{3,}", blob)]
    print("  >> chaînes ASCII trouvées :", words)

class Stream:
    """Reconstitue le flux de la carte à partir des trames CHC 'RG' et en extrait paquets Trimble / NMEA."""
    def __init__(self): self.buf = b""
    def feed(self, data):
        self.buf += data
        out = []
        while self.buf:
            if self.buf[0] == 0x02:                       # paquet Trimble
                try: r = T.dcol_parse(self.buf)
                except ValueError: self.buf = self.buf[1:]; out.append(("bad-dcol", b"")); continue
                if not r: break
                st, ty, d, self.buf = r; out.append(("trimble", (st, ty, d)))
            elif self.buf[0] == 0x24:                     # NMEA
                e = self.buf.find(b"\n")
                if e < 0: break
                out.append(("nmea", self.buf[:e + 1].decode("latin1").strip())); self.buf = self.buf[e + 1:]
            else:
                self.buf = self.buf[1:]
        return out

class Link:
    def __init__(self, ser, mode):
        self.ser, self.mode, self.rx, self.stream = ser, mode, b"", Stream()
    def write(self, b):
        print("  -> %s" % hx(b)); self.ser.write(b)
    def frames(self, duration, live=False):
        """Lit des trames CHC pendant `duration` s (live=True : affiche au fur et à mesure)."""
        end, res = time.time() + duration, []
        try:
            while time.time() < end:
                self.rx += self.ser.read(256)
                while True:
                    try:
                        r = H.parse(self.rx)
                    except ValueError as e:
                        print("  !! %s -> resynchronisation" % e)
                        i = self.rx.find(b"$$", 2)
                        self.rx = self.rx[i:] if i > 0 else b""
                        continue
                    if not r:
                        break
                    cmd, ty, data, self.rx = r
                    res.append((cmd, ty, data))
                    if live:
                        self.show([(cmd, ty, data)])
        except KeyboardInterrupt:
            print("  (interrompu)")
        return res
    def show(self, frames):
        for cmd, ty, data in frames:
            print("  <- $$%s type=%02x len=%d data=%s" % (cmd, ty, len(data), hx(data)))
            if cmd == "RG":
                for kind, v in self.stream.feed(data):
                    if kind == "trimble": print("       Trimble: statut=%02x type=0x%02x data=%s" % (v[0], v[1], hx(v[2])))
                    elif kind == "nmea":  print("       NMEA   : %s" % v)
                    else: print("       paquet Trimble invalide")
            elif cmd in ("SI",) and data:
                print("       texte  : %r" % data.decode("latin1"))
        if not frames: print("  <- (aucune réponse)")
    def chc(self, cmd, data=b"", wait=1.5):
        self.write(H.frame(cmd, data, self.mode)); fr = self.frames(wait); self.show(fr)
        if cmd == "SI": decode_si(b"".join(d for c, t, d in fr if c == "SI"))
    def trimble(self, pkt, wait=2.0):
        for f in T.to_rz(pkt, self.mode):
            self.write(f)
        self.show(self.frames(wait))

def main():
    ap = argparse.ArgumentParser(description="Dialogue avec le CHC X91+ (voir en-tête du fichier)")
    ap.add_argument("action", choices=["ports", "scan", "listen", "heartbeat", "model_info", "stop_oem", "ping", "info", "raw"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--port"); ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--bt", action="store_true"); ap.add_argument("--direct", action="store_true",
                    help="envoie 'ST 01' avant (mode direct) ; défaut : non")
    ap.add_argument("--wait", type=float, default=0, help="durée d'écoute en s")
    ap.add_argument("--stop", action="store_true", help="envoie d'abord 'RG 00' (arrête le flux de la carte), comme HuacePing")
    a = ap.parse_args()
    import serial
    if a.action == "ports":
        from serial.tools import list_ports
        found = list(list_ports.comports())
        for p in sorted(found): print("%-10s %s | %s | VID:PID=%s" % (p.device, p.description, p.manufacturer or "?", ("%04x:%04x" % (p.vid, p.pid)) if p.vid else "?"))
        if not found: print("Aucun port série détecté.")
        return
    if not a.port: ap.error("--port est requis (voir l'action 'ports')")
    if a.action == "scan":              # câble : teste plusieurs vitesses avec 'SD' (lecture seule)
        for baud in (9600, 19200, 38400, 57600, 115200):
            print("== %d bauds" % baud)
            with serial.Serial(a.port, baud, timeout=0.2) as s2:
                Lk = Link(s2, H.MODE_CABLE); Lk.chc("SD", wait=1.0)
        return
    ser = serial.Serial(a.port, a.baud, timeout=0.2)
    L = Link(ser, H.MODE_BT if a.bt else H.MODE_CABLE)
    if a.stop: L.chc("RG", b"\x00")
    if a.direct: L.chc("ST", b"\x01")
    if a.action == "listen":
        print("écoute %ds (Ctrl+C pour arrêter)…" % (a.wait or 10)); L.frames(a.wait or 10, live=True)
    elif a.action == "heartbeat":  L.chc("SD", wait=a.wait or 1.5)
    elif a.action == "model_info": L.chc("SI", wait=a.wait or 2)
    elif a.action == "stop_oem":   L.chc("RG", b"\x00", wait=a.wait or 1.5)
    elif a.action == "ping":       L.trimble(T.ping(), a.wait or 4)
    elif a.action == "info":       L.trimble(T.model_info(), a.wait or 4)
    elif a.action == "raw":
        L.write(bytes.fromhex(a.arg)); L.show(L.frames(a.wait or 2))

if __name__ == "__main__":
    main()
