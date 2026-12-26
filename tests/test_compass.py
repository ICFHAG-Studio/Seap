import unittest
from pipeline.compass import parse, compare

TABLE = r"""| Task domain | Required | Main Implementation area | Tags |
| --- | --- | --- | --- |
| Camera | `view.md` | `Public\|Private` | camera, pawn |
| Zoom | `zoom.md` | Private | pawn |
| Building | `world.md` | Buildings | buildings |
"""


class CompassTests(unittest.TestCase):
    def test_conflict(self):
        rows = parse(TABLE)
        self.assertEqual(compare(rows[:1], rows[1:2]), ('WAIT', ['pawn']))

    def test_disjoint(self):
        rows = parse(TABLE)
        self.assertEqual(compare(rows[:1], rows[2:]), ('NO_TAG_CONFLICT', []))
        self.assertEqual(rows[0].area, '`Public|Private`')
        self.assertEqual(rows[0].required, '`view.md`')

    def test_multidomain(self):
        rows = parse(TABLE)
        self.assertEqual(compare(rows[1:], rows[:1]), ('WAIT', ['pawn']))

    def test_incomplete(self):
        rows = parse('| Task domain | Required | Main Implementation area |\n|---|---|---|\n| A | a | x |')
        self.assertEqual(compare(rows, rows), ('UNRESOLVED', []))
        self.assertEqual(compare([], rows), ('UNRESOLVED', []))
        mixed = parse(TABLE.replace('buildings |', ' |'))
        self.assertEqual(compare(mixed[:1], mixed[1:]), ('UNRESOLVED', []))

    def test_invalid(self):
        for text in ('', TABLE.replace('camera, pawn', 'camera,,pawn'),
                     TABLE.replace('buildings |', 'buildings | extra |'),
                     TABLE.replace('Zoom', 'Camera'), TABLE + '\n' + TABLE,
                     TABLE.replace('Tags |', 'Tag |'), TABLE.replace('pawn |', 'Pawn |')):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse(text)
