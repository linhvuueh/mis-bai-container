"""Luật tàu/chuyến (`catalog/rules/vessel_visit.py`, story 2.3): Python thuần, không
CSDL.

- Làm sạch: tên tàu, số chuyến bỏ khoảng trắng đầu/cuối, gộp khoảng trắng giữa, viết
  hoa; hãng tàu giữ nguyên chữ.
- Định dạng: độ dài, ký tự của số chuyến, bến 1/2, thời điểm ISO-8601 có múi giờ.
- Thứ tự: ETA ≤ ETB ≤ ETD, cut-off trước ETB; lỗi ở trường đứng sau trong cặp.
- Thêm (`new_visit`), sửa (`apply_changes`, luật trên bản sau khi sửa), nhật ký.
"""

from __future__ import annotations

import unicodedata
from dataclasses import fields
from dataclasses import replace
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pytest

from mis.catalog.rules import vessel_visit as rules
from mis.catalog.rules.vessel_visit import NewVesselVisit
from mis.catalog.rules.vessel_visit import VesselSchedule
from mis.catalog.rules.vessel_visit import VesselVisitChanges
from mis.catalog.rules.vessel_visit import VesselVisitData

# Câu hiển thị dưới ô (chép nguyên văn).
REQUIRED = "Bắt buộc nhập."
INVALID_CHARACTER = "Có ký tự không hợp lệ."
VOYAGE_NO_INVALID = (
    "Số chuyến dài 1 đến 20 ký tự, chỉ gồm chữ không dấu, số, dấu gạch ngang và dấu "
    "gạch chéo, có ít nhất một chữ hoặc số (vd. 245N, 2611-S)."
)
BERTH_INVALID = "Bến là 1 hoặc 2."
MOMENT_INVALID = (
    "Nhập ngày giờ dạng ISO-8601 có múi giờ (vd. 2026-11-15T14:00:00+07:00)."
)
WITHOUT_TIMEZONE = "Thiếu múi giờ. Ghi kèm múi giờ (vd. 2026-11-15T14:00:00+07:00)."
ETB_BEFORE_ETA = "ETB phải bằng hoặc sau ETA."
ETD_BEFORE_ETB = "ETD phải bằng hoặc sau ETB."
CUTOFF_NOT_BEFORE_ETB = "Cut-off phải trước ETB."

VN = timezone(timedelta(hours=7))

RAW = NewVesselVisit(
    vessel_name="msc  anna",
    voyage_no="245n",
    line="MSC Mediterranean",
    berth=1,
    eta="2026-11-15T12:00:00+07:00",
    etb="2026-11-15T14:00:00+07:00",
    etd="2026-11-16T08:00:00+07:00",
    cutoff="2026-11-15T08:00:00+07:00",
)
CLEAN = VesselVisitData(
    vessel_name="MSC ANNA",
    voyage_no="245N",
    line="MSC Mediterranean",
    berth=1,
    eta=datetime(2026, 11, 15, 5, 0, tzinfo=UTC),
    etb=datetime(2026, 11, 15, 7, 0, tzinfo=UTC),
    etd=datetime(2026, 11, 16, 1, 0, tzinfo=UTC),
    cutoff=datetime(2026, 11, 15, 1, 0, tzinfo=UTC),
)


def names(dataclass_type: type) -> tuple[str, ...]:
    return tuple(field.name for field in fields(dataclass_type))


def test_dataclasses_share_the_visit_fields():
    assert names(VesselVisitData) == rules.VISIT_FIELDS
    assert names(NewVesselVisit) == rules.VISIT_FIELDS
    assert names(VesselVisitChanges) == ("version", *rules.VISIT_FIELDS)
    assert names(VesselSchedule) == rules.MOMENT_FIELDS


# ---------------------------------------------------------------------------
# Làm sạch.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "cleaned"),
    [
        ("msc  anna", "MSC ANNA"),
        ("  Msc\tAnna \n", "MSC ANNA"),
        ("MSC ANNA", "MSC ANNA"),
        ("tân cảng 68", "TÂN CẢNG 68"),
        ("   ", ""),
    ],
)
def test_vessel_name_is_collapsed_and_uppercased(raw, cleaned):
    assert rules.clean_vessel_name(raw) == cleaned


