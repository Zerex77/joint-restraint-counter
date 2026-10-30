"""Excel export of the restraint quantities."""
import io
import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import vocab

HEAD = PatternFill('solid', fgColor='1F3A5F')
SUB = PatternFill('solid', fgColor='DCE6F1')
THIN = Side(style='thin', color='B7B7B7')
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _table(ws, r0, headers, rows, widths=None):
    for j, h in enumerate(headers, 1):
        c = ws.cell(r0, j, h)
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = HEAD
        c.alignment = Alignment(wrap_text=True, vertical='center', horizontal='center')
        c.border = BOX
    for i, row in enumerate(rows, 1):
        for j, v in enumerate(row, 1):
            c = ws.cell(r0 + i, j, v)
            c.border = BOX
            c.alignment = Alignment(vertical='top', wrap_text=isinstance(v, str) and len(v) > 30)
    if widths:
        for j, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(j)].width = w
    return r0 + len(rows) + 1


def workbook(project, result, sets, settings, fits, table_info=None):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws['A1'] = 'Joint Restraint Quantities'
    ws['A1'].font = Font(bold=True, size=14)
    ws['A2'] = f"{project}   |   {datetime.date.today():%m/%d/%Y}"
    ws['A3'] = ('Count method: ' + ('conservative, ceil(L / pipe length) pipe joints per leg'
                                    if result['method'] != 'strict' else
                                    'strict, only pipe joints closer than L to the fitting'))
    if table_info:
        ws['A4'] = 'Restrained joint table: ' + ' | '.join(table_info['lines'])
        ws['A4'].font = Font(bold=True, color='18794E' if table_info.get('ok') else 'C00000')
    rows = [[r['line'], f"{r['size']}\"", r['mj'], r['bell'], r['total'], r['lf']] for r in result['summary']]
    t = result['totals']
    rows.append(['TOTAL', '', t['mj'], t['bell'], t['total'], t['lf']])
    end = _table(ws, 5, ['Utility line', 'Size', 'Fitting joint restraints (MJ glands) EA',
                         'Pipe joint restraints (bell) EA', 'Total restraints EA', 'Restrained pipe LF'],
                 rows, [20, 9, 20, 20, 16, 16])
    for j in range(1, 7):
        ws.cell(end - 1, j).font = Font(bold=True)
        ws.cell(end - 1, j).fill = SUB
    r = end + 1
    ws.cell(r, 1, 'Line settings').font = Font(bold=True)
    r += 1
    for line, cfg in settings.get('lines', {}).items():
        s = sets.get(cfg.get('set'))
        ws.cell(r, 1, line)
        ws.cell(r, 2, f"table: {s['name'] if s else '(none)'}, pipe length {cfg.get('joint_len', 20)} ft")
        r += 1
    if result['missing']:
        r += 1
        ws.cell(r, 1, 'Fittings with no table value (fitting joints counted, pipe joints not):').font = Font(bold=True, color='C00000')
        for m in result['missing']:
            r += 1
            ws.cell(r, 1, m)
    r += 2
    if result.get('net_overlaps', True):
        ws.cell(r, 1, f"Overlapping restrained lengths netted out by station: {result.get('overlap_removed', 0)} "
                      f"pipe joints that would have been counted twice were removed (see Overlaps sheet).")
        if result.get('no_station'):
            r += 1
            ws.cell(r, 1, f"{result['no_station']} counted fitting(s) have no station, so they couldn't be checked "
                          f"for overlap and are counted on their own.")
    else:
        ws.cell(r, 1, 'Overlapping restrained lengths were NOT netted out; the pipe joint count runs high '
                      'where fittings sit within L of each other.')
    r += 1
    ws.cell(r, 1, 'Duplicate callouts (same fitting at the same station on plan, profile or another sheet) '
                  'are left out; see the Counted column on the All callouts sheet.')

    ws2 = wb.create_sheet('Fittings')
    rows = [[d['id'], d['sheet'] or d['page'], d['page'], d['station'], d['line'], d['fitting'], d['qty'],
             d['table'], d['joint_len'], d['legs'], d['mj'], d['bell'], d['lf'], d['notes']] for d in result['detail']]
    _table(ws2, 1, ['#', 'Sheet', 'PDF page', 'Station', 'Line', 'Fitting', 'Qty', 'Table', 'Pipe length ft',
                    'Restrained legs', 'Fitting joint restraints', 'Pipe joint restraints', 'Restrained LF', 'Notes'],
           rows, [5, 8, 7, 11, 15, 30, 5, 13, 8, 46, 10, 10, 10, 40])
    ws2.freeze_panes = 'A2'

    wso = wb.create_sheet('Overlaps')
    rows = []
    for g in result.get('overlaps', []):
        sizes = ', '.join(f"{k}\": -{v['bell']} jts, -{v['lf']:g} LF" for k, v in g['by_size'].items())
        rows.append([g['line'], g['alignment'], f"{g['start']} to {g['end']}", g['fittings'], g['alone'], g['netted'],
                     g['removed'], g['lf_removed'], sizes, '\n'.join(g['spans'])])
    _table(wso, 1, ['Line', 'Alignment', 'Stations', 'Fittings', 'Pipe joints counted separately',
                    'Pipe joints counted once', 'Removed', 'LF removed', 'By size', 'Where'],
           rows or [['No overlapping restrained lengths found', '', '', '', '', '', '', '', '', '']],
           [15, 15, 22, 9, 14, 14, 10, 10, 30, 90])

    ws3 = wb.create_sheet('All callouts')
    rows = [[f['id'], f.get('sheet') or '', f['page'] + 1, f.get('station', ''), f['line'], f.get('alignment', ''),
             vocab.FIT_LABEL.get(f['kind'], f['kind']), f['size'] or '', f.get('size2') or '', f['qty'],
             'yes' if f['include'] else 'no', ' '.join(f['text'].split()), '; '.join(f['flags'])] for f in fits]
    _table(ws3, 1, ['#', 'Sheet', 'PDF page', 'Station', 'Line', 'Alignment', 'Fitting', 'Size', 'Size 2', 'Qty', 'Counted',
                    'Callout text', 'Flags'], rows, [5, 8, 7, 11, 15, 15, 22, 6, 6, 5, 8, 50, 50])
    ws3.freeze_panes = 'A2'

    for sid, s in sets.items():
        ws4 = wb.create_sheet(('Table ' + s['name'])[:31])
        kinds = [k for k, _ in vocab.KINDS if s['data'].get(k)]
        keys = sorted({key for k in kinds for key in s['data'][k]},
                      key=lambda x: [float(v) for v in x.split('x')])
        rows = [[key + '"'] + [s['data'][k].get(key, '') for k in kinds] for key in keys]
        end = _table(ws4, 1, ['Size'] + [vocab.KIND_LABEL[k] + ' (ft)' for k in kinds], rows, [9] + [14] * len(kinds))
        orig = s.get('orig') or {}
        hl = PatternFill('solid', fgColor='FFF2CC')
        for i, key in enumerate(keys):
            for j, k in enumerate(kinds):
                if orig.get(k, {}).get(key) != s['data'][k].get(key):
                    ws4.cell(2 + i, 2 + j).fill = hl
        note = ('Values read from the plans.' if s.get('orig') and not s.get('edits') else
                'Entered by hand, not read from the plans.' if not s.get('orig') else
                'Yellow cells were changed from the plans: ' + '; '.join(s['edits']))
        ws4.cell(end + 1, 1, note).font = Font(italic=True, color='C00000' if s.get('edits') or not s.get('orig') else '18794E')
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
