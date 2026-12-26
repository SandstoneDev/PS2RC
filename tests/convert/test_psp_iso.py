"""PSP ISO acceptance tests: reader independent of the writer's layout logic."""
import hashlib
import importlib
import io
import json
import struct
import zlib
from pathlib import Path

import pytest

from ps2rc.pbp import Pbp, make_sfo


def api():
    assert importlib.util.find_spec('ps2rc.convert.psp_iso'), 'PSP ISO builder is missing'
    return importlib.import_module('ps2rc.convert.psp_iso')


def prx(kind=0xFFA0, attributes=0):
    b = bytearray(256)
    b[:16] = b'\x7fELF\x01\x01\x01' + bytes(9)
    struct.pack_into('<HHIIIIIHHHHHH', b, 16, kind, 8, 1, 0, 52, 0, 0, 52, 32, 1, 40, 0, 0)
    struct.pack_into('<8I', b, 52, 1, 96, 0, 128, 160, 160, 5, 16)
    struct.pack_into('<H', b, 128, attributes)
    b[132:140] = b'TESTPRX\0'
    return bytes(b)


def pbp(tmp_path, payload=None):
    p = Pbp({'PARAM.SFO': make_sfo('Test', extra=[('MEMSIZE', 1)]).build(),
             'DATA.PSP': payload if payload is not None else prx(), 'ICON0.PNG': b'icon'})
    path = tmp_path / 'source.pbp'
    path.write_bytes(p.build())
    return path


def build(tmp_path, assets=(), **kw):
    m = api()
    return m.build_iso(pbp(tmp_path), assets, tmp_path / 'game.iso', disc_id='P2RC00001',
                       title='Own game', version='1.00', system_version='6.60', **kw)