@pytest.mark.parametrize(
    ("raw", "cleaned"),
    [
        ("245n", "245N"),
        (" 2611-s ", "2611-S"),
        ("12/a", "12/A"),
        ("245 n", "245 N"),
        # Ký tự ngoài ASCII không viết hoa: "ß".upper() là "SS", sẽ thành số hợp lệ.
        ("1ß", "1ß"),
    ],
)
def test_voyage_no_is_collapsed_and_uppercased_only_when_ascii(raw, cleaned):
    assert rules.clean_voyage_no(raw) == cleaned


def test_line_keeps_its_letters():
    assert rules.clean_line("  MSC  Mediterranean ") == "MSC  Mediterranean"


def nfd(text: str) -> str:
    return unicodedata.normalize("NFD", text)


def test_vessel_name_typed_decomposed_or_precomposed_is_the_same_nfc_string():
    """Cùng một tên tàu tiếng Việt gõ dạng tổ hợp (NFD) hay dựng sẵn (NFC) thì lưu ra
    cùng một chuỗi NFC: kiểm trùng và unique không bỏ sót."""
    precomposed = unicodedata.normalize("NFC", "tân cảng")
    decomposed = nfd("tân cảng")
    assert decomposed != precomposed

    cleaned = {
        rules.clean_vessel_name(decomposed),
        rules.clean_vessel_name(precomposed),
    }

    assert cleaned == {unicodedata.normalize("NFC", "TÂN CẢNG")}


def test_decomposed_name_is_counted_after_normalization():
    """60 chữ "Â" dạng NFD là 120 điểm mã; sau NFC là 60 ký tự, vẫn trong cận."""
    name = rules.clean_vessel_name(nfd("Â" * 60))

    assert len(name) == 60  # noqa: PLR2004
    assert rules.check_vessel_name(name) == []


def test_line_is_normalized_and_keeps_its_inner_spaces():
    line = rules.clean_line(nfd("  Tân  Cảng Line "))

    assert line == unicodedata.normalize("NFC", "Tân  Cảng Line")


# ---------------------------------------------------------------------------
# Định dạng.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "problems"),
    [
        ("MSC ANNA", []),
        ("A", []),
        ("A" * 60, []),
        ("", [REQUIRED]),
        ("A" * 61, ["Tối đa 60 ký tự."]),
        ("MSC\x00ANNA", [INVALID_CHARACTER]),
        ("MSC\x07ANNA", [INVALID_CHARACTER]),
    ],
    ids=["hop-le", "mot-ky-tu", "60", "rong", "61", "nul", "ky-tu-dieu-khien"],
)
def test_check_vessel_name(name, problems):
    assert rules.check_vessel_name(name) == problems


@pytest.mark.parametrize(
    ("line", "problems"),
    [
        ("MSC", []),
        ("x" * 60, []),
        ("", [REQUIRED]),
        ("x" * 61, ["Tối đa 60 ký tự."]),
        ("MSC\nLine", [INVALID_CHARACTER]),
    ],
    ids=["hop-le", "60", "rong", "61", "xuong-dong"],
)
def test_check_line(line, problems):
    assert rules.check_line(line) == problems


@pytest.mark.parametrize(
    ("voyage_no", "problems"),
    [
        ("245N", []),
        ("2611-S", []),
        ("12/A", []),
        ("1", []),
        ("A" * 20, []),
        ("", [REQUIRED]),
        ("A" * 21, [VOYAGE_NO_INVALID]),
        ("245 N", [VOYAGE_NO_INVALID]),
        ("245_N", [VOYAGE_NO_INVALID]),
        ("245#", [VOYAGE_NO_INVALID]),
        ("245Đ", [VOYAGE_NO_INVALID]),
        ("1ß", [VOYAGE_NO_INVALID]),
        ("245\x00", [VOYAGE_NO_INVALID]),
        ("-", [VOYAGE_NO_INVALID]),
        ("/", [VOYAGE_NO_INVALID]),
        ("--//", [VOYAGE_NO_INVALID]),
    ],
    ids=[
        "so-chu",
        "gach-ngang",
        "gach-cheo",
        "mot-ky-tu",
        "20",
        "rong",
        "21",
        "dau-cach",
        "gach-duoi",
        "ky-tu-la",
        "co-dau",
        "unicode",
        "nul",
        "chi-gach-ngang",
        "chi-gach-cheo",
        "chi-dau",
    ],
)
def test_check_voyage_no(voyage_no, problems):
    assert rules.check_voyage_no(voyage_no) == problems


