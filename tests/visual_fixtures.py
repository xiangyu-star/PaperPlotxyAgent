"""Mock the judge's observations independently of any points or pass verdict."""
from tools.visual_rubric import CATEGORY


def review_answer(*, changes=None, **fields):
    checks = dict.fromkeys(CATEGORY, "met")
    checks.update(changes or {})
    return dict({
        "checks": checks,
        "evidence": {
            "layout": "At equal width the central panel fills the same area.",
            "layers": "Both panels keep the group marks in front of the guides.",
            "color": "The darker group retains distinct edges on the right.",
            "type": "Names face the same direction at the outer margin.",
            "annotations": "The keys and symbols match their groups on both sides.",
            "axes": "Ticks and strokes in the lower half are equally readable.",
            "finish": "All four canvas edges are clear in both previews.",
        },
        "reference_extent": "complete",
        "blocking_defects": [],
        "minor_polish": [],
        "expected_data_differences": [],
    }, **fields)


def defect(check, region="H2"):
    return dict(criterion=check, region=region, reference_observation="Two visible marks",
                generated_observation="Only one mark is present", reader_impact="The second group is hidden",
                fix_instruction="Restore the missing layer")
