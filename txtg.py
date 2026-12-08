"""Reader/writer helpers for Tears of the Kingdom .txtg (TexToGo) textures.

Part of Textures2K Patcher by Trompt (AGPL-3.0-or-later).

Adapted from the author's single-threaded 2K conversion pipeline.  Only what
the patcher needs: read the header, export mip 0 to a DDS for texconv, and
validate a converted file before it is accepted.
"""

import os
import struct

import compression.zstd as zstd

# txtg format code -> (dxgi format, bytes per block, label)
FORMATS = {
    0x101: (None, 16, 'ASTC8x5'),
    0x102: (None, 16, 'ASTC8x8'),
    0x105: (None, 16, 'ASTC8x8sRGB'),
    0x109: (None, 16, 'ASTC4x4sRGB'),
    0x202: (71, 8, 'BC1'), 0x302: (71, 8, 'BC1'),
    0x203: (72, 8, 'BC1sRGB'), 0x303: (72, 8, 'BC1sRGB'), 0x305: (72, 8, 'BC1sRGB'),
    0x505: (78, 16, 'BC3sRGB'),
    0x602: (80, 8, 'BC4'), 0x605: (80, 8, 'BC4'), 0x606: (80, 8, 'BC4'),
    0x607: (80, 8, 'BC4'), 0x609: (80, 8, 'BC4'),
    0x702: (83, 16, 'BC5'), 0x703: (83, 16, 'BC5'), 0x705: (83, 16, 'BC5'),
    0x707: (83, 16, 'BC5'), 0x709: (83, 16, 'BC5'),
    0x901: (98, 16, 'BC7'),
    0xA0A: (28, 4, 'RGBA8'),
    0xB0B: (49, 4, 'RG8'),
    0xC0C: (61, 4, 'R8'),
}


class TxtgError(Exception):
    pass


