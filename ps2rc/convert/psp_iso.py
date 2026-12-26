"""Deterministic streaming PSP homebrew ISO9660/XA packaging.

Only explicitly supplied immutable assets enter an image. No production third-party
dependency is needed; inspection walks raw records and also uses the existing ISO
reader. This profile reproduces layout properties of a hardware-tested reference,
but does not itself establish hardware/CFW compatibility.
"""
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
import zlib

from ps2rc.pbp import Pbp, Sfo, make_sfo
from .iso9660 import IsoImage, IsoError

SECTOR = 2048
CHUNK = 1024 * 1024
FIXED = {'BOOT.CFG', 'SAVEICON.PNG'}
ROLES = frozenset(('disc', 'boot', 'metadata', 'movie', 'audio', 'config',
                   'module', 'script', 'descriptor', 'saveicon', 'asset', 'runtime'))
MAP_PATH = 'PSP_GAME/USRDIR/PATHMAP.BIN'
MANIFEST_PATH = 'PSP_GAME/USRDIR/MANIFEST.JSN'


@dataclass(frozen=True)
class Asset:
    logical: str
    source: object
    role: str


def _safe_path(name, limit=511, ascii_only=False):
    if not isinstance(name, str) or not name or '\\' in name or ':' in name:
        raise ValueError('invalid relative asset path')
    if any(p in ('', '.', '..') for p in name.split('/')) or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValueError('unsafe relative asset path')
    try:
        b = name.encode('ascii' if ascii_only else 'utf-8')
    except UnicodeError as e:
        raise ValueError('invalid asset path encoding') from e
    if len(b) > limit:
        raise ValueError('asset path too long')
    return b


def encode_pathmap(mapping):
    """Version1 wire shared with runtime; exact UTF8 originals, CRC over records."""
    if len(mapping) > 4096:
        raise ValueError('too many mapped assets')
    records = bytearray()
    physical_seen = set()
    for logical in sorted(mapping, key=lambda s: s.encode('utf-8')):
        a = _safe_path(logical)
        physical = mapping[logical]
        b = _safe_path(physical, 63, True)
        if physical in FIXED:
            if logical != physical: raise ValueError('fixed bootstrap alias must retain its logical name')
        elif not re.fullmatch(r'DATA/D[0-9]{7}\.BIN', physical) or physical == 'DATA/D0000000.BIN':
            raise ValueError('physical path is outside the PATHMAP alias profile')
        if physical in physical_seen:
            raise ValueError('duplicate physical mapping')
        physical_seen.add(physical)
        records += struct.pack('<HH', len(a), len(b)) + a + b
    if len(records) + 20 > 262144:
        raise ValueError('path map too large')
    return b'P2RCPATH' + struct.pack('<III', 1, len(mapping), zlib.crc32(records)) + records


def decode_pathmap(data):
    if len(data) < 20 or len(data) > 262144 or data[:8] != b'P2RCPATH':
        raise ValueError('bad PATHMAP header')
    version, count, crc = struct.unpack_from('<III', data, 8)
    if version != 1 or count > 4096 or zlib.crc32(data[20:]) != crc:
        raise ValueError('bad PATHMAP version/count/checksum')
    mapping, pos, last = {}, 20, None
    for _ in range(count):
        if pos + 4 > len(data):
            raise ValueError('truncated PATHMAP record')
        a, b = struct.unpack_from('<HH', data, pos); pos += 4
        if not a or not b or pos + a + b > len(data):
            raise ValueError('truncated PATHMAP strings')
        raw = data[pos:pos+a]
        try:
            logical = raw.decode('utf-8'); physical = data[pos+a:pos+a+b].decode('ascii')
        except UnicodeError as e:
            raise ValueError('bad PATHMAP encoding') from e
        if last is not None and raw <= last:
            raise ValueError('PATHMAP is not strictly sorted')
        last = raw
        mapping[logical] = physical
        pos += a + b
    if pos != len(data) or encode_pathmap(mapping) != data:
        raise ValueError('noncanonical PATHMAP')
    return mapping


