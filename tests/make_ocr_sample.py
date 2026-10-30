"""Two small plan sets for testing schedules + linework text:
   schedule_text.pdf   - a structure schedule and the restraint table as real PDF text
   schedule_drawn.pdf  - the same sheets flattened to images (text is no longer text, like SHX linework)"""
import sys, os
from reportlab.pdfgen import canvas
import pypdfium2 as pdfium

W, H = 36 * 72, 24 * 72
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
from make_sample import table_grid, border, block


def schedule(c, x, y, title, rows):
    colw = [50, 230, 90, 70, 50]
    table_grid(c, x, y, colw, 20, [['NO.'], ['TYPE'], ['STATION'], ['OFFSET'], ['SIDE']], rows, '', hdr_lines=1)
    tw = sum(colw)
    c.setLineWidth(1)
    c.rect(x, y, tw, 24)
    c.setFont('Helvetica', 11)
    c.drawCentredString(x + tw / 2, y + 7, title)


def main(out_dir):
    p = os.path.join(out_dir, 'schedule_text.pdf')
    c = canvas.Canvas(p, pagesize=(W, H))
    border(c, 'WATER AND FORCE MAIN PLAN', 'C-6.0')
    schedule(c, 150, 1500, 'WATER STRUCTURE SCHEDULE', [
        ['101', '16" x 6" TEE', '52+19.0', '18.9', 'R'],
        ['102', '6" 90° BEND', '52+19.0', '16.1', 'R'],
        ['103', '6" GATE VALVE W/ C.I. BOX', '52+21.4', '16.3', 'R'],
        ['104', 'FIRE HYDRANT', '52+25.0', '16.5', 'R'],
        ['105', '16" GATE VALVE W/ C.I. BOX', '57+75.0', '21.5', 'R'],
        ['106', '16" x 12" REDUCER', '60+10.0', '21.0', 'R']])
    schedule(c, 150, 1250, 'FORCEMAIN STRUCTURE SCHEDULE', [
        ['10', '8" 11.25° BEND', '81+69.8', '38.8', 'L'],
        ['11', '8" 45° BEND', '83+53.1', '21.0', 'L'],
        ['12', '8" AIR RELEASE VALVE', '84+49.2', '24.8', 'L'],
        ['13', '8" PLUG', '86+00.0', '20.0', 'L']])
    c.showPage()
    border(c, 'UTILITY DETAILS', 'C-9.0')
    hdr = [['PIPE', 'SIZE'], ['11.25°', 'BEND'], ['22.5°', 'BEND'], ['45°', 'BEND'], ['90°', 'BEND'],
           ['PLUG', ''], ['VALVE', '']]
    rows = [['4', 3, 7, 13, 31, 70, 70], ['6', 5, 9, 18, 43, 99, 99], ['8', 6, 12, 23, 56, 129, 129],
            ['12', 8, 16, 32, 78, 182, 182], ['16', 10, 20, 41, 99, 233, 233]]
    table_grid(c, 150, 1500, [60, 70, 70, 70, 70, 70, 70], 22, hdr, rows, '', hdr_lines=2)
    c.rect(150, 1500, 480, 26)
    c.setFont('Helvetica', 11)
    c.drawCentredString(390, 1508, 'RESTRAINED JOINT TABLE - MINIMUM LENGTH TO BE RESTRAINED (FEET)')
    c.showPage()
    c.save()
    # flatten: every page becomes a picture, so there's no text left
    src = pdfium.PdfDocument(p)
    imgs = [src[i].render(scale=200 / 72).to_pil().convert('RGB') for i in range(len(src))]
    q = os.path.join(out_dir, 'schedule_drawn.pdf')
    c = canvas.Canvas(q, pagesize=(W, H))
    from reportlab.lib.utils import ImageReader
    for im in imgs:
        c.drawImage(ImageReader(im), 0, 0, W, H)
        c.showPage()
    c.save()


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else here)