def test_independent_reader_boot_copies_xa_tables_and_mapping(tmp_path):
    m = api()
    src = tmp_path / 'Mixed.log'
    src.write_bytes(b'legitimate game asset\0' * 100)
    assets = [m.Asset('disc/Mixed.log', src, 'disc'), m.Asset('BOOT.CFG', src, 'descriptor')]
    report = build(tmp_path, assets, extra_manifest={'pack': 'EXAMPLE', 'settings': {'audio': '1'}})
    path = tmp_path / 'game.iso'
    result = m.inspect_iso(path)
    assert result['mapping'] == {'BOOT.CFG': 'BOOT.CFG', 'disc/Mixed.log': 'DATA/D0000001.BIN'}
    assert report['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert result['manifest']['metadata']['pack'] == 'EXAMPLE'
    assert str(tmp_path) not in json.dumps(result['manifest'])
    assert m.read_iso_file(path, '/PSP_GAME/SYSDIR/EBOOT.BIN') == prx()
    assert m.read_iso_file(path, '/PSP_GAME/SYSDIR/BOOT.BIN') == prx()
    assert m.read_iso_file(path, '/PSP_GAME/USRDIR/DATA/D0000001.BIN') == src.read_bytes()
    pvd = path.read_bytes()[16*2048:17*2048]
    assert pvd[1024:1032] == b'CD-XA001'
    assert pvd[8:40].rstrip() == pvd[574:702].rstrip() == b'PSP GAME'
    assert len(set(struct.unpack_from('<II', pvd, 140) + struct.unpack_from('>II', pvd, 148))) == 4
    entries = result['entries']
    assert entries['PSP_GAME/SYSDIR/BOOT.BIN']['lba'] != entries['PSP_GAME/SYSDIR/EBOOT.BIN']['lba']
    assert all(v['lba'] % 16 == 0 for v in entries.values())
    cd = pytest.importorskip('pycdlib').PyCdlib()
    cd.open(str(path))
    try:
        out = io.BytesIO()
        cd.get_file_from_iso_fp(out, iso_path='/PSP_GAME/SYSDIR/EBOOT.BIN;1')
        assert out.getvalue() == prx()
        out = io.BytesIO()
        cd.get_file_from_iso_fp(out, iso_path='/PSP_GAME/USRDIR/PATHMAP.BIN;1')
        wire = out.getvalue()
        assert wire[:8] == b'P2RCPATH'
        assert struct.unpack_from('<III', wire, 8) == (1, 2, zlib.crc32(wire[20:]))
    finally:
        cd.close()


@pytest.mark.parametrize('payload', [prx(2), prx(attributes=0x1000), b'~PSP' + bytes(100), prx()[:130]],
                         ids=['ET_EXEC', 'kernel', 'encrypted', 'truncated'])
def test_rejects_unverified_payload(tmp_path, payload):
    m = api()
    with pytest.raises(ValueError):
        m.build_iso(pbp(tmp_path, payload), [], tmp_path / 'bad.iso', disc_id='P2RC00001',
                    title='Test', version='1.00', system_version='6.60')
    assert not (tmp_path / 'bad.iso').exists()


def test_rejects_bad_pbp_section_bounds(tmp_path):
    m = api()
    path = pbp(tmp_path)
    b = bytearray(path.read_bytes()); struct.pack_into('<I', b, 32, len(b)+10); path.write_bytes(b)
    with pytest.raises(ValueError):
        m.build_iso(path, [], tmp_path / 'bad.iso', disc_id='P2RC00001', title='T', version='1.00', system_version='6.60')


@pytest.mark.parametrize('name', ['../escape', '/absolute', 'disc0:/BAD', 'a//b', 'a/./b', 'a\\b', 'x\0y'])
def test_rejects_unsafe_logical_names(tmp_path, name):
    m = api(); src = tmp_path / 'asset'; src.write_bytes(b'x')
    with pytest.raises(ValueError):
        build(tmp_path, [m.Asset(name, src, 'disc')])


def test_rejects_state_roles_duplicates_and_reserved_names(tmp_path):
    m = api(); src = tmp_path / 'asset'; src.write_bytes(b'x')
    for assets in ([m.Asset('save.bin', src, 'save')], [m.Asset('x', src, 'disc')]*2,
                   [m.Asset('PATHMAP.BIN', src, 'disc')], [m.Asset('MANIFEST.JSN', src, 'disc')]):
        with pytest.raises(ValueError):
            build(tmp_path, assets)


def test_deterministic_unicode_case_preservation_and_sector_boundaries(tmp_path):
    m = api(); src = tmp_path / 'asset'; src.write_bytes(b'x' * 2050)
    assets = [m.Asset('disc/%s.%s' % (i, 'dat' if i % 2 else 'DAT'), src, 'disc') for i in range(160)]
    assets += [m.Asset('disc/Caf\u00e9', src, 'disc'), m.Asset('disc/A', src, 'disc'), m.Asset('disc/a', src, 'disc')]
    r = build(tmp_path, reversed(assets)); first = (tmp_path / 'game.iso').read_bytes()
    build(tmp_path, assets, replace=True)
    assert first == (tmp_path / 'game.iso').read_bytes()
    parsed = m.inspect_iso(tmp_path / 'game.iso')
    assert set(parsed['mapping']) == {a.logical for a in assets}
    assert len(set(parsed['mapping'].values())) == len(assets)
    assert r['sha256'] == hashlib.sha256(first).hexdigest()


@pytest.mark.parametrize('damage', ['be_length', 'path_table', 'payload', 'truncated', 'directory_crossing', 'root_flag'])
def test_structural_and_payload_corruption_rejected(tmp_path, damage):
    m = api(); build(tmp_path)
    path = tmp_path / 'game.iso'; info = m.inspect_iso(path); b = bytearray(path.read_bytes())
    if damage == 'be_length': b[16*2048+84] ^= 1
    elif damage == 'path_table': b[19*2048+2] ^= 1
    elif damage == 'payload': b[info['entries']['PSP_GAME/SYSDIR/EBOOT.BIN']['lba']*2048+150] ^= 1
    elif damage == 'truncated': b = b[:-1]
    elif damage == 'root_flag': b[16*2048+156+25] = 0
    else:
        root_lba = struct.unpack_from('<I', b, 16*2048+158)[0]
        b[root_lba*2048+2040] = 50
    path.write_bytes(b)
    with pytest.raises(ValueError): m.inspect_iso(path)


def test_failed_replace_preserves_old_image_and_never_reads_assets_unbounded(tmp_path, monkeypatch):
    m = api(); build(tmp_path); path = tmp_path/'game.iso'; old = path.read_bytes()
    src = tmp_path/'stream'; src.write_bytes(b's'*(3*1024*1024))
    real_open = Path.open
    class Bounded:
        def __init__(self, f): self.f = f
        def __enter__(self): return self
        def __exit__(self, *a): self.f.close()
        def read(self, n=-1):
            assert 0 <= n <= 1024*1024, 'unbounded asset read'
            return self.f.read(n)
        def __getattr__(self, k): return getattr(self.f, k)
    def op(p, *a, **kw):
        f = real_open(p, *a, **kw)
        return Bounded(f) if p == src else f
    monkeypatch.setattr(Path, 'open', op)
    build(tmp_path, [m.Asset('disc/stream', src, 'disc')], replace=True)
    assert path.read_bytes() != old
    before = path.read_bytes()
    original = m.inspect_iso
    def fail(*a, **kw): raise ValueError('injected validation failure')
    monkeypatch.setattr(m, 'inspect_iso', fail)
    with pytest.raises(ValueError): build(tmp_path, replace=True)
    assert path.read_bytes() == before
    monkeypatch.setattr(m, 'inspect_iso', original)


def test_rejects_host_metadata_and_copy_reader(tmp_path):
    m = api()
    for data in ({'path': str(tmp_path)}, {'owner': 'C:\\Users\\private'}, {'source': '/home/private/game'}):
        with pytest.raises(ValueError): build(tmp_path, extra_manifest=data)
    build(tmp_path)
    dst = tmp_path / 'boot.bin'
    m.copy_iso_file(tmp_path / 'game.iso', 'PSP_GAME/SYSDIR/BOOT.BIN', dst)
    assert dst.read_bytes() == prx()


@pytest.mark.parametrize('mapping', [
    {'disc/x': 'OTHER.BIN'}, {'other': 'BOOT.CFG'},
    {'disc/x': 'DATA/D0000000.BIN'}, {'disc/x': 'DATA/D0000001.BIN', 'disc/y': 'DATA/D0000001.BIN'},
])
def test_map_rejects_aliases_outside_wire_profile(mapping):
    m = api()
    with pytest.raises(ValueError): m.encode_pathmap(mapping)


def test_map_crc_limits_truncation_and_exact_utf8():
    m = api()
    good = m.encode_pathmap({'disc/\u65e5\u672c': 'DATA/D0000001.BIN'})
    assert m.decode_pathmap(good) == {'disc/\u65e5\u672c': 'DATA/D0000001.BIN'}
    for b in (good[:-1], good + b'x', good[:16]+bytes(4)+good[20:]):
        with pytest.raises(ValueError): m.decode_pathmap(b)
    with pytest.raises(ValueError): m.encode_pathmap({'x'*512: 'DATA/D0000001.BIN'})
    with pytest.raises(ValueError): m.encode_pathmap({'x%d'%i: 'DATA/D%07d.BIN'%(i+1) for i in range(4097)})


def test_pbp_requires_explicit_memory_request(tmp_path):
    m = api(); p = Pbp({'PARAM.SFO': make_sfo('T').build(), 'DATA.PSP': prx()})
    with pytest.raises(ValueError):
        m.build_iso(p.build(), [], tmp_path/'bad.iso', disc_id='P2RC00001', title='T', version='1.00', system_version='6.60')



def test_reserved_image_unwritten_ranges_remain_zero(tmp_path):
    m=api();path=tmp_path/'owned_candidate'
    with path.open('xb+') as f:
        m._reserve_image(f,8*1024*1024)
        f.seek(4*1024*1024);f.write(b'owned payload');f.flush()
        f.seek(0);assert f.read(4096)==bytes(4096)
        f.seek(8*1024*1024-4096);assert f.read(4096)==bytes(4096)
        assert f.seek(0,2)==8*1024*1024


def test_ntfs_reservation_preserves_complete_iso_bytes(tmp_path, monkeypatch):
    m=api();first=tmp_path/'first';second=tmp_path/'second';first.mkdir();second.mkdir()
    expected=build(first)['sha256']
    monkeypatch.setattr(m,'_reserve_image',lambda f,n:f.truncate(n))
    assert build(second)['sha256']==expected
    assert (first/'game.iso').read_bytes()==(second/'game.iso').read_bytes()


def test_reservation_falls_back_when_sparse_unsupported(tmp_path, monkeypatch):
    m=api()
    if m.os.name!='nt':pytest.skip('Windows filesystem capability fallback')
    import ctypes
    from unittest.mock import Mock
    call=Mock(return_value=0);kernel=Mock();kernel.DeviceIoControl=call
    monkeypatch.setattr(ctypes,'WinDLL',lambda *a,**k:kernel)
    with (tmp_path/'owned_candidate').open('xb+') as f:
        m._reserve_image(f,4096)
        f.seek(0);assert f.read()==bytes(4096)
    call.assert_called_once()
