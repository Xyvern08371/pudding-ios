"""Generate Xiaomi 17 (pudding) SM8850 ADSP audio graph headers from Mi_acdb_cal.acdb.

Unlike Xiaomi 17 Pro Max (popsicle, 3 speakers -> tag 0xc0000004 key [3]),
Xiaomi 17 (pudding) has 2 speakers (qcom,tdm-max-slots = <2>). If tag 0xc0000004
lacks key [3], fall back to [2] (or [1] / first available row) so MODULE_ID_TDM_SINK
(0x4023) receives its hardware interface configuration and APM_CMD_GRAPH_START succeeds.
"""
import os
from pathlib import Path
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
AUDIO_TOOLS = HERE.parent / 'refs/ios-hyper/tools/ios-hyper/audio'
ACDB_ROOT = HERE / 'out/acdb'
OUT_AUD = HERE / 'out/audio'

sys.path.insert(0, str(AUDIO_TOOLS))
from acdb import load, chunks
from acdbgraph import GKV, find_gkv, sg_list
from acdbsg import sg_records, PIDS
from acdbcal import sg_cal_tables, ckv_table, cal_params
from acdbtag import tags_of, tag_rows, tag_params
import acdbopen


def build_pudding_spk_header(out_path: Path, drop=(0x45b4,)):
    data = load(str(ACDB_ROOT), 'odm/etc/acdbdata/Mi/Mi_acdb_cal.acdb')
    _, _, cs = chunks(data)
    sgl, sgprop = find_gkv(data, cs, GKV)
    graph = sg_list(data, cs, sgl)
    recs = sg_records(data, cs, sgprop)

    blob, parts = b'', []
    for sg, _ in graph:
        b = acdbopen.sg_blob(recs[sg][1], drop)
        parts.append((sg, 0, len(blob) // 4, len(b) // 4))
        blob += b
    for sg, dsts in graph:
        for d in dsts:
            b = acdbopen.conn_blob(data, cs, sg, d)
            parts.append((sg, d, len(blob) // 4, len(b) // 4))
            blob += b

    params = []
    tags_map = dict(acdbopen.TAGS)
    for sg, _ in graph:
        for cakt, cdlu in sg_cal_tables(data, cs, sg):
            keys, rows = ckv_table(data, cs, cakt, cdlu)
            if any(k not in acdbopen.CKV for k in keys):
                continue
            for r in rows:
                if list(r[:len(keys)]) == [acdbopen.CKV[k] for k in keys]:
                    params += cal_params(data, cs, r[len(keys)], r[len(keys) + 1])
        for tag, lut in tags_of(data, cs, sg):
            want = tags_map.get(tag)
            if want is None:
                continue
            nk, rows = tag_rows(data, cs, lut)
            matched = [r for r in rows if list(r[:nk]) == want]
            if not matched and rows:
                avail = [list(r[:nk]) for r in rows]
                print(f'  [pudding] sg {sg:#x} tag {tag:#x}: want {want} not found; available={avail}')
                chosen = None
                if tag == 0xc0000004:
                    for cand in ([2], [1], [4]):
                        c_rows = [r for r in rows if list(r[:nk]) == cand]
                        if c_rows:
                            chosen = c_rows
                            print(f'  [pudding] sg {sg:#x} tag {tag:#x}: using fallback key {cand}')
                            break
                if chosen is None:
                    chosen = [rows[0]]
                    print(f'  [pudding] sg {sg:#x} tag {tag:#x}: using first row {list(rows[0][:nk])}')
                matched = chosen
            else:
                print(f'  [pudding] sg {sg:#x} tag {tag:#x}: matched {want} ({len(matched)} row(s))')
            for r in matched:
                tparams = tag_params(data, cs, r[nk], r[nk + 1])
                for iid, pid, p in tparams:
                    w = struct.unpack_from(f'<{min(len(p)//4, 8)}I', p)
                    print(f'    tag {tag:#x} -> iid {iid:#x} pid {pid:#x} ({len(p)}B): ' + ' '.join(f'{x:08x}' for x in w))
                params += tparams

    cfg = b''
    kept_n = 0
    for iid, pid, p in params:
        if iid in drop:
            continue
        if pid == 0x08001026 and iid in acdbopen.DISABLE:
            p = struct.pack('<I', 0)
        if iid == 0x4023 and pid == 0x0800101b and len(p) == 28:
            # Align TDM frame slots to 4x32-bit (6.144 MHz) to match sm8850_dsp.c TDM_BIT_CLOCK
            # and cs35l43.c REFCLK_INPUT (0x28 = 6.144 MHz), keeping active_slot_mask=0x3 (2 speakers).
            w = list(struct.unpack('<7I', p))
            if w[4] == 0x00200002:
                w[4] = 0x00200004
                p = struct.pack('<7I', *w)
                print('  [pudding] patched 0x4023 0x0800101b nslots 2 -> 4 (0x00200004, 6.144 MHz)')
        cfg += struct.pack('<4I', iid, pid, len(p), 0) + acdbopen.pad8(p)
        kept_n += 1

    words = struct.unpack(f'<{len(blob) // 4}I', blob)
    cw = struct.unpack(f'<{len(cfg) // 4}I', cfg)
    with out_path.open('w') as f:
        f.write('/* APM_CMD_GRAPH_OPEN payload for pudding speaker low-latency playback (gen_pudding_audio_headers.py).\n'
                f' * Subgraphs: {" ".join(hex(s) for s, _ in graph)} */\n')
        f.write(f'static const uint32_t adsp_spk_graph_open[{len(words)}] = {{\n')
        for i in range(0, len(words), 8):
            f.write('\t' + ', '.join(f'0x{w:08x}' for w in words[i:i + 8]) + ',\n')
        f.write('};\n')
        f.write('/* APM_CMD_SET_CFG payload with pudding tag fallback */\n')
        f.write(f'static const uint32_t adsp_spk_graph_cfg[{len(cw)}] = {{\n')
        for i in range(0, len(cw), 8):
            f.write('\t' + ', '.join(f'0x{w:08x}' for w in cw[i:i + 8]) + ',\n')
        f.write('};\n')
        f.write('static const struct { uint32_t subgraph, to, at, words; } '
                f'adsp_spk_graph_parts[{len(parts)}] = {{\n')
        for p in parts:
            f.write(f'\t{{ 0x{p[0]:08x}, 0x{p[1]:08x}, {p[2]}, {p[3]} }},\n')
        f.write('};\n')
    print(f'Wrote {out_path.name}: OPEN={len(blob)}B, CFG={len(cfg)}B ({kept_n} params)')


def main():
    OUT_AUD.mkdir(parents=True, exist_ok=True)
    build_pudding_spk_header(OUT_AUD / 'sm8850_adsp_graph.h')

    tool = str(AUDIO_TOOLS / 'acdbopen.py')
    others = [
        ('rec', 'A3000000=A3000004,AB000000=1,AD000000=AD000200,B1000000=B1000001'),
        ('vrx', 'A1000000=A1000010,A2000000=A2000004,AC000000=AC000005,AF000000=AF000001,B3000000=B3000001'),
        ('vtx', 'A3000000=A3000004,AD000000=AD000009,B1000000=B1000007,B3000000=B3000001'),
    ]
    for name, gkv in others:
        env = dict(os.environ, HAKIOS_GRAPH=name, HAKIOS_GKV=gkv)
        subprocess.run([sys.executable, '-I', tool, str(ACDB_ROOT), str(OUT_AUD / f'{name}.h')], env=env, check=True)
    os.replace(OUT_AUD / 'rec.h', OUT_AUD / 'sm8850_adsp_graph_rec.h')
    (OUT_AUD / 'sm8850_adsp_voice.h').write_text(
        '/* pudding call graphs generated by acdbopen.py */\n'
        + (OUT_AUD / 'vrx.h').read_text()
        + (OUT_AUD / 'vtx.h').read_text()
    )
    (OUT_AUD / 'vrx.h').unlink()
    (OUT_AUD / 'vtx.h').unlink()


if __name__ == '__main__':
    main()