def validate_prx(data):
    """Reject plain ELF/encrypted payloads and kernel modules, validate ELF bounds."""
    if len(data) < 52 or data[:7] != b'\x7fELF\x01\x01\x01':
        raise ValueError('DATA.PSP must be a verified ELF32 little-endian user PRX')
    kind, machine, version, entry, phoff, shoff, flags, ehsize, phsize, phcount, shsize, shcount, shstr = struct.unpack_from('<HHIIIIIHHHHHH', data, 16)
    if kind != 0xFFA0 or machine != 8 or version != 1 or ehsize != 52 or phsize != 32 or not 1 <= phcount <= 32:
        raise ValueError('DATA.PSP is not a PSP PRX (ordinary ET_EXEC is forbidden)')
    if phoff < 52 or phoff + phcount*32 > len(data):
        raise ValueError('PRX program headers outside payload')
    if shcount and (shsize != 40 or shoff + shcount*40 > len(data) or shstr >= shcount):
        raise ValueError('PRX section headers outside payload')
    loads = []
    for i in range(phcount):
        ph = struct.unpack_from('<8I', data, phoff+i*32)
        typ, off, va, pa, filesz, memsz, perm, align = ph
        if off + filesz > len(data) or (typ == 1 and filesz > memsz):
            raise ValueError('PRX segment outside payload')
        if typ == 1:
            loads.append(ph)
    if not loads:
        raise ValueError('PRX has no load segment')
    first = loads[0]
    module = first[3]
    if module & 0x80000000 or not first[1] <= module or module + 52 > first[1]+first[4]:
        raise ValueError('PRX module info outside first segment / kernel module')
    if struct.unpack_from('<H', data, module)[0] & 0x1000:
        raise ValueError('kernel PRX cannot boot as this user application')
    if not any(p[2] <= entry < p[2]+p[5] for p in loads):
        raise ValueError('PRX entry outside load segments')
    return {'elf_type': kind, 'entry': entry, 'module_attributes': struct.unpack_from('<H', data, module)[0]}


def _metadata(value):
    if isinstance(value, dict):
        if any(not isinstance(k, str) for k in value):
            raise ValueError('manifest metadata keys must be strings')
        return {k: _metadata(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_metadata(v) for v in value]
    if isinstance(value, str):
        if value.startswith(('/', '\\', '~')) or re.search(r'[A-Za-z]:[/\\]', value) or '\x00' in value:
            raise ValueError('host paths are forbidden in portable metadata')
        return value
    if value is None or isinstance(value, (bool, int)):
        return value
    raise ValueError('manifest metadata must be portable JSON scalars')


def _json(data):
    return (json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False)+'\n').encode('ascii')


@dataclass
class _File:
    name: str
    source: object
    size: int
    sha256: str
    lba: int = 0


def _file(name, source):
    if isinstance(source, (bytes, bytearray)):
        source = bytes(source)
        return _File(name, source, len(source), hashlib.sha256(source).hexdigest())
    path = Path(source)
    if not path.is_file() or path.is_symlink():
        raise ValueError('asset source must be an ordinary file')
    size = path.stat().st_size
    if size > 0xFFFFFFFF:
        raise ValueError('single ISO file exceeds 32-bit profile limit')
    h = hashlib.sha256()
    with path.open('rb') as f:
        while True:
            data = f.read(CHUNK)
            if not data: break
            h.update(data)
    if path.stat().st_size != size:
        raise ValueError('asset changed during hashing')
    return _File(name, path, size, h.hexdigest())


def _ceil(n): return (n+SECTOR-1)//SECTOR
def _align(n): return (n+15)//16*16
def _both16(n): return struct.pack('<H', n)+struct.pack('>H', n)
def _both32(n): return struct.pack('<I', n)+struct.pack('>I', n)


def _record(name, lba, size, directory=False):
    n = len(name)
    b = bytearray(33+n+(1 if n % 2 == 0 else 0))
    b[0] = len(b); b[2:10] = _both32(lba); b[10:18] = _both32(size)
    b[18:25] = bytes((100, 1, 1, 0, 0, 0, 0))
    b[25] = 2 if directory else 0; b[28:32] = _both16(1); b[32] = n; b[33:33+n] = name
    return bytes(b)


