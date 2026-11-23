"""Check printable review marks against pixels in the displayed, cropped PDF page."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

import fitz
from PIL import Image, ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drawings import annotate_sheets, make_outputs, sha
from callouts import Paper, note_font


def display(page):
    pix = page.get_pixmap(colorspace=fitz.csRGB, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def ink(image, color):
    red, green, blue = image.convert("RGB").split()
    primary, opposite = (red, blue) if color == "red" else (blue, red)
    bright = primary.point(lambda value: 255 if value > 140 else 0)
    dark = ImageChops.lighter(opposite, green).point(lambda value: 255 if value < 100 else 0)
    return ImageChops.multiply(bright, dark)


class RotatedReviewDrawingTest(TestCase):
    def test_downloaded_cloud_surrounds_visible_source_on_rotated_crop(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            clean = folder / "drawings.pdf"
            rotations = [90, 270]
            crop = fitz.Rect(80, 55, 530, 410)
            with fitz.open() as doc:
                for angle in rotations:
                    page = doc.new_page(width=640, height=540)
                    page.draw_rect((165, 132, 241, 183), color=(0, 0, 1), fill=(0, 0, 1))
                    page.set_cropbox(crop)
                    page.set_rotation(angle)
                doc.save(clean)

            expected = []
            anchors = []
            with fitz.open(clean) as doc:
                for page in doc:
                    # Read the blue object as the browser sees it, independently of
                    # the coordinate transformation used to draw the red cloud.
                    image = display(page)
                    left, top, right, bottom = ink(image, "blue").getbbox()
                    target = (left - 12, top - 12, right + 12, bottom + 12)
                    expected.append(target)
                    bounds = [value / size for value, size in zip(target, image.size * 2)]
                    anchors.append({"page": page.number + 1, "bounds": bounds})

            sentence = "二层西侧窗与边梁冲突，请协调梁窗标高。"
            catalog = {"sha256": sha(clean), "sheets": [
                {"number": "建施-01", "title": "西立面"}, {"number": "结施-01", "title": "二层梁图"},
            ]}
            issue = {"id": "XT-01", "title": sentence, "disciplines": ["architecture", "structure"], "anchors": anchors}
            make_outputs({"files": [], "projectName": "定位测试"}, catalog, [issue], folder)
            self.assertEqual(sha(clean), catalog["sha256"])

            with fitz.open(folder / "marked.pdf") as marked:
                for page, angle, (x0, y0, x1, y1) in zip(marked, rotations, expected):
                    with self.subTest(rotation=angle):
                        self.assertEqual(page.rotation, angle)
                        self.assertEqual(page.cropbox, crop)
                        mask = ink(display(page), "red")
                        # Each scalloped side must span its expected edge. Exclude
                        # the corners and allow a small radius for curve and stroke.
                        for y in (y0, y1):
                            xs, _ = mask.crop((x0 + 7, y - 5, x1 - 7, y + 5)).getprojection()
                            self.assertGreater(sum(bool(x) for x in xs) / len(xs), .95)
                        for x in (x0, x1):
                            _, ys = mask.crop((x - 5, y0 + 7, x + 5, y1 - 7)).getprojection()
                            self.assertGreater(sum(bool(y) for y in ys) / len(ys), .95)
                        self.assertIn("XT-01", page.get_text())

            with fitz.open(folder / "report.pdf") as report:
                text = "".join(page.get_text() for page in report)
                self.assertIn(sentence, "".join(text.split()))
                photos = [image for page in report for image in page.get_image_info(xrefs=True)]
                self.assertEqual(len(photos), len(anchors))
                for photo in photos:
                    pix = fitz.Pixmap(report, photo["xref"])
                    bitmap = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    self.assertIsNotNone(ink(bitmap, "blue").getbbox())


class NearbyNoteTest(TestCase):
    def test_extended_paper_hides_ink_beyond_the_original_crop(self):
        with fitz.open() as doc:
            notes = {}
            for number, angle in enumerate((0,90,180,270)):
                p = doc.new_page(width=520,height=450)
                p.draw_rect(p.rect,color=None,fill=(.35,.35,.35))
                p.set_cropbox(fitz.Rect(65,50,405,320))
                p.set_rotation(angle)
                notes[number] = [({"bounds":[.35,.3,.5,.55]},"A-01","梁窗标高冲突。")]
            original_widths = [p.rect.width for p in doc]
            annotate_sheets(doc,notes)
            for p, original_width in zip(doc,original_widths):
                with self.subTest(rotation=p.rotation):
                    self.assertGreater(p.rect.width,original_width)
                    img = display(p)
                    self.assertAlmostEqual(img.getpixel((10,10))[0],89,delta=2)
                    self.assertEqual(img.getpixel((int(original_width)+3,8)),(255,255,255))
                    self.assertIn("梁窗标高冲突。",p.get_text().replace("\n",""))

    def test_small_white_pocket_reduces_the_font_and_keeps_the_sentence(self):
        text = "二、三层3-1轴西侧六樘窗与KL1边梁竖向重叠350 mm，请协调梁窗标高。"
        font = note_font("F-001"+text)
        with fitz.open() as doc:
            p = doc.new_page(width=600,height=420)
            p.draw_rect(p.rect,color=None,fill=(.6,.6,.6))
            pocket = fitz.Rect(180,130,330,168)
            p.draw_rect(pocket,color=None,fill=(1,1,1))
            cloud = fitz.Rect(150,130,172,200)
            paper = Paper(p,[cloud])
            note = paper.place(cloud,"F-001",text,font)
            self.assertTrue(pocket.contains(note.box))
            self.assertTrue(6 <= note.size < 9)
            self.assertEqual(p.rect.width,paper.extent)
            self.assertEqual("".join(note.lines[1:]).replace(" ",""),text.replace(" ",""))
            self.assertTrue(cloud.contains(note.tip))
            selected = [.26,.36]
            self.assertEqual(paper.target(cloud,selected),fitz.Point(156,151.2))


if __name__ == "__main__":
    main()