@pytest.mark.parametrize("berth", [1, 2])
def test_berth_1_and_2_are_valid(berth):
    assert rules.check_berth(berth) == []


@pytest.mark.parametrize("berth", [0, 3, -1, True, 1.0, "1", None])
def test_other_berths_are_invalid(berth):
    assert rules.check_berth(berth) == [BERTH_INVALID]


@pytest.mark.parametrize(
    ("raw", "moment"),
    [
        ("2026-11-15T14:00:00+07:00", datetime(2026, 11, 15, 7, 0, tzinfo=UTC)),
        ("2026-11-15T07:00:00Z", datetime(2026, 11, 15, 7, 0, tzinfo=UTC)),
        ("2026-11-15T07:00:00+00:00", datetime(2026, 11, 15, 7, 0, tzinfo=UTC)),
        ("2026-11-15T02:00-05:00", datetime(2026, 11, 15, 7, 0, tzinfo=UTC)),
        (" 2026-11-15T14:00:00+07:00 ", datetime(2026, 11, 15, 7, 0, tzinfo=UTC)),
        (
            "2026-11-15T14:00:00.250+07:00",
            datetime(2026, 11, 15, 7, 0, 0, 250000, tzinfo=UTC),
        ),
        # Phần lẻ dưới mili-giây bị cắt (API trả tới mili-giây).
        ("2026-11-15T07:00:00.000100Z", datetime(2026, 11, 15, 7, 0, tzinfo=UTC)),
        (
            "2026-11-15T07:00:00.123456Z",
            datetime(2026, 11, 15, 7, 0, 0, 123000, tzinfo=UTC),
        ),
    ],
    ids=[
        "+07",
        "z",
        "+00",
        "-05-khong-giay",
        "khoang-trang",
        "phan-giay",
        "duoi-mili-giay",
        "micro-giay",
    ],
)
def test_moment_with_a_timezone_is_read_as_utc(raw, moment):
    parsed, problems = rules.parse_moment(raw)

    assert problems == []
    assert parsed == moment
    assert parsed.utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    ("raw", "problem"),
    [
        ("", REQUIRED),
        ("   ", REQUIRED),
        ("2026-11-15T14:00:00", WITHOUT_TIMEZONE),
        ("2026-11-15", WITHOUT_TIMEZONE),
        ("15/11/2026 14:00", MOMENT_INVALID),
        ("1763190000", MOMENT_INVALID),
        ("2026-02-30T14:00:00+07:00", MOMENT_INVALID),
        ("2026-11-15T25:00:00+07:00", MOMENT_INVALID),
        ("hôm nay", MOMENT_INVALID),
        ("2026-11-15T14:00:00+07:00\x00", MOMENT_INVALID),
        ("2026-11-15T14:00\x00:00+07:00", MOMENT_INVALID),
        # Đổi về UTC vượt năm 1 / năm 9999 của `datetime`.
        ("0001-01-01T00:00:00+07:00", MOMENT_INVALID),
        ("9999-12-31T23:00:00-07:00", MOMENT_INVALID),
    ],
    ids=[
        "rong",
        "chi-khoang-trang",
        "khong-mui-gio",
        "chi-ngay",
        "dinh-dang-viet-nam",
        "so-giay-epoch",
        "ngay-khong-co",
        "gio-25",
        "chu",
        "nul-cuoi",
        "nul-giua",
        "duoi-nam-1",
        "qua-nam-9999",
    ],
)
def test_moment_without_timezone_or_unreadable_is_refused(raw, problem):
    assert rules.parse_moment(raw) == (None, [problem])


