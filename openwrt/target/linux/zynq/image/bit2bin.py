#!/usr/bin/env python3
# bit2bin.py IN.bit OUT.bin: strip the Xilinx .bit header and write the raw
# configuration data (what Vivado writes with write_bitstream -bin_file).
# U-Boot "fpga loadmk" passes the image data straight to the Zynq driver,
# which accepts only raw data that starts with the dummy/sync words.
import struct
import sys


def bit_payload(data):
    # Header: 2-byte length + field, 2-byte length + "a", then fields
    # 'a'..'d' (design, part, date, time) with 2-byte lengths and field 'e'
    # with a 4-byte length followed by the configuration data.
    (n,) = struct.unpack_from(">H", data, 0)
    pos = 2 + n
    (n,) = struct.unpack_from(">H", data, pos)
    pos += 2
    if n != 1 or data[pos:pos + 1] != b"a":
        raise ValueError("not a .bit file")
    while pos < len(data):
        key = data[pos:pos + 1]
        pos += 1
        if key == b"e":
            (size,) = struct.unpack_from(">I", data, pos)
            pos += 4
            if pos + size > len(data):
                raise ValueError("truncated .bit file")
            return data[pos:pos + size]
        if key not in (b"a", b"b", b"c", b"d"):
            raise ValueError("unknown .bit field %r" % key)
        (n,) = struct.unpack_from(">H", data, pos)
        pos += 2 + n
    raise ValueError("no data field in the .bit file")


def main():
    if len(sys.argv) != 3:
        sys.exit("usage: bit2bin.py IN.bit OUT.bin")
    with open(sys.argv[1], "rb") as f:
        payload = bit_payload(f.read())
    with open(sys.argv[2], "wb") as f:
        f.write(payload)


if __name__ == "__main__":
    main()
