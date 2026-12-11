#!/usr/bin/env python3
"""
Protocole de contrôle CHC (« Huace ») du récepteur X91 / X91+, reconstitué par analyse
statique de SurvPC (DriverLibs_PC.dll : HuaceParent::SendCMD, MakeVSPacket,
ReceiveMatchingCMD, HuaceSetRoverMode, ...) et de SurvCE.exe 4.02 (ARM).

STATUT : reconstitué depuis le code de SurvPC. NON TESTÉ sur un récepteur réel.
Par défaut ce script n'envoie RIEN : il affiche les octets (dry-run).

Trame (identique câble et Bluetooth) :

    '$' '$' C1 C2 | TYPE | LEN | DATA[LEN] | XOR | 0D 0A
    XOR  = ou-exclusif de tous les octets de '$' à la fin des DATA
    LEN  <= 0x37 ; plusieurs blocs si les données sont plus longues
    TYPE = (mode << 4) | périphérique
           mode        : 3 = liaison Bluetooth, 1 = câble   (HuaceParent+0x2c, posé par HuacePing)
           périphérique: 8 = carte principale du récepteur, 0xB = modem GPRS

Le Bluetooth est un simple port série SPP (PIN 1234 d'après le manuel CHC).
"""
import argparse, sys, time

MAX_CHUNK = 0x37
DEV_MAIN, DEV_MODEM = 0x8, 0xB
MODE_CABLE, MODE_BT = 1, 3

def xor(b: bytes) -> int:
    c = 0
    for x in b:
        c ^= x
    return c

def frame(cmd: str, data: bytes = b"", mode=MODE_BT, dev=DEV_MAIN) -> bytes:
    assert len(cmd) == 2 and len(data) <= MAX_CHUNK
    body = b"$$" + cmd.encode() + bytes([(mode << 4) | dev, len(data)]) + data
    return body + bytes([xor(body)]) + b"\r\n"

def parse(buf: bytes):
    """-> (cmd, type, data, reste) ou None si incomplet. Lève ValueError si XOR faux."""
    i = buf.find(b"$$")
    if i < 0 or len(buf) - i < 6:
        return None
    n = buf[i + 5]
    if n > MAX_CHUNK:
        raise ValueError("LEN > 0x37")
    end = i + n + 9
    if len(buf) < end:
        return None
    if xor(buf[i:i + n + 6]) != buf[i + n + 6]:
        raise ValueError("XOR incorrect")
    return buf[i + 2:i + 4].decode("latin1"), buf[i + 4], buf[i + 6:i + 6 + n], buf[end:]

# --- Commandes observées dans HuaceParent (payload = octets exacts trouvés) -------------
# nom : (cmd, data, attend_ack, description)
def commands(mode, dev=DEV_MAIN):
    f = lambda c, d=b"": frame(c, d, mode, dev)
    return {
        # HuaceStopSendingFromOEM : RG + 00, attend une réponse RG (1er octet 0x81 testé)
        "stop_oem":      f("RG", b"\x00"),
        # SurvCE envoie RG + FF avant d'écrire vers la carte (préambule en dur)
        "open_oem":      f("RG", b"\xff"),
        # SetCHCNormalCommunication : ST + 00 (mode CHC normal) ; SetDirectCommunication : ST + 01
        "mode_chc":      f("ST", b"\x00"),
        "mode_direct":   f("ST", b"\x01"),
        # HuaceReset : RL + FF
        "reset":         f("RL", b"\xff"),
        # HuaceSetRoverMode / SetBaseMode : SJ + 2 octets (constantes .rdata 0x10286e58 / e5c)
        "rover":         f("SJ", b"\x60\x02"),
        "base":          f("SJ", b"\x60\x00"),
        # HuaceGetModelInfo : SI sans donnée ; la réponse est du texte (voir MODEL_STRINGS)
        "model_info":    f("SI"),
        # HuaceGetHeartbeat : SD sans donnée
        "heartbeat":     f("SD"),
        # HuacePowerOff : SG + 00 (envoyé sans attendre d'acquittement)
        "power_off":     f("SG", b"\x00"),
    }

def set_position_rate(hz: int, mode, dev=DEV_MAIN):
    """SW + [00, Hz]  (Hz parmi 1,2,5,10,20,25 d'après PosRateToHertz)"""
    return frame("SW", bytes([0x00, hz]), mode, dev)

def set_elevation_mask(deg: int, mode, dev=DEV_MAIN):
    """SW + [01, degrés]  (SurvPC reçoit des radians et multiplie par 180/pi)"""
    return frame("SW", bytes([0x01, deg]), mode, dev)

def vs_packet(code: int, data: bytes = b"") -> bytes:
    """MakeVSPacket : 40 | code | ~code | len | 00 | data | XOR  -> envoyé dans une trame 'VS' vers le modem (dev 0xB), réponse 'VI'."""
    body = bytes([0x40, code, (~code) & 0xFF, len(data), 0]) + data
    return body + bytes([xor(body)])

MODEL_STRINGS = [  # lignes de texte reconnues dans la réponse SI (HuaceGetModelInfo)
    "Generation III", "Generation II", "Stollman HCI Bluetooth", "Laird BTM411 Bluetooth",
    "Stollman SPP Bluetooth", "No Network Module", "Telit GL865/GE910/HE910/GL868/CE910/DE910",
    "Sierra Wireless Q26ELITE/Q2687", "SATEL TR-RADIO", "Huace TR-Radio", "Lifangsheng TR-RADIO"]

def selftest():
    # Préambules durs de SurvCE (type 0x38 = BT, 0x18 = câble), XOR D3 / F3
    assert frame("RG", b"\xff", MODE_BT)    == b"$$RG8\x01\xff\xd3\r\n"
    assert frame("RG", b"\xff", MODE_CABLE) == b"$$RG\x18\x01\xff\xf3\r\n"
    assert parse(frame("SJ", b"\x60\x02") + b"zz")[:3] == ("SJ", 0x38, b"\x60\x02")
    assert vs_packet(0x60)[:3] == b"\x40\x60\x9f"
    return True

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("command", nargs="?", choices=list(commands(MODE_BT)) + ["rate", "mask"])
    ap.add_argument("value", nargs="?", type=int)
    ap.add_argument("--bt", action="store_true", help="liaison Bluetooth (type 0x38) ; défaut : câble (0x18)")
    ap.add_argument("--port", help="ex. COM8 ou /dev/rfcomm0 : envoie réellement (pyserial)")
    ap.add_argument("--baud", type=int, default=115200)
    a = ap.parse_args()
    selftest()
    mode = MODE_BT if a.bt else MODE_CABLE
    if not a.command:
        for k, v in commands(mode).items():
            print("%-12s %s" % (k, v.hex(" ")))
        return
    if a.command == "rate":   data = set_position_rate(a.value, mode)
    elif a.command == "mask": data = set_elevation_mask(a.value, mode)
    else:                     data = commands(mode)[a.command]
    print("trame :", data.hex(" "))
    if not a.port:
        print("(dry-run : ajouter --port pour envoyer)"); return
    import serial
    with serial.Serial(a.port, a.baud, timeout=0.5) as s:
        s.write(data); time.sleep(0.5)
        rx = s.read(256); print("reçu  :", rx.hex(" "))
        try: print(parse(rx))
        except ValueError as e: print("réponse invalide :", e)

if __name__ == "__main__":
    main()
