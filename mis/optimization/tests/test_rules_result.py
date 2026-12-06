"""Kết quả bộ tối ưu (`optimization/rules/result.py`, story 7.3 phần A): Python thuần.

Chuẩn hóa và digest, kiểm cấu trúc theo loại job, đánh giá cộng dồn `placements`,
đánh giá chuỗi `moves` (đạt, một bước vi phạm, luật riêng của chuỗi).
"""

from __future__ import annotations

from mis.optimization.rules import result
from mis.optimization.rules.job import JobKind
from mis.optimization.tests.helpers import MAX_VGM_KG
from mis.optimization.tests.helpers import S
from mis.optimization.tests.helpers import gp
from mis.optimization.tests.helpers import occupied
from mis.optimization.tests.helpers import yard

A = "TCXU0759543"
B = "MSCU1234565"
IDS = {A: 1, B: 2}


def test_normalize_and_digest_ignore_spacing_and_case():
    raw = {"placements": [{"container_number": "tcxu 075954 3", "slot": " f2-5-1-1"}]}
    clean = {"placements": [{"container_number": A, "slot": "F2-5-1-1"}]}

    assert result.normalize(raw) == clean
    assert result.normalize({**raw, "moves": None}) == clean
    assert result.digest(result.normalize(raw)) == result.digest(clean)
    assert result.digest(clean) != result.digest({"placements": []})
    # Ô sai dạng giữ nguyên (đã bỏ khoảng trắng) để kiểm cấu trúc báo lỗi.
    assert result.normalize({"placements": [{"container_number": A, "slot": " x "}]})[
        "placements"
    ][0]["slot"] == "x"


def test_structure_of_placements():
    projection = yard()

    def errors(body, kind=JobKind.SINGLE):
        return result.structure_errors(
            kind,
            result.normalize(body),
            place_numbers=IDS.keys(),
            projection=projection,
        )

    assert errors({"placements": []}) == {}
    assert errors({"placements": [{"container_number": A, "slot": "F2-5-1-1"}]}) == {}
    assert set(errors({})) == {"placements"}
    assert set(errors({"placements": [], "moves": []})) == {"moves"}
    assert set(
        errors(
            {
                "placements": [
                    {"container_number": "ABCU0000000", "slot": "F2-5-1-1"},
                    {"container_number": A, "slot": "F2-99-1-1"},
                    {"container_number": A, "slot": "Z"},
                ],
            },
            JobKind.VESSEL_BATCH,
        ),
    ) == {
        "placements[0].container_number",
        "placements[1].slot",
        "placements[2].container_number",
        "placements[2].slot",
    }


def test_structure_of_moves():
    projection = yard()

    def errors(body):
        return result.structure_errors(
            JobKind.RESHUFFLE,
            result.normalize(body),
            place_numbers=IDS.keys(),
            projection=projection,
        )

    good = {
        "seq": 1,
        "container_number": A,
        "from_slot": "F5-31-2-3",
        "to_slot": "F5-40-1-1",
    }
    other = {
        "seq": 2,
        "container_number": B,
        "from_slot": "F5-31-2-2",
        "to_slot": "F5-40-1-2",
    }
    assert errors({"moves": [good, other]}) == {}
    # Phải dời đủ mọi container phía trên.
    assert errors({"moves": [good]}) == {
        "moves": [result.MOVES_INCOMPLETE.format(numbers=B)],
    }
    assert set(errors({})) == {"moves"}
    assert set(errors({"moves": []})) == {"moves"}
    assert set(errors({"moves": [good, other], "placements": []})) == {"placements"}
    assert set(
        errors(
            {
                "moves": [
                    good,
                    {**good, "container_number": B},
                    {**good, "seq": 0, "container_number": B, "to_slot": "F5-31-2-3"},
                ],
            },
        ),
    ) == {
        "moves[1].seq",
        "moves[2].seq",
        "moves[2].container_number",
        "moves[2].to_slot",
    }


def test_placements_are_evaluated_cumulatively():
    projection = yard([occupied("F2-6-1-1", gp(9))])
    facts = {1: gp(1), 2: gp(2)}

    evaluation = result.evaluate_placements(
        projection,
        [
            {"container_number": A, "slot": "F2-5-1-1"},
            {"container_number": B, "slot": "F2-5-1-1"},
        ],
        container_ids=IDS,
        facts=facts,
        max_vgm_kg=MAX_VGM_KG,
    )

    assert evaluation.to_json()["accepted"] == [
        {"container_number": A, "slot": "F2-5-1-1"},
    ]
    [rejected] = evaluation.to_json()["rejected"]
    assert rejected["container_number"] == B
    assert [item["code"] for item in rejected["hc_violations"]] == ["HC-1"]
    assert [(item.container_id, item.slot) for item in evaluation.accepted] == [
        (1, S("F2-5-1-1")),
    ]
    # Bãi đầu vào không đổi.
    assert S("F2-5-1-1") not in projection.claims