# ---------------------------------------------------------------------------
# Thứ tự thời gian.
# ---------------------------------------------------------------------------

T0 = datetime(2026, 11, 15, 0, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)


def schedule(eta: int, etb: int, etd: int, cutoff: int) -> dict[str, datetime]:
    return {
        "eta": T0 + eta * HOUR,
        "etb": T0 + etb * HOUR,
        "etd": T0 + etd * HOUR,
        "cutoff": T0 + cutoff * HOUR,
    }


@pytest.mark.parametrize(
    "hours",
    [(2, 4, 10, 0), (4, 4, 4, 3), (2, 4, 10, 3)],
    ids=["thuong", "eta-etb-etd-bang-nhau", "cutoff-sau-eta"],
)
def test_ordered_schedule_is_valid(hours):
    assert rules.check_schedule(**schedule(*hours)) == {}


@pytest.mark.parametrize(
    ("hours", "errors"),
    [
        ((5, 4, 10, 0), {"etb": [ETB_BEFORE_ETA]}),
        ((2, 4, 3, 0), {"etd": [ETD_BEFORE_ETB]}),
        ((2, 4, 10, 4), {"cutoff": [CUTOFF_NOT_BEFORE_ETB]}),
        ((2, 4, 10, 5), {"cutoff": [CUTOFF_NOT_BEFORE_ETB]}),
        (
            (5, 4, 3, 4),
            {
                "etb": [ETB_BEFORE_ETA],
                "etd": [ETD_BEFORE_ETB],
                "cutoff": [CUTOFF_NOT_BEFORE_ETB],
            },
        ),
    ],
    ids=[
        "etb-truoc-eta",
        "etd-truoc-etb",
        "cutoff-bang-etb",
        "cutoff-sau-etb",
        "ca-ba",
    ],
)
def test_error_is_on_the_later_field_of_each_pair(hours, errors):
    assert rules.check_schedule(**schedule(*hours)) == errors


def test_pairs_with_an_unreadable_moment_are_skipped():
    values = schedule(5, 4, 3, 4) | {"etb": None}

    assert rules.check_schedule(**values) == {}


# ---------------------------------------------------------------------------
# Thêm.
# ---------------------------------------------------------------------------


def test_new_visit_is_cleaned_and_read_as_utc():
    assert rules.new_visit(RAW) == (CLEAN, {})


def test_new_visit_lists_every_wrong_field():
    raw = NewVesselVisit(
        vessel_name=" ",
        voyage_no="245 N",
        line="",
        berth=3,
        eta="2026-11-15T12:00:00",
        etb="x",
        etd="",
        cutoff="2026-11-15T08:00:00+07:00",
    )

    assert rules.new_visit(raw) == (
        None,
        {
            "vessel_name": [REQUIRED],
            "voyage_no": [VOYAGE_NO_INVALID],
            "line": [REQUIRED],
            "berth": [BERTH_INVALID],
            "eta": [WITHOUT_TIMEZONE],
            "etb": [MOMENT_INVALID],
            "etd": [REQUIRED],
        },
    )


def test_new_visit_reports_format_and_order_errors_together():
    raw = replace(RAW, berth=3, cutoff="2026-11-15T14:00:00+07:00")

    assert rules.new_visit(raw) == (
        None,
        {"berth": [BERTH_INVALID], "cutoff": [CUTOFF_NOT_BEFORE_ETB]},
    )


def test_missing_or_non_text_values_are_errors_not_crashes():
    """Story 2.10 đưa dòng import thô vào cùng luật: thiếu trường hay sai kiểu là lỗi,
    không phải exception."""
    raw = NewVesselVisit(
        vessel_name=None,  # type: ignore[arg-type]
        voyage_no=245,  # type: ignore[arg-type]
        line="MSC",
        berth=None,  # type: ignore[arg-type]
        eta=datetime(2026, 11, 15, tzinfo=UTC),  # type: ignore[arg-type]
        etb=RAW.etb,
        etd=RAW.etd,
        cutoff=RAW.cutoff,
    )

    assert rules.new_visit(raw) == (
        None,
        {
            "vessel_name": [REQUIRED],
            "voyage_no": ["Phải là chuỗi ký tự."],
            "berth": [REQUIRED],
            "eta": ["Phải là chuỗi ký tự."],
        },
    )


