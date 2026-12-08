"""ECHONET Lite frame encoder/decoder."""

from __future__ import annotations

from dataclasses import dataclass, field

# ECHONET Lite constants
EHD1_ECHONET_LITE = 0x10
EHD2_FORMAT1 = 0x81

# EOJ constants
EOJ_CONTROLLER = b"\x05\xff\x01"
EOJ_SMART_METER = b"\x02\x88\x01"
EOJ_SMART_METER_PREFIX = b"\x02\x88"

# ESV (ECHONET Lite Service) codes
ESV_SETI = 0x60  # プロパティ値書き込み要求（応答不要）
ESV_SETC = 0x61  # プロパティ値書き込み要求（応答要）
ESV_GET = 0x62  # プロパティ値読み出し要求
ESV_INF_REQ = 0x63  # プロパティ値通知要求
ESV_SET_RES = 0x71  # プロパティ値書き込み応答
ESV_GET_RES = 0x72  # プロパティ値読み出し応答
ESV_INF = 0x73  # プロパティ値通知
ESV_INFC = 0x74  # プロパティ値通知（応答要）
ESV_SETI_SNA = 0x50
ESV_SETC_SNA = 0x51
ESV_GET_SNA = 0x52  # プロパティ値読み出し不可応答


@dataclass(frozen=True)
class EchonetProperty:
    """Single EPC/PDC/EDT property entry."""

    epc: int
    edt: bytes = b""

    @property
    def pdc(self) -> int:
        return len(self.edt)

    def to_bytes(self) -> bytes:
        return bytes([self.epc, self.pdc]) + self.edt


@dataclass
class EchonetFrame:
    """ECHONET Lite Format 1 frame."""

    tid: int
    seoj: bytes
    deoj: bytes
    esv: int
    properties: list[EchonetProperty] = field(default_factory=list)
    ehd1: int = EHD1_ECHONET_LITE
    ehd2: int = EHD2_FORMAT1

    def to_bytes(self) -> bytes:
        header = (
            bytes([self.ehd1, self.ehd2])
            + self.tid.to_bytes(2, "big")
            + self.seoj
            + self.deoj
            + bytes([self.esv, len(self.properties)])
        )
        body = b"".join(prop.to_bytes() for prop in self.properties)
        return header + body

    @classmethod
    def from_bytes(cls, raw: bytes | bytearray) -> EchonetFrame:
        data = bytes(raw)
        if len(data) < 12:
            raise ValueError(f"ECHONET Lite frame too short: {len(data)} bytes")
        ehd1, ehd2 = data[0], data[1]
        if ehd1 != EHD1_ECHONET_LITE or ehd2 != EHD2_FORMAT1:
            raise ValueError(f"Unsupported EHD: 0x{ehd1:02X}{ehd2:02X}")

        tid = int.from_bytes(data[2:4], "big")
        seoj = data[4:7]
        deoj = data[7:10]
        esv = data[10]
        opc = data[11]

        props: list[EchonetProperty] = []
        idx = 12
        for _ in range(opc):
            if idx + 2 > len(data):
                raise ValueError("Truncated ECHONET Lite property header")
            epc = data[idx]
            pdc = data[idx + 1]
            idx += 2
            if idx + pdc > len(data):
                raise ValueError(
                    f"Truncated ECHONET Lite EDT for EPC 0x{epc:02X}: expected {pdc} bytes"
                )
            edt = data[idx : idx + pdc]
            idx += pdc
            props.append(EchonetProperty(epc=epc, edt=edt))

        return cls(
            tid=tid,
            seoj=seoj,
            deoj=deoj,
            esv=esv,
            properties=props,
            ehd1=ehd1,
            ehd2=ehd2,
        )

    def get_property(self, epc: int) -> EchonetProperty | None:
        for prop in self.properties:
            if prop.epc == epc:
                return prop
        return None


def build_get_frame(
    tid: int,
    epcs: list[int],
    seoj: bytes = EOJ_CONTROLLER,
    deoj: bytes = EOJ_SMART_METER,
) -> EchonetFrame:
    """Build an ECHONET Lite Get (0x62) request frame."""
    return EchonetFrame(
        tid=tid & 0xFFFF,
        seoj=seoj,
        deoj=deoj,
        esv=ESV_GET,
        properties=[EchonetProperty(epc=epc, edt=b"") for epc in epcs],
    )


def build_setc_frame(
    tid: int,
    epc: int,
    edt: bytes,
    seoj: bytes = EOJ_CONTROLLER,
    deoj: bytes = EOJ_SMART_METER,
) -> EchonetFrame:
    """Build an ECHONET Lite SetC (0x61) request frame."""
    return EchonetFrame(
        tid=tid & 0xFFFF,
        seoj=seoj,
        deoj=deoj,
        esv=ESV_SETC,
        properties=[EchonetProperty(epc=epc, edt=edt)],
    )
