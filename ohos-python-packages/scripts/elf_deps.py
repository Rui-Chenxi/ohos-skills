"""Minimal ELF dynamic-dependency reader (pure Python, no readelf/objdump needed).

On HarmonyOS there is no elfutils / binutils, so this parses the ELF program
headers and the PT_DYNAMIC segment directly to report DT_NEEDED / RPATH /
RUNPATH of a shared object.
"""

import struct
import sys

PT_LOAD, PT_DYNAMIC = 1, 2
DT_NULL, DT_NEEDED, DT_RPATH, DT_RUNPATH, DT_STRTAB, DT_SONAME = 0, 1, 15, 29, 5, 14


def read_dynamic(path):
    with open(path, "rb") as fh:
        data = fh.read()

    if data[:4] != b"\x7fELF":
        raise ValueError("not an ELF file")
    is64 = data[4] == 2
    little = data[5] == 1
    if not (is64 and little):
        raise ValueError("only 64-bit little-endian ELF supported")

    end = "<"
    e_phoff = struct.unpack_from(end + "Q", data, 0x20)[0]
    e_phentsize = struct.unpack_from(end + "H", data, 0x36)[0]
    e_phnum = struct.unpack_from(end + "H", data, 0x38)[0]

    loads, dyn_off = [], None
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        p_type = struct.unpack_from(end + "I", data, off)[0]
        p_offset, p_vaddr = struct.unpack_from(end + "QQ", data, off + 8)
        p_filesz = struct.unpack_from(end + "Q", data, off + 32)[0]
        if p_type == PT_LOAD:
            loads.append((p_vaddr, p_offset, p_filesz))
        elif p_type == PT_DYNAMIC:
            dyn_off = p_offset

    def vaddr_to_off(vaddr):
        for v, o, sz in loads:
            if v <= vaddr < v + sz:
                return o + (vaddr - v)
        return None

    if dyn_off is None:
        return {"needed": [], "rpath": [], "runpath": [], "soname": None}

    entries = []
    cursor = dyn_off
    while True:
        tag, val = struct.unpack_from(end + "QQ", data, cursor)
        cursor += 16
        if tag == DT_NULL:
            break
        entries.append((tag, val))

    strtab_vaddr = next((v for t, v in entries if t == DT_STRTAB), None)
    strtab = vaddr_to_off(strtab_vaddr) if strtab_vaddr else None

    def get_str(offset):
        if strtab is None:
            return ""
        end_idx = data.find(b"\x00", strtab + offset)
        return data[strtab + offset:end_idx].decode("utf-8", "replace")

    return {
        "needed": [get_str(v) for t, v in entries if t == DT_NEEDED],
        "rpath": [get_str(v) for t, v in entries if t == DT_RPATH],
        "runpath": [get_str(v) for t, v in entries if t == DT_RUNPATH],
        "soname": next((get_str(v) for t, v in entries if t == DT_SONAME), None),
    }


if __name__ == "__main__":
    for target in sys.argv[1:]:
        print(f"### {target}")
        try:
            info = read_dynamic(target)
        except Exception as exc:
            print(f"    解析失败: {type(exc).__name__}: {exc}")
            continue
        if info["soname"]:
            print(f"    SONAME   : {info['soname']}")
        if info["rpath"]:
            print(f"    RPATH    : {' : '.join(info['rpath'])}")
        if info["runpath"]:
            print(f"    RUNPATH  : {' : '.join(info['runpath'])}")
        print(f"    NEEDED   : {len(info['needed'])} 项")
        for n in info["needed"]:
            print(f"       - {n}")
