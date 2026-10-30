"""Make a small fake civil plan set for testing: two utility plan/profile sheets with fitting
callouts and a details sheet with two restrained joint tables (one gridded PVC table, one
gridless DIP table with a spanning group header)."""
import sys
from reportlab.lib.pagesizes import landscape
from reportlab.pdfgen import canvas

W, H = 36 * 72, 24 * 72


def block(c, x, y, lines, size=9, ang=0):
    c.saveState()
    c.translate(x, y)
    c.rotate(ang)
    c.setFont('Helvetica', size)
    for i, t in enumerate(lines):
        c.drawString(0, -i * size * 1.35, t)
    c.restoreState()


def border(c, title, num):
    c.setLineWidth(2)
    c.rect(36, 36, W - 72, H - 72)
    c.setFont('Helvetica-Bold', 18)
    c.drawString(W - 600, 70, title)
    c.drawString(W - 140, 70, num)


def sheet_plan1(c):
    border(c, 'UTILITY PLAN & PROFILE STA 10+00 TO 16+00', 'C-5.0')
    # plan view
    c.setLineWidth(3)
    c.line(200, 1300, 2300, 1300)
    block(c, 900, 1330, ['8" PVC WATER MAIN (C900 DR18)'], 10)
    block(c, 220, 1420, ['STA 10+00.00', 'CONNECT TO EX. 12" WM', 'INSTALL 12"x8" TAPPING SLEEVE & VALVE'])
    block(c, 520, 1250, ['STA 10+45.20', '(2) 8" 45° BENDS'])
    block(c, 900, 1250, ['STA 12+10.00', '8"x6" TEE', 'W/ 6" GATE VALVE'])
    block(c, 1200, 1250, ['STA 13+05.00', '8" 11-1/4° BEND'])
    block(c, 1500, 1250, ['STA 14+20.00', '8"x6" REDUCER'])
    block(c, 1800, 1420, ['STA 15+80.00', '6" GATE VALVE & PLUG'])
    block(c, 1100, 1450, ['FIRE HYDRANT ASSEMBLY', 'PER SJCUD DETAIL W-7'])
    block(c, 1350, 1450, ['1" WATER SERVICE W/ CAP'])
    # force main, rotated callouts
    c.line(300, 1000, 300, 1250)
    block(c, 260, 1010, ['4" PVC FORCE MAIN'], 10, 90)
    block(c, 340, 1020, ['STA 2+00.00', '(1) 4" 90° BEND'], 9, 90)
    block(c, 380, 1150, ['4" FM 22 1/2° BEND'], 9, 90)
    # profile view: repeats the tee callout at the same station
    c.setLineWidth(1)
    c.rect(200, 300, 2100, 500)
    block(c, 900, 760, ['STA 12+10.00', '8"x6" TEE', 'W/ 6" GATE VALVE'])
    block(c, 1250, 760, ['STA 13+50.00', '8" 45° V.B. (TYP. OF 2)'])
    block(c, 600, 640, ['STA 10+45.20', '(2) 8" 45° BENDS'])
    block(c, 1700, 640, ['4" FM 22 1/2° BEND'])          # no station, repeats the plan callout


def sheet_plan2(c):
    border(c, 'RECLAIMED WATER PLAN', 'C-5.1')
    c.setLineWidth(3)
    c.line(300, 1000, 2000, 1000)
    block(c, 700, 1030, ['6" DIP RECLAIMED WATER MAIN'], 10)
    block(c, 500, 940, ['STA 30+10.00', '6" 90° BEND'])
    block(c, 1100, 940, ['STA 31+75.00', '6" x 6" TEE'])
    block(c, 1700, 940, ['STA 33+00.00', '6" RW PLUG W/ 2" BLOW-OFF'])


def sheet_enlarged(c):
    border(c, 'ENLARGED WATER PLAN AT CUL-DE-SAC', 'C-5.2')
    c.setLineWidth(3)
    c.line(300, 900, 1400, 900)
    block(c, 500, 930, ['8" PVC WATER MAIN'], 10)
    block(c, 1100, 860, ['STA 15+80.0', '6" GATE VALVE & PLUG'])   # same fittings as C-5.0


