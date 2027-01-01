import tempfile
import unittest
from pathlib import Path

from pipeline.flow import reserve, release, workspace


class Flow(unittest.TestCase):
    def test_worktree_requires_both_need_and_space(self):
        self.assertEqual(workspace('experiment', 200, 100, 50, 30, 0, 1), 'ISOLATE')
        self.assertEqual(workspace('experiment', 170, 100, 50, 30, 0, 1), 'WAIT')
        self.assertEqual(workspace('experiment', 200, 100, 50, 30, 1, 1), 'WAIT')
        self.assertEqual(workspace('experiment', 200, 0, 50, 30, 0, 1), 'WAIT')
        self.assertEqual(workspace('ordinary', 200, 1, 50, 30, 0, 1), 'ISOLATE')
        self.assertEqual(workspace('ordinary', 200, 1, 50, 30, 1, 1), 'WAIT')
        self.assertEqual(workspace('assigned', 200, 1, 50, 30, 1, 1), 'WAIT')
        self.assertEqual(workspace('conflict', 200, 1, 50, 30, 0, 1), 'WAIT')

    def test_locks(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'locks.db'
            reserve(db, 'a', ['camera'], ['Source/View'], ['build'], 3)
            for tags, paths, resources in [(['camera'], ['Other'], []),
                                           (['ui'], ['source/view/a.cpp'], []),
                                           (['ui'], ['Other'], ['build']),
                                           ([], ['Other'], [])]:
                with self.assertRaises(ValueError):
                    reserve(db, 'b', tags, paths, resources, 3)
            reserve(db, 'c', ['ui'], ['Other'], [], 3)
            release(db, 'a')
            reserve(db, 'b', ['camera'], ['Source/View'], ['build'], 3)
