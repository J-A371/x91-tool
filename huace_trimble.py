#!/usr/bin/env python3
"""
Couche « carte Trimble » du X91+ (classe HuaceTrimbleX91P -> HuaceTrimble -> TrimbleGPSMS),
reconstituée depuis SurvPC (DriverLibs_PC.dll). STATUT : lecture de code, NON TESTÉ sur matériel.

Empilement observé :
   paquet Trimble (DCOL)  ->  découpé en blocs de 55 octets  ->  trames CHC 'RZ' (huace_x91.py)
   Huace_TrimbleGPSProtocol::Send  =  TrimbleGPSProtocol::MakeSendMessage + HuaceCommonProtocol::Send

Paquet DCOL (MakeSendMessage, 0x10227e10) :
   02 | STATUT(00) | TYPE | LEN | DATA[LEN] | SOMME | 03
   SOMME = (STATUT + TYPE + LEN + somme(DATA)) mod 256

Commandes lues dans le code :
   TrimbleGPSMS::Ping / GetHeartbeat   -> Get_4B_RETOPT : TYPE 0x4B, sans données
   TrimbleGPSMS::GetModelInfo          -> TYPE 0x07, sans données
   SendAppFileCommandx64               -> TYPE 0x64 (enveloppe APPFILE, voir appfile())
   enregistrement de sortie (MakeOutputCommand) : 07 08 TYPE_MSG PORT 00? ... voir output_record()
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from huace_x91 import frame, MAX_CHUNK, MODE_BT, MODE_CABLE, DEV_MAIN

STX, ETX = 0x02, 0x03

def dcol(ptype: int, data: bytes = b"", status: int = 0) -> bytes:
    assert len(data) < 256
    body = bytes([status, ptype, len(data)]) + data
    return bytes([STX]) + body + bytes([sum(body) & 0xFF, ETX])

def dcol_parse(buf: bytes):
    """-> (status, type, data, reste) ou None si incomplet ; ValueError si somme fausse."""
    i = buf.find(bytes([STX]))
    if i < 0 or len(buf) - i < 6:
        return None
    n = buf[i + 3]
    end = i + n + 6
    if len(buf) < end:
        return None
    if sum(buf[i + 1:i + 4 + n]) & 0xFF != buf[i + 4 + n] or buf[end - 1] != ETX:
        raise ValueError("paquet DCOL invalide")
    return buf[i + 1], buf[i + 2], buf[i + 4:i + 4 + n], buf[end:]

def to_rz(packet: bytes, mode=MODE_BT, dev=DEV_MAIN):
    """HuaceCommonProtocol::Send : blocs de 55 octets dans des trames RZ."""
    return [frame("RZ", packet[i:i + MAX_CHUNK], mode, dev) for i in range(0, len(packet), MAX_CHUNK)]

# --- paquets observés -----------------------------------------------------------------
def ping():        return dcol(0x4B)          # Get_4B_RETOPT (sert de ping et de heartbeat)
def model_info():  return dcol(0x07)          # TrimbleGPSMS::GetModelInfo

def appfile(records: bytes, board_byte=8, count=0) -> bytes:
    """
    SendAppFileCommandx64 (sub_101ca3d0) : TYPE 0x64, données =
        00 00 00 03 | board | 01 | count | records...
    board = octet [this+0x3c38] (X91P le fixe à 8) ; 'count' = paramètre passé au constructeur
    de l'enveloppe (rôle exact non établi). Les enregistrements sont concaténés tels quels.
    """
    return dcol(0x64, bytes([0, 0, 0, 3, board_byte, 1, count]) + records)

def output_record(msg_type: int, port: int, rate: int, flag: int = 0) -> bytes:
    """MakeOutputCommand : 07 08 | type | port | rate | 00 | flag | 00 00 00   (10 octets)"""
    return bytes([0x07, 0x08, msg_type, port, rate, 0x00, flag, 0, 0, 0])

def selftest():
    assert ping()       == bytes.fromhex("02 00 4b 00 4b 03")
    assert model_info() == bytes.fromhex("02 00 07 00 07 03")
    assert dcol_parse(ping() + b"x")[:3] == (0, 0x4B, b"")
    assert dcol_parse(dcol(0x64, b"\x01\x02\x03"))[2] == b"\x01\x02\x03"
    assert len(output_record(1, 2, 3)) == 10
    assert len(to_rz(bytes(130))) == 3
    return True

if __name__ == "__main__":
    selftest()
    for mode, name in ((MODE_BT, "bluetooth"), (MODE_CABLE, "câble")):
        print("== %s" % name)
        for label, pkt in (("ping (0x4B)", ping()), ("info (0x07)", model_info())):
            print("  %-12s DCOL %-18s RZ %s" % (label, pkt.hex(" "), to_rz(pkt, mode)[0].hex(" ")))
