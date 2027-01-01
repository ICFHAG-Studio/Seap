import unittest
from pipeline.compass import parse, compare

TABLE = r"""| Task domain | Required | Main Implementation area | Tags | Paths | Depends | Resources |
| --- | --- | --- | --- | --- | --- | --- |
| Camera | `view.md` | `Public\|Private` | camera, pawn | src/View | | build |
| Zoom | `zoom.md` | Private | pawn | src/Zoom | Camera | |
| Building | `world.md` | Buildings | buildings | src/Buildings | | |
"""


class CompassTests(unittest.TestCase):
    def test_conflict(self):
        rows = parse(TABLE)
        self.assertEqual(compare(rows[:1], rows[1:2]), ('WAIT', ['pawn']))
        self.assertEqual(compare(rows[:1], rows[1:2], isolated=True), ('REVIEW_OVERLAP', ['pawn']))
        self.assertEqual(compare([], rows, isolated=True), ('UNRESOLVED', []))

    def test_disjoint(self):
        rows = parse(TABLE)
        self.assertEqual(compare(rows[:1], rows[2:]), ('NO_TAG_CONFLICT', []))
        self.assertEqual(rows[0].area, '`Public|Private`')
        self.assertEqual(rows[0].required, '`view.md`')

    def test_multidomain(self):
        rows = parse(TABLE)
        self.assertEqual(compare(rows[1:], rows[:1]), ('WAIT', ['pawn']))

    def test_incomplete(self):
        rows = parse(TABLE.replace('buildings |', ' |'))
        self.assertEqual(compare(rows, rows), ('UNRESOLVED', []))
        self.assertEqual(compare([], rows), ('UNRESOLVED', []))
        mixed = parse(TABLE.replace('buildings |', ' |'))
        self.assertEqual(compare(mixed[:1], mixed[1:]), ('UNRESOLVED', []))

    def test_invalid(self):
        for width in (3, 4, 5, 6):
            with self.assertRaises(ValueError):
                parse('\n'.join('|'.join(row.split('|')[:width+1]) + '|' for row in TABLE.replace(r'\|', '').splitlines()))
        for text in ('', TABLE.replace('src/Zoom', '../outside'), TABLE.replace('| Camera | |', '| Missing | |'), TABLE.replace('camera, pawn', 'camera,,pawn'),
                     TABLE.replace('buildings |', 'buildings | extra |'),
                     TABLE.replace('Zoom', 'Camera'), TABLE + '\n' + TABLE,
                     TABLE.replace('Tags |', 'Tag |'), TABLE.replace('pawn |', 'Pawn |')):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse(text)