class Txtg:
    def __init__(self, path, header_only=False):
        self.path = path
        self.file_size = os.path.getsize(path)
        with open(path, 'rb') as f:
            head = f.read(0x50)
            if len(head) < 0x50 or head[4:8] != b'6PK0':
                raise TxtgError('not a 6PK0 texture')
            self.header_size = struct.unpack_from('<H', head, 0)[0]
            self.version = struct.unpack_from('<H', head, 2)[0]
            self.w, self.h, self.layers = struct.unpack_from('<HHH', head, 8)
            self.mips = head[14]
            self.raw_fmt = struct.unpack_from('<H', head, 0x3C)[0]
            self.foot = struct.unpack_from('<I', head, 0x44)[0]
            self.bw = ((self.foot >> 4) & 0xF) + 1
            self.bh = (self.foot & 0xF) + 1
            dxgi, bpb, label = FORMATS.get(self.raw_fmt, (None, 0, 'raw_%04X' % self.raw_fmt))
            self.dxgi, self.bpb, self.label = dxgi, bpb, label
            n = self.layers * self.mips
            self.idx_off = self.header_size
            self.size_off = self.idx_off + n * 4
            self.data_off = self.size_off + n * 8
            if self.data_off > self.file_size:
                raise TxtgError('header/table larger than the file')
            # only the index/size tables are needed for planning
            f.seek(self.header_size)
            table = f.read(n * 12)
            if len(table) < n * 12:
                raise TxtgError('truncated index table')
            self.sizes = [struct.unpack_from('<I', table, n * 4 + i * 8)[0] for i in range(n)]
            self.index = [struct.unpack_from('<I', table, i * 4)[0] for i in range(n)]
            if header_only:
                self.raw = b''
            else:
                f.seek(0)
                self.raw = f.read()
        if not header_only and sum(self.sizes) + self.data_off != self.file_size:
            raise TxtgError('size table does not add up to the file size')

    @property
    def max_side(self):
        return max(self.w, self.h)

    def frame_offsets(self):
        o = self.data_off
        out = []
        for s in self.sizes:
            out.append(o)
            o += s
        return out

    def frame(self, i):
        o = self.frame_offsets()[i]
        return zstd.decompress(self.raw[o:o + self.sizes[i]])

    def geom(self, w, h):
        bw, bh, bpb = self.bw, self.bh, self.bpb
        Wb = max(1, (w + bw - 1) // bw)
        Hb = max(1, (h + bh - 1) // bh)
        RowBytes = Wb * bpb
        baseHb = max(1, (self.h + bh - 1) // bh)
        hh = baseHb + baseHb // 2
        BH = 16 if hh >= 128 else 8 if hh >= 64 else 4 if hh >= 32 else 2 if hh >= 16 else 1
        p2 = 1
        while p2 < max(1, (Hb + 7) // 8):
            p2 <<= 1
        BH = min(BH, max(1, min(p2, 16)))
        BlockRows = 8 * BH
        Gobs = (RowBytes + 63) // 64
        GobCol = 512 * BH
        BlockRowBytes = GobCol * Gobs
        return dict(Wb=Wb, Hb=Hb, RowBytes=RowBytes, BH=BH, BlockRows=BlockRows,
                    Gobs=Gobs, GobCol=GobCol, BlockRowBytes=BlockRowBytes,
                    Linear=RowBytes * Hb,
                    Gob=BlockRowBytes * ((Hb + BlockRows - 1) // BlockRows))


def transfer(src, dst, g, to_linear):
    Hb, RowBytes, BlockRows = g['Hb'], g['RowBytes'], g['BlockRows']
    GobCol, Gobs, BlockRowBytes = g['GobCol'], g['Gobs'], g['BlockRowBytes']
    for gobY in range(0, Hb, 8):
        grb = (gobY // BlockRows) * BlockRowBytes + ((gobY % BlockRows) // 8) * 512
        for gobX in range(Gobs):
            gb = grb + gobX * GobCol
            gxb = gobX * 64
            for y in range(min(8, Hb - gobY)):
                rb = gb + (y >> 1) * 64 + (y & 1) * 16
                lr = (gobY + y) * RowBytes
                for s in range(4):
                    xb = gxb + s * 16
                    if xb >= RowBytes:
                        break
                    so = rb + (s >> 1) * 256 + (s & 1) * 32
                    lo = lr + xb
                    n = min(16, RowBytes - xb, len(src) - so)
                    if n <= 0:
                        continue
                    if to_linear:
                        dst[lo:lo + n] = src[so:so + n]
                    else:
                        dst[so:so + n] = src[lo:lo + n]


def deswizzle(blob, g):
    out = bytearray(g['Linear'])
    transfer(blob, out, g, True)
    return out


def write_dds(path, w, h, dxgi, data, mipcount=1):
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000
    hdr = bytearray(128)
    struct.pack_into('<4sIIIIIII', hdr, 0, b'DDS ', 124, flags, h, w, len(data), 0, mipcount)
    struct.pack_into('<II4sIIIII', hdr, 76, 32, 0x4, b'DX10', 0, 0, 0, 0, 0)
    struct.pack_into('<IIIII', hdr, 108, 0x1000, 0, 0, 0, 0)
    dx10 = struct.pack('<IIIII', dxgi, 3, 0, 1, 0)
    with open(path, 'wb') as f:
        f.write(bytes(hdr) + dx10 + bytes(data))


def export_mip0(t, out_dds):
    blob = t.frame(0)
    g = t.geom(t.w, t.h)
    if len(blob) < g['Gob']:
        blob = blob + bytes(g['Gob'] - len(blob))
    lin = deswizzle(blob, g)
    write_dds(out_dds, t.w, t.h, t.dxgi, lin)
    return g


def validate(path, w=None, h=None, mips=None):
    """Raise TxtgError unless the file is a self-consistent 6PK0 texture."""
    t = Txtg(path)
    size = os.path.getsize(path)
    if w is not None and (t.w, t.h, t.mips) != (w, h, mips):
        raise TxtgError('header says %dx%d/%d mips, expected %dx%d/%d'
                        % (t.w, t.h, t.mips, w, h, mips))
    if sum(t.sizes) + t.data_off != size:
        raise TxtgError('size table does not add up to the file size')
    for i in range(len(t.sizes)):
        try:
            t.frame(i)
        except Exception as e:
            raise TxtgError('mip %d does not decompress: %s' % (i, e))
    return t