def test_placement_without_facts_is_rejected_as_unknown():
    evaluation = result.evaluate_placements(
        yard(),
        [
            {"container_number": A, "slot": "F2-5-1-1"},
            {"container_number": B, "slot": "F2-5-1-2"},
        ],
        container_ids=IDS,
        facts={1: gp(1)},
        max_vgm_kg=MAX_VGM_KG,
    )

    assert [item.container_id for item in evaluation.accepted] == [1]
    [rejected] = evaluation.to_json()["rejected"]
    assert rejected["container_number"] == B
    assert [item["code"] for item in rejected["hc_violations"]] == [
        result.CONTAINER_UNKNOWN,
    ]


def test_chain_whose_retrieve_container_is_gone_is_rejected_whole():
    evaluation = result.evaluate_moves(
        stack_yard(),
        moves((1, A, "F5-31-2-3", "F5-40-1-1"), (2, B, "F5-31-2-2", "F5-40-1-2")),
        container_ids=IDS,
        retrieve_slot=None,
        max_vgm_kg=MAX_VGM_KG,
        retrieve_missing=True,
    )

    assert evaluation.accepted == ()
    assert [
        [item["code"] for item in entry["hc_violations"]]
        for entry in evaluation.to_json()["rejected"]
    ] == [[result.RETRIEVE_NOT_IN_YARD], [result.RETRIEVE_NOT_IN_YARD]]


def stack_yard():
    return yard(
        [
            occupied("F5-31-2-1", gp(3)),
            occupied("F5-31-2-2", gp(2)),
            occupied("F5-31-2-3", gp(1)),
        ],
    )


def moves(*steps):
    return [
        {"seq": seq, "container_number": number, "from_slot": src, "to_slot": dst}
        for seq, number, src, dst in steps
    ]


def test_chain_is_evaluated_in_seq_order():
    evaluation = result.evaluate_moves(
        stack_yard(),
        moves((2, B, "F5-31-2-2", "F5-40-1-2"), (1, A, "F5-31-2-3", "F5-40-1-1")),
        container_ids=IDS,
        retrieve_slot=S("F5-31-2-1"),
        max_vgm_kg=MAX_VGM_KG,
    )

    assert [(item.container_id, item.seq) for item in evaluation.accepted] == [
        (1, 1),
        (2, 2),
    ]
    assert evaluation.to_json()["rejected"] == []


def test_one_violating_step_rejects_the_whole_chain():
    evaluation = result.evaluate_moves(
        stack_yard(),
        moves((1, A, "F5-31-2-3", "F5-40-1-1"), (2, B, "F5-31-2-2", "F5-40-3-2")),
        container_ids=IDS,
        retrieve_slot=S("F5-31-2-1"),
        max_vgm_kg=MAX_VGM_KG,
    )

    assert evaluation.accepted == ()
    first, second = evaluation.to_json()["rejected"]
    assert first["note"] == result.CHAIN_REJECTED
    assert first["hc_violations"] == []
    assert [item["code"] for item in second["hc_violations"]] == ["HC-2"]


def test_chain_rules_outside_the_kernel():
    retrieve = S("F5-31-2-1")
    assert result.chain_target_problem(S("F5-40-1-1"), retrieve_slot=retrieve) is None
    assert (
        result.chain_target_problem(S("F5-31-2-4"), retrieve_slot=retrieve).code
        == result.MOVE_INTO_RETRIEVE_STACK
    )
    assert (
        result.chain_target_problem(
            S("F6-12-3-1"),
            retrieve_slot=retrieve,
            avoid=[S("F6-12-3-1")],
        ).code
        == result.MOVE_INTO_SERVED_TARGET
    )
    evaluation = result.evaluate_moves(
        stack_yard(),
        moves((1, A, "F5-31-2-2", "F5-40-1-1")),
        container_ids=IDS,
        retrieve_slot=retrieve,
        max_vgm_kg=MAX_VGM_KG,
    )
    [rejected] = evaluation.to_json()["rejected"]
    assert rejected["hc_violations"][0]["code"] == result.MOVE_SOURCE_MISMATCH
    assert "F5-31-2-3" in rejected["hc_violations"][0]["message"]