def table_grid(c, x, y, colw, rowh, header, rows, title, hdr_lines=2):
    c.setFont('Helvetica-Bold', 11)
    c.drawString(x, y + 18, title)
    ncol = len(header)
    ht = rowh * hdr_lines
    tw = sum(colw)
    c.setLineWidth(1)
    total_h = ht + rowh * len(rows)
    c.rect(x, y - total_h, tw, total_h)
    cx = x
    for w in colw[:-1]:
        cx += w
        c.line(cx, y, cx, y - total_h)
    c.line(x, y - ht, x + tw, y - ht)
    for i in range(1, len(rows)):
        c.line(x, y - ht - i * rowh, x + tw, y - ht - i * rowh)
    c.setFont('Helvetica', 9)
    cx = x
    for w, hlines in zip(colw, header):
        for j, t in enumerate(hlines):
            c.drawCentredString(cx + w / 2, y - 14 - j * 12, t)
        cx += w
    for i, r in enumerate(rows):
        cx = x
        for w, v in zip(colw, r):
            c.drawCentredString(cx + w / 2, y - ht - i * rowh - rowh + 6, str(v))
            cx += w


def sheet_details(c):
    border(c, 'UTILITY DETAILS', 'C-9.0')
    hdr = [['PIPE', 'SIZE'], ['11 1/4°', 'BEND'], ['22 1/2°', 'BEND'], ['45°', 'BEND'], ['90°', 'BEND'],
           ['TEE', '(BRANCH)'], ['DEAD END', '/ VALVE'], ['REDUCER', '(LARGE SIDE)']]
    rows = [['4"', 3, 5, 9, 21, 33, 45, 'N/A'], ['6"', 4, 7, 13, 30, 47, 64, 31],
            ['8"', 5, 9, 17, 39, 61, 83, 30], ['10"', 6, 11, 20, 47, 74, 101, 29],
            ['12"', 7, 13, 24, 56, 87, 119, 30]]
    table_grid(c, 150, 1500, [60] + [70] * 7, 22, hdr, rows,
               'SJCUD RESTRAINED JOINT TABLE - PVC PIPE (MINIMUM RESTRAINED LENGTH IN FEET)', hdr_lines=3)
    # Gridless DIP table with a spanning header
    x0, y0 = 1000, 1500
    c.setFont('Helvetica-Bold', 11)
    c.drawString(x0, y0 + 18, 'RESTRAINED JOINT TABLE - DUCTILE IRON PIPE')
    c.setFont('Helvetica', 9)
    cols = [x0 + 30, x0 + 110, x0 + 180, x0 + 250, x0 + 320, x0 + 400, x0 + 480, x0 + 560]
    c.drawCentredString((cols[1] + cols[4]) / 2, y0 - 10, 'HORIZONTAL BENDS')
    for xx, t in zip(cols, ['NOM.', '11.25°', '22.5°', '45°', '90°', 'TEE', 'PLUG /', 'VALVE']):
        c.drawCentredString(xx, y0 - 26, t)
    for xx, t in zip(cols, ['SIZE', '', '', '', '', '', 'CAP', '']):
        if t:
            c.drawCentredString(xx, y0 - 38, t)
    data = [['4', 2, 4, 7, 16, 25, 34, 34], ['6', 3, 5, 10, 23, 36, 49, 49],
            ['8', 4, 7, 13, 30, 47, 64, 64], ['12', 5, 10, 18, 43, 67, 92, 92]]
    for i, r in enumerate(data):
        for xx, v in zip(cols, r):
            c.drawCentredString(xx, y0 - 60 - i * 16, str(v))
    block(c, 150, 1250, ['NOTES:', '1. ALL JOINTS WITHIN THE RESTRAINED LENGTH SHALL BE RESTRAINED.',
                         '2. 90° BEND AND 45° BEND FITTINGS SHALL BE MJ WITH RESTRAINT GLANDS.'], 9)


def main(out):
    c = canvas.Canvas(out, pagesize=(W, H))
    border(c, 'COVER SHEET', 'C-0.0')
    c.setFont('Helvetica-Bold', 40)
    c.drawString(400, 1000, 'SAMPLE SUBDIVISION - CONSTRUCTION PLANS')
    c.showPage()
    sheet_plan1(c)
    c.showPage()
    sheet_plan2(c)
    c.showPage()
    sheet_enlarged(c)
    c.showPage()
    sheet_details(c)
    c.showPage()
    c.save()


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'sample_plans.pdf')