def _directory(records):
    out = bytearray()
    for rec in records:
        if len(out) % SECTOR + len(rec) > SECTOR:
            out += bytes(SECTOR-len(out) % SECTOR)
        out += rec
    out += bytes((-len(out)) % SECTOR)
    return bytes(out)


def _tables(dirs, lbas, endian):
    out = bytearray(); index = {d: i+1 for i, d in enumerate(dirs)}
    for d in dirs:
        name = d.rsplit('/', 1)[-1].encode('ascii') if d else b'\0'
        parent = d.rsplit('/', 1)[0] if '/' in d else ''
        out += bytes((len(name), 0))+struct.pack(endian+'IH', lbas[d], index[parent])+name
        if len(name) % 2: out += b'\0'
    return bytes(out)


def _write_source(f, item):
    h = hashlib.sha256(); count = 0
    source = io.BytesIO(item.source) if isinstance(item.source, bytes) else item.source.open('rb')
    with source:
        while True:
            b = source.read(CHUNK)
            if not b: break
            if count + len(b) > item.size: raise ValueError('asset grew during packaging')
            f.write(b); h.update(b); count += len(b)
    if count != item.size or h.hexdigest() != item.sha256:
        raise ValueError('asset changed during packaging')


def _reserve_image(f, size):
    """Reserve a zero-filled owned candidate without eagerly writing GB of zeros.

    NTFS sparse holes read as zeros; copying to FAT32 still writes the complete
    logical ISO. Unsupported filesystems retain the ordinary truncate path.
    Only the newly created candidate handle is passed to this filesystem call.
    """
    if os.name == 'nt':
        import ctypes
        import msvcrt
        from ctypes import wintypes
        call = ctypes.WinDLL('kernel32', use_last_error=True).DeviceIoControl
        call.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                         wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID)
        call.restype = wintypes.BOOL
        returned = wintypes.DWORD()
        # FSCTL_SET_SPARSE, NULL input means mark sparse (unprivileged, owned file).
        call(msvcrt.get_osfhandle(f.fileno()), 0x000900C4, None, 0, None, 0, ctypes.byref(returned), None)
    f.truncate(size)


