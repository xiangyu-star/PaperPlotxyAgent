import unittest

from tools.pdf_text_audit import suggest_text_move, _sat_overlap_depth


def box(x, y, w=5, h=5, vertical=False):
    return dict(bbox=(x, y, x+w, y+h), font_size=6, text="example",
                dir=(0, 1) if vertical else (1, 0),
                corners=[(x, y), (x+w, y), (x+w, y+h), (x, y+h)])


class LabelMoves(unittest.TestCase):
    def test_respects_neighbors_and_edges(self):
        label = box(4, 1, vertical=True)
        others = [box(0, 1), box(9, 1)]
        move = suggest_text_move(label, [label, *others], 16, 20)
        self.assertGreater(move["dy_pt"], 5)
        shifted = [(x+move["dx_pt"], y+move["dy_pt"]) for x, y in label["corners"]]
        self.assertTrue(all(_sat_overlap_depth(shifted, b["corners"]) <= 0 for b in others))
        self.assertEqual(label["bbox"], (4, 1, 9, 6))

    def test_clipping_and_impossible_layout(self):
        label = box(-1, 3)
        self.assertGreater(suggest_text_move(label, [label], 20, 20)["dx_pt"], 1)
        self.assertIsNone(suggest_text_move(label, [label], 4, 4))
