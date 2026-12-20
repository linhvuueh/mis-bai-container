"""Payload của job theo hợp đồng EXT/V1 mục 3.4 bản 0.2
(`optimization/rules/snapshot.py`, story 5.2 phần A): Python thuần."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime

import pytest

from mis.containers.rules.facts import ShippingFacts
from mis.optimization.rules import snapshot
from mis.optimization.tests.helpers import IMPORT
from mis.optimization.tests.helpers import dg
from mis.optimization.tests.helpers import gp
from mis.optimization.tests.helpers import occupied
from mis.optimization.tests.helpers import reefer
from mis.optimization.tests.helpers import reserved
from mis.optimization.tests.helpers import yard

TAKEN_AT = datetime(2026, 11, 15, 3, 41, tzinfo=UTC)


def ship(number: str, *, visit: tuple[str, str] | None = None, pod: str | None = None):
    return ShippingFacts(
        number=number,
        vessel_visit_id=1 if visit else None,
        vessel_name=visit[0] if visit else None,
        voyage_no=visit[1] if visit else None,
        pod=pod,
    )


def test_vessel_visit_label():
    assert snapshot.vessel_visit_label("SONGHAU", "2611W") == "SONGHAU-2611W"
    assert snapshot.vessel_visit_label(None, None) is None
    assert snapshot.vessel_visit_label("SONGHAU", "") is None


def test_blocks_are_the_ones_that_fit_hc_4_5_6():
    projection = yard()
    # GP xuất: khu xuất thường, khu xuất DG (F10) và Reefer (H11) đều nhận GP.
    assert snapshot.relevant_block_codes(projection, [gp(1)]) == (
        "F1", "F2", "F3", "F4", "F5", "F6", "F10",
        "H1", "H2", "H3", "H4", "H5", "H6", "H11",
    )  # fmt: skip
    assert snapshot.relevant_block_codes(projection, [reefer(1)]) == ("H11",)
    assert snapshot.relevant_block_codes(projection, [dg(1, "3")]) == ("F10",)
    assert snapshot.relevant_block_codes(projection, [dg(1, "3"), reefer(2)]) == (
        "F10",
        "H11",
    )


def test_payload_of_a_single_job():
    projection = yard(
        [
            occupied("H11-31-1-1", gp(10), leaving_order_id=4),
            reserved("H11-31-1-2", reefer(11), seq=1190),
            # Block nhập: không hợp khu với container được hỏi, không có trong payload.
            occupied("F7-1-1-1", gp(12, IMPORT)),
        ],
    )
    shipping = {
        10: ship("TCXU0759543", visit=("SONGHAU", "2611W"), pod="SGSIN"),
        11: ship("MSCU1234565"),
        20: ship("TGHU0000013", visit=("SONGHAU", "2611W"), pod="SGSIN"),
    }

    payload = snapshot.build_payload(
        projection,
        place=[reefer(20)],
        shipping=shipping,
        taken_at=TAKEN_AT,
    )

    assert payload == {
        "snapshot": {
            "taken_at": "2026-11-15T03:41:00Z",
            "blocks": [
                {
                    "code": "H11",
                    "rows": 6,
                    "bays": 38,
                    "tiers": 4,
                    "tier_limit": 4,
                    "zone": "EXPORT",
                    "special_zone": "REEFER",
                    "reefer_plugs": 150,
                },
            ],
            "claims": [
                {
                    "slot": {
                        "code": "H11-31-1-1",
                        "block_code": "H11",
                        "bay": 31,
                        "row": 1,
                        "tier": 1,
                    },
                    "kind": "OCCUPIED",
                    "container_number": "TCXU0759543",
                    "seq": None,
                    "leaving": True,
                },
                {
                    "slot": {
                        "code": "H11-31-1-2",
                        "block_code": "H11",
                        "bay": 31,
                        "row": 1,
                        "tier": 2,
                    },
                    "kind": "RESERVED",
                    "container_number": "MSCU1234565",
                    "seq": 1190,
                    "leaving": False,
                },
            ],
            "containers": [
                {
                    "container_number": "MSCU1234565",
                    "category": "RF",
                    "direction": "EXPORT",
                    "vgm_kg": 20_000,
                    "imdg_class": None,
                    "reefer": True,
                    "vessel_visit": None,
                    "pod": None,
                },
                {
                    "container_number": "TCXU0759543",
                    "category": "GP",
                    "direction": "EXPORT",
                    "vgm_kg": 20_000,
                    "imdg_class": None,
                    "reefer": False,
                    "vessel_visit": "SONGHAU-2611W",
                    "pod": "SGSIN",
                },
            ],
        },
        "request": {
            "place": [
                {
                    "container_number": "TGHU0000013",
                    "category": "RF",
                    "direction": "EXPORT",
                    "vgm_kg": 20_000,
                    "imdg_class": None,
                    "reefer": True,
                    "vessel_visit": "SONGHAU-2611W",
                },
            ],
        },
    }


def test_claims_are_sorted_by_map_order_and_dg_class_is_kept():
    projection = yard(
        [
            occupied("F10-2-1-1", dg(1, "2.1")),
            occupied("F10-1-1-1", dg(2, "3")),
        ],
    )
    shipping = {1: ship("A"), 2: ship("B"), 3: ship("C")}

    payload = snapshot.build_payload(
        projection,
        place=[dg(3, "3")],
        shipping=shipping,
        taken_at=TAKEN_AT,
    )

    codes = [claim["slot"]["code"] for claim in payload["snapshot"]["claims"]]
    assert codes == ["F10-1-1-1", "F10-2-1-1"]
    classes = {
        entry["container_number"]: entry["imdg_class"]
        for entry in payload["snapshot"]["containers"]
    }
    assert classes == {"A": "2.1", "B": "3"}
    assert payload["request"]["place"][0]["category"] == "DG"


def test_missing_shipping_facts_or_empty_request_is_a_programming_error():
    projection = yard([occupied("F10-1-1-1", dg(2, "3"))])
    with pytest.raises(ValueError, match="lượt 2"):
        snapshot.build_payload(
            projection,
            place=[dg(3, "3")],
            shipping={3: ship("C")},
            taken_at=TAKEN_AT,
        )
    with pytest.raises(ValueError, match="ít nhất một"):
        snapshot.build_payload(projection, place=[], shipping={}, taken_at=TAKEN_AT)


def test_same_input_same_payload():
    projection = yard([occupied("F1-1-1-1", gp(1)), occupied("F2-1-1-1", gp(2))])
    shipping = {1: ship("A"), 2: ship("B"), 3: ship("C")}

    first = snapshot.build_payload(
        projection,
        place=[gp(3)],
        shipping=shipping,
        taken_at=TAKEN_AT,
    )
    second = snapshot.build_payload(
        projection,
        place=[gp(3)],
        shipping=shipping,
        taken_at=TAKEN_AT,
    )

    assert first == second


def test_payload_of_a_reshuffle_job_has_the_retrieve_and_only_its_block():
    """Story 5.6: `request.place` là các container phía trên theo thứ tự hỏi (từ trên
    xuống), `request.retrieve` là container cần lấy (không `pod`), `snapshot.blocks`
    chỉ gồm block chứa nó."""
    projection = yard(
        [
            occupied("F5-31-2-1", gp(1)),
            occupied("F5-31-2-2", gp(2)),
            occupied("F5-31-2-3", gp(3)),
            occupied("F6-1-1-1", gp(4)),
        ],
    )
    shipping = {
        1: ship("TCXU0759543", visit=("SONGHAU", "2611W"), pod="SGSIN"),
        2: ship("MSCU1234565"),
        3: ship("TGHU0000013"),
    }

    payload = snapshot.build_payload(
        projection,
        place=[gp(3), gp(2)],
        shipping=shipping,
        taken_at=TAKEN_AT,
        retrieve=gp(1),
    )

    assert [block["code"] for block in payload["snapshot"]["blocks"]] == ["F5"]
    assert [claim["slot"]["code"] for claim in payload["snapshot"]["claims"]] == [
        "F5-31-2-1",
        "F5-31-2-2",
        "F5-31-2-3",
    ]
    assert [entry["container_number"] for entry in payload["request"]["place"]] == [
        "TGHU0000013",
        "MSCU1234565",
    ]
    assert payload["request"]["retrieve"] == {
        "container_number": "TCXU0759543",
        "category": "GP",
        "direction": "EXPORT",
        "vgm_kg": 20_000,
        "imdg_class": None,
        "reefer": False,
        "vessel_visit": "SONGHAU-2611W",
    }


def test_single_payload_has_no_retrieve():
    payload = snapshot.build_payload(
        yard(),
        place=[gp(1)],
        shipping={1: ship("TCXU0759543")},
        taken_at=TAKEN_AT,
    )

    assert "retrieve" not in payload["request"]


def test_retrieve_outside_the_projection_is_a_programming_error():
    with pytest.raises(ValueError, match="không có ô trong bãi dự kiến"):
        snapshot.build_payload(
            yard(),
            place=[gp(2)],
            shipping={1: ship("TCXU0759543"), 2: ship("MSCU1234565")},
            taken_at=TAKEN_AT,
            retrieve=gp(1),
        )