def build_iso(pbp, assets, output, *, disc_id, title, version, system_version,
              extra_manifest=None, replace=False):
    """Build atomically from a PRX PBP and Asset allowlist; return inspected report.

    Generated metadata is bounded; asset bytes are hashed/copied in <=1MiB chunks.
    The stable native identity/descriptor is supplied by the caller as BOOT.CFG.
    MEMSIZE is required explicitly in the verified input PBP and copied verbatim.
    """
    output = Path(output)
    if output.exists() and not replace: raise FileExistsError(output)
    if not re.fullmatch(r'[A-Z0-9]{9}', disc_id): raise ValueError('DISC_ID must be nine uppercase letters/digits')
    if not title or len(title.encode('utf-8')) > 127: raise ValueError('invalid TITLE')
    if not all(re.fullmatch(r'\d\.\d\d', x) for x in (version, system_version)):
        raise ValueError('versions must be X.XX')
    if isinstance(pbp, (bytes, bytearray)):
        raw = bytes(pbp)
    else:
        if Path(pbp).stat().st_size > 64*1024*1024: raise ValueError('PBP exceeds executable/media budget')
        raw = Path(pbp).read_bytes()
    try:
        p = Pbp.parse(raw)
        sfo = Sfo.parse(p['PARAM.SFO'])
    except Exception as e:
        raise ValueError('invalid source PBP/SFO') from e
    validate_prx(p['DATA.PSP'])
    memsize = sfo.get('MEMSIZE')
    if type(memsize) is not int or memsize not in (0, 1, 2): raise ValueError('source PBP must carry explicit MEMSIZE')
    assets = list(assets)
    if len(assets) > 4096: raise ValueError('too many assets')
    seen = set(); mapping = {}; staged = []; counter = 0
    for a in sorted(assets, key=lambda a: a.logical.encode('utf-8')):
        _safe_path(a.logical)
        if a.logical in seen or a.role not in ROLES: raise ValueError('duplicate logical asset / nonimmutable role')
        if a.logical.upper() in ('PATHMAP.BIN', 'MANIFEST.JSN') or (a.logical.upper() in FIXED and a.logical not in FIXED):
            raise ValueError('reserved bootstrap name')
        seen.add(a.logical)
        if a.logical in FIXED: physical = a.logical
        else:
            counter += 1; physical = 'DATA/D%07d.BIN' % counter
        mapping[a.logical] = physical
        item = _file('PSP_GAME/USRDIR/'+physical, a.source)
        staged.append((a, item))
    files = [item for a, item in staged]
    files += [_file(MAP_PATH, encode_pathmap(mapping)),
              _file('PSP_GAME/SYSDIR/BOOT.BIN', p['DATA.PSP']),
              _file('PSP_GAME/SYSDIR/EBOOT.BIN', p['DATA.PSP']),
              _file('UMD_DATA.BIN', (disc_id+'|0000000000000000|0001|G').encode('ascii')),
              _file('PSP_GAME/PARAM.SFO', make_sfo(title, disc_id=disc_id,
                    extra=[('CATEGORY', 'UG'), ('BOOTABLE', 1), ('MEMSIZE', memsize),
                           ('DISC_VERSION', version), ('PSP_SYSTEM_VER', system_version)]).build())]
    for slot in ('ICON0.PNG', 'ICON1.PMF', 'PIC0.PNG', 'PIC1.PNG', 'SND0.AT3'):
        if p[slot]: files.append(_file('PSP_GAME/'+slot, p[slot]))
    manifest = {'schema': 1, 'profile': 'umdgen-xa-v1', 'disc_id': disc_id, 'title': title,
                'version': version, 'system_version': system_version, 'memsize': memsize,
                'metadata': _metadata(extra_manifest or {}),
                'assets': [{'logical': a.logical, 'physical': mapping[a.logical], 'role': a.role,
                            'size': item.size, 'sha256': item.sha256} for a, item in staged],
                'files': {i.name: {'size': i.size, 'sha256': i.sha256} for i in files}}
    encoded = _json(manifest)
    if len(encoded) > 2*1024*1024: raise ValueError('manifest too large')
    files.append(_file(MANIFEST_PATH, encoded)); files.sort(key=lambda i: i.name)
    dirs = {''}
    for item in files:
        parts = item.name.split('/')
        for j in range(1, len(parts)): dirs.add('/'.join(parts[:j]))
    dirs = sorted(dirs, key=lambda d: (d.count('/')+1 if d else 0, d))
    children = {d: [] for d in dirs}
    for d in dirs[1:]: children[d.rsplit('/', 1)[0] if '/' in d else ''].append((d.rsplit('/', 1)[-1].encode(), d, True))
    for item in files:
        parent, name = item.name.rsplit('/', 1) if '/' in item.name else ('', item.name)
        children[parent].append(((name+';1').encode(), item.name, False))
    table_size = len(_tables(dirs, {d: 0 for d in dirs}, '<'))
    table_span = _ceil(table_size)
    locations = [18+i*table_span for i in range(4)]
    lba = 18+4*table_span; dlba = {}; dsizes = {}
    for d in dirs:
        size = len(_directory([_record(b'\0', 0, 0, True), _record(b'\1', 0, 0, True)] +
                              [_record(n, 0, 0, isd) for n, ref, isd in sorted(children[d])]))
        dlba[d] = lba; dsizes[d] = size; lba += _ceil(size)
    for item in files:
        item.lba = _align(lba); lba = item.lba + max(1, _ceil(item.size))
    total = _align(lba)
    if total > 0xFFFFFFFF: raise ValueError('ISO exceeds profile sector count')
    byname = {i.name: i for i in files}
    pvd = bytearray(SECTOR); pvd[:7] = b'\x01CD001\x01'
    pvd[8:40] = b'PSP GAME'.ljust(32); pvd[40:72] = disc_id.encode().ljust(32)
    pvd[80:88] = _both32(total); pvd[120:124] = _both16(1); pvd[124:128] = _both16(1)
    pvd[128:132] = _both16(SECTOR); pvd[132:140] = _both32(table_size)
    struct.pack_into('<II', pvd, 140, *locations[:2]); struct.pack_into('>II', pvd, 148, *locations[2:])
    pvd[156:190] = _record(b'\0', dlba[''], dsizes[''], True)
    for left, right in ((190,318),(318,446),(446,574)): pvd[left:right] = b' '.ljust(right-left)
    pvd[574:702] = b'PSP GAME'.ljust(128)
    for offset in (813,830,847,864): pvd[offset:offset+17] = b'2000010100000000\0'
    pvd[881] = 1; pvd[1024:1032] = b'CD-XA001'
    incoming = output.with_name(output.name+'.incoming')
    output.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents two packagers from overwriting each other's work.
    with incoming.open('xb') as f:
        _reserve_image(f, total*SECTOR)
        f.seek(16*SECTOR); f.write(pvd); f.write(b'\xffCD001\x01'+bytes(SECTOR-7))
        for loc, endian in zip(locations, ('<','<','>','>')):
            f.seek(loc*SECTOR); f.write(_tables(dirs, dlba, endian))
        for d in dirs:
            parent = d.rsplit('/', 1)[0] if '/' in d else ''
            recs = [_record(b'\0', dlba[d], dsizes[d], True), _record(b'\1', dlba[parent], dsizes[parent], True)]
            for name, ref, isdir in sorted(children[d]):
                recs.append(_record(name, dlba[ref] if isdir else byname[ref].lba,
                                    dsizes[ref] if isdir else byname[ref].size, isdir))
            f.seek(dlba[d]*SECTOR); f.write(_directory(recs))
        for item in files:
            f.seek(item.lba*SECTOR); _write_source(f, item)
        f.flush(); os.fsync(f.fileno())
    try:
        report = inspect_iso(incoming)
        if output.exists() and not replace: raise FileExistsError(output)
        os.replace(incoming, output)
    except Exception:
        # Failed candidates remain owned, inspectable .incoming evidence.
        raise
    report['path'] = str(output)
    return report


