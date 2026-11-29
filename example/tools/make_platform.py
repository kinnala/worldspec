"""Write a simple square platform as a Sponge v3 schematic (the format WorldEdit saves).

    python tools/make_platform.py OUT.schem [--size 9] [--block minecraft:smooth_stone] [--rim minecraft:polished_andesite]

The schematic's origin is its minimum corner, so a world's `at` is that corner's position.
"""

import argparse

import nbtlib
from nbtlib.tag import ByteArray, Compound, Int, IntArray, List, Short

DATA_VERSION = 3953  # Minecraft 1.21; WorldEdit upgrades older data versions when pasting


def varints(values):
    out = bytearray()
    for v in values:
        while True:
            b = v & 0x7F
            v >>= 7
            if v:
                out.append(b | 0x80)
            else:
                out.append(b)
                break
    return out


def platform(size, block, rim):
    palette = {block: 0, rim: 1}
    data = []
    for z in range(size):  # index = (y * length + z) * width + x, here y = 0
        for x in range(size):
            edge = x in (0, size - 1) or z in (0, size - 1)
            data.append(palette[rim] if edge else palette[block])
    blocks = Compound({
        "Palette": Compound({k: Int(v) for k, v in palette.items()}),
        "Data": ByteArray([b if b < 128 else b - 256 for b in varints(data)]),
        "BlockEntities": List[Compound]([]),
    })
    schem = Compound({
        "Version": Int(3),
        "DataVersion": Int(DATA_VERSION),
        "Width": Short(size),
        "Height": Short(1),
        "Length": Short(size),
        "Offset": IntArray([0, 0, 0]),
        "Blocks": blocks,
    })
    return nbtlib.File({"Schematic": schem}, gzipped=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("--size", type=int, default=9)
    p.add_argument("--block", default="minecraft:smooth_stone")
    p.add_argument("--rim", default="minecraft:polished_andesite")
    a = p.parse_args()
    platform(a.size, a.block, a.rim).save(a.out)
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