# ---------------------------------------------------------------------------
# Sửa.
# ---------------------------------------------------------------------------


def test_changes_keep_the_fields_not_sent():
    changes = VesselVisitChanges(version=1, line="  MSC Line ", berth=2)

    assert rules.apply_changes(CLEAN, changes) == (
        replace(CLEAN, line="MSC Line", berth=2),
        {},
    )


def test_same_values_written_differently_change_nothing():
    changes = VesselVisitChanges(
        version=1,
        vessel_name="msc   anna",
        voyage_no=" 245n ",
        etb="2026-11-15T07:00:00Z",
        cutoff="2026-11-15T08:00:00+07:00",
    )

    assert rules.apply_changes(CLEAN, changes) == (CLEAN, {})


def test_order_is_checked_on_the_visit_after_the_change():
    """Đổi ETA sang sau ETB hiện tại: lỗi ở `etb`, dù `etb` không gửi."""
    changes = VesselVisitChanges(version=1, eta="2026-11-15T15:00:00+07:00")

    assert rules.apply_changes(CLEAN, changes) == (None, {"etb": [ETB_BEFORE_ETA]})


def test_moving_the_cutoff_to_etb_is_an_error_on_cutoff():
    changes = VesselVisitChanges(version=1, cutoff="2026-11-15T14:00:00+07:00")

    assert rules.apply_changes(CLEAN, changes) == (
        None,
        {"cutoff": [CUTOFF_NOT_BEFORE_ETB]},
    )


def test_moving_etb_before_eta_and_cutoff_is_two_errors():
    changes = VesselVisitChanges(version=1, etb="2026-11-15T07:30:00+07:00")

    assert rules.apply_changes(CLEAN, changes) == (
        None,
        {"etb": [ETB_BEFORE_ETA], "cutoff": [CUTOFF_NOT_BEFORE_ETB]},
    )


def test_wrong_changed_fields_are_errors():
    changes = VesselVisitChanges(version=1, vessel_name="", berth=0, etd="2026-11-16")

    assert rules.apply_changes(CLEAN, changes) == (
        None,
        {
            "vessel_name": [REQUIRED],
            "berth": [BERTH_INVALID],
            "etd": [WITHOUT_TIMEZONE],
        },
    )


def test_schedule_is_the_four_moments():
    assert CLEAN.schedule == VesselSchedule(
        eta=CLEAN.eta,
        etb=CLEAN.etb,
        etd=CLEAN.etd,
        cutoff=CLEAN.cutoff,
    )


# ---------------------------------------------------------------------------
# Nhật ký.
# ---------------------------------------------------------------------------


def test_visit_code_is_name_slash_voyage():
    assert rules.visit_code("MSC ANNA", "245N") == "MSC ANNA / 245N"


def test_creation_audit_has_every_field_with_iso_utc_moments():
    assert rules.creation_audit(CLEAN) == {
        "vessel_name": "MSC ANNA",
        "voyage_no": "245N",
        "line": "MSC Mediterranean",
        "berth": 1,
        "eta": "2026-11-15T05:00:00+00:00",
        "etb": "2026-11-15T07:00:00+00:00",
        "etd": "2026-11-16T01:00:00+00:00",
        "cutoff": "2026-11-15T01:00:00+00:00",
    }


def test_update_audit_has_only_the_changed_keys():
    after = replace(
        CLEAN,
        line="MSC Line",
        cutoff=datetime(2026, 11, 15, 9, 30, tzinfo=VN),
    )

    assert rules.update_audit(CLEAN, after) == (
        {"line": "MSC Mediterranean", "cutoff": "2026-11-15T01:00:00+00:00"},
        {"line": "MSC Line", "cutoff": "2026-11-15T02:30:00+00:00"},
    )


def test_update_audit_of_the_same_visit_is_empty():
    assert rules.update_audit(CLEAN, CLEAN) == ({}, {})