def _both(data, off, bits=32):
    width = bits//8; code = 'I' if bits == 32 else 'H'
    a = struct.unpack_from('<'+code, data, off)[0]; b = struct.unpack_from('>'+code, data, off+width)[0]
    if a != b: raise ValueError('ISO endian field mismatch')
    return a


def _raw_structure(path):
    """A bounded raw ISO validator independent of writer traversal and IsoImage."""
    size = Path(path).stat().st_size
    if size % SECTOR or size < 22*SECTOR: raise ValueError('truncated ISO')
    with Path(path).open('rb') as f:
        def read(lba, count):
            if lba < 18 or count < 0 or (lba+count)*SECTOR > size: raise ValueError('ISO extent outside image')
            f.seek(lba*SECTOR); b = f.read(count*SECTOR)
            if len(b) != count*SECTOR: raise ValueError('truncated ISO extent')
            return b
        f.seek(16*SECTOR); pvd = f.read(SECTOR); end = f.read(SECTOR)
        if pvd[:7] != b'\x01CD001\x01' or end[:7] != b'\xffCD001\x01' or pvd[1024:1032] != b'CD-XA001':
            raise ValueError('missing PSP XA descriptors')
        if pvd[8:40].rstrip() != b'PSP GAME' or pvd[574:702].rstrip() != b'PSP GAME': raise ValueError('invalid PSP identifiers')
        if _both(pvd,80)*SECTOR != size or _both(pvd,128,16) != SECTOR: raise ValueError('ISO volume size mismatch')
        table_size = _both(pvd,132)
        if not 1 <= table_size <= 1024*1024: raise ValueError('invalid path table length')
        locs = struct.unpack_from('<II',pvd,140)+struct.unpack_from('>II',pvd,148)
        tables = [read(loc,_ceil(table_size))[:table_size] for loc in locs]
        if tables[0] != tables[1] or tables[2] != tables[3]: raise ValueError('path table copies differ')
        decoded = []
        for data, endian in ((tables[0],'<'),(tables[2],'>')):
            pos = 0; items = []
            while pos < len(data):
                if pos+8 > len(data): raise ValueError('truncated path table')
                n, ext = data[pos:pos+2]; lba, parent = struct.unpack_from(endian+'IH', data, pos+2)
                if not n or ext or pos+8+n+(n%2) > len(data): raise ValueError('bad path table entry')
                name = data[pos+8:pos+8+n]
                items.append((name,lba,parent)); pos += 8+n+(n%2)
            decoded.append(items)
        if decoded[0] != decoded[1]: raise ValueError('LE/BE path tables differ')
        entries = {}; directories = {}; ranges = [(0,18,'descriptors')]
        for i,loc in enumerate(locs): ranges.append((loc,loc+_ceil(table_size),'table%d'%i))
        def rec(b, pos):
            n = b[pos]
            if n < 34 or pos+n > len(b) or pos%SECTOR+n > SECTOR: raise ValueError('bad/crossing directory record')
            nm = b[pos+32]
            if 33+nm > n or b[pos+1] or b[pos+26] or b[pos+27] or _both(b,pos+28,16) != 1:
                raise ValueError('invalid directory record')
            lba = _both(b,pos+2); length = _both(b,pos+10)
            return n, b[pos+33:pos+33+nm], lba, length, b[pos+25]
        root = rec(pvd,156)
        if root[1] != b'\0' or root[4] != 2:
            raise ValueError('PVD root record must identify a directory')
        todo = [('',root[2],root[3],'')]; seen = set()
        while todo:
            prefix,lba,length,parent = todo.pop(0)
            if lba in seen or length % SECTOR or not length or length > 2*1024*1024: raise ValueError('bad directory graph/length')
            seen.add(lba); directories[prefix]=(lba,length,parent)
            ranges.append((lba,lba+_ceil(length),'dir:'+prefix)); b = read(lba,_ceil(length)); pos=0; dots=[]
            while pos < len(b):
                if not b[pos]:
                    stop = min(len(b),(pos//SECTOR+1)*SECTOR)
                    if any(b[pos:stop]): raise ValueError('nonzero directory padding')
                    pos=stop; continue
                n,name,clba,clen,flags=rec(b,pos); pos+=n
                if flags not in (0,2): raise ValueError('unsupported ISO record flags')
                if name in (b'\0',b'\1'):
                    dots.append((name,clba,clen,flags)); continue
                try: text=name.decode('ascii')
                except UnicodeError as e: raise ValueError('nonASCII physical name') from e
                isdir=flags==2
                if not isdir:
                    if not text.endswith(';1'): raise ValueError('file lacks ISO version')
                    text=text[:-2]
                _safe_path(text,63,True)
                full=prefix+'/'+text if prefix else text
                if full in entries or any(t[0]==full for t in todo) or full in directories: raise ValueError('duplicate ISO path')
                if isdir: todo.append((full,clba,clen,prefix))
                else:
                    if clba%16 or (clba+max(1,_ceil(clen)))*SECTOR>size: raise ValueError('unaligned/outside file')
                    entries[full]={'lba':clba,'size':clen}
                    ranges.append((clba,clba+max(1,_ceil(clen)),full))
            if len(dots)!=2 or dots[0]!=(b'\0',lba,length,2): raise ValueError('bad directory self record')
            plba,plen,_=directories[parent] if prefix else (lba,length,'')
            if dots[1]!=(b'\1',plba,plen,2): raise ValueError('bad directory parent record')
        ordered=sorted(directories,key=lambda d:(d.count('/')+1 if d else 0,d))
        expected=[]
        for d in ordered:
            parent=directories[d][2]; expected.append((d.rsplit('/',1)[-1].encode() if d else b'\0',directories[d][0],ordered.index(parent)+1))
        if decoded[0]!=expected: raise ValueError('path tables disagree with directory graph')
        ranges.sort()
        for left,right in zip(ranges,ranges[1:]):
            if left[1]>right[0]: raise ValueError('overlapping ISO extents')
    return entries


def copy_iso_file(path, iso_path, destination):
    """Copy one ISO entry with bounded reads; caller owns destination transaction."""
    name=iso_path.strip('/').removesuffix(';1')
    with IsoImage(str(path)) as iso, Path(destination).open('wb') as out:
        for b in iso.iter_chunks(name,CHUNK): out.write(b)


def read_iso_file(path, iso_path):
    """Read a metadata/small entry. Use copy_iso_file for large assets."""
    with IsoImage(str(path)) as iso:
        e=iso.entry(iso_path.strip('/').removesuffix(';1'))
        if e.size > 64*1024*1024: raise ValueError('use copy_iso_file for large ISO entries')
        return iso.read(e)


def inspect_iso(path, verify_hashes=True):
    """Validate outer structure, wire mapping, portable manifest and optional hashes."""
    try:
        entries=_raw_structure(path)
        mapping=decode_pathmap(read_iso_file(path,MAP_PATH))
        manifest=json.loads(read_iso_file(path,MANIFEST_PATH).decode('ascii'))
        if manifest.get('schema')!=1 or manifest.get('profile')!='umdgen-xa-v1': raise ValueError('bad manifest schema')
        _metadata(manifest.get('metadata',{}))
        declared=manifest.get('files',{})
        if set(declared)!=(set(entries)-{MANIFEST_PATH}): raise ValueError('manifest file set differs')
        assets=manifest.get('assets',[])
        if len(assets)!=len(mapping): raise ValueError('manifest/map asset count differs')
        seen=set()
        for a in assets:
            if a['logical'] in seen or a['role'] not in ROLES or mapping.get(a['logical'])!=a['physical']:
                raise ValueError('manifest/map asset identity differs')
            seen.add(a['logical']); name='PSP_GAME/USRDIR/'+a['physical']
            if declared.get(name)!={'size':a['size'],'sha256':a['sha256']}: raise ValueError('manifest asset hash/size differs')
        sfo=Sfo.parse(read_iso_file(path,'PSP_GAME/PARAM.SFO'))
        for k,v in (('CATEGORY','UG'),('BOOTABLE',1),('MEMSIZE',manifest['memsize']),('DISC_ID',manifest['disc_id']),
                    ('TITLE',manifest['title']),('DISC_VERSION',manifest['version']),('PSP_SYSTEM_VER',manifest['system_version'])):
            if sfo.get(k)!=v: raise ValueError('ISO SFO metadata mismatch: '+k)
        if manifest['memsize'] not in (0,1,2) or read_iso_file(path,'UMD_DATA.BIN')!=(manifest['disc_id']+'|0000000000000000|0001|G').encode('ascii'):
            raise ValueError('ISO UMD identifier/MEMSIZE mismatch')
        boot='PSP_GAME/SYSDIR/BOOT.BIN'; eboot='PSP_GAME/SYSDIR/EBOOT.BIN'
        if entries[boot]['lba']==entries[eboot]['lba'] or declared[boot]!=declared[eboot]: raise ValueError('boot copies differ/alias')
        validate_prx(read_iso_file(path,eboot))
        with IsoImage(str(path)) as iso:
            independent={e.path:{'lba':e.lsn,'size':e.size} for e in iso.files()}
            if independent!=entries: raise ValueError('independent ISO reader disagrees')
            for name,item in entries.items():
                if name==MANIFEST_PATH: continue
                if item['size']!=declared[name]['size']: raise ValueError('manifest length mismatch')
                if verify_hashes:
                    h=hashlib.sha256()
                    for b in iso.iter_chunks(name,CHUNK): h.update(b)
                    item['sha256']=h.hexdigest()
                    if item['sha256']!=declared[name]['sha256']: raise ValueError('manifest SHA256 mismatch: '+name)
        h=hashlib.sha256()
        with Path(path).open('rb') as f:
            while True:
                b=f.read(CHUNK)
                if not b: break
                h.update(b)
        return {'path':str(path),'bytes':Path(path).stat().st_size,'sha256':h.hexdigest(),
                'entries':entries,'mapping':mapping,'manifest':manifest,'profile':'umdgen-xa-v1'}
    except (KeyError,TypeError,UnicodeError,struct.error,IsoError) as e:
        raise ValueError('invalid PSP ISO metadata/structure') from e
