"""The privacy guarantees, asserted against the code rather than against the documentation.

`docs/privacy.md` says the backend cannot store a hardware identifier or a raw touch. A paragraph
cannot enforce that; these tests can. They are written against the model metadata and the Pydantic
field sets, so adding a forbidden column or a forbidden field fails the suite rather than a review.
"""

from __future__ import annotations

import json

from app import schemas
from app.models import Base
from app.schemas import TelemetryIn

from .conftest import balanced_payload, payload

#: §14. None of these may appear as a column anywhere, under any spelling.
FORBIDDEN_IDENTIFIERS = (
    "imei",
    "imsi",
    "meid",
    "sim_serial",
    "simserial",
    "mac_address",
    "macaddress",
    "bssid",
    "ssid",
    "wifi",
    "bluetooth",
    "phone_number",
    "phonenumber",
    "msisdn",
    "contact",
    "clipboard",
    "sms",
    "call_log",
    "call_history",
    "photo",
    "latitude",
    "longitude",
    "gps",
    "location",
    "advertising_id",
    "advertisingid",
    "gaid",
    "idfa",
    "idfv",
    "identifier_for_vendor",
    "android_id",
    "androidid",
    "serial_number",
    "serialnumber",
    "hardware_device_id",
    "fingerprint",
    "email",
)

#: §78, §80. Raw behavioral detail belongs in a bounded in-memory buffer on the device and nowhere
#: else — not on the wire, not in a column.
FORBIDDEN_RAW_TOUCH = (
    "raw_x",
    "raw_y",
    "coordinates",
    "coordinate_list",
    "points",
    "path",
    "paths",
    "trajectory_points",
    "pressure_samples",
    "pressures",
    "area_samples",
    "touch_major",
    "event_times",
    "samples",
    "gesture_path",
)
# Note what is deliberately *not* on that list: `gesture_count` and `total_gestures_observed` are
# counts, and `client_timestamp` is one instant. Aggregates of that shape are the whole point; only
# per-touch series are forbidden.


def _all_column_names() -> set[str]:
    return {
        f"{table.name}.{column.name}"
        for table in Base.metadata.tables.values()
        for column in table.columns
    }


def test_no_table_has_a_column_for_a_forbidden_identifier():
    offenders = [
        name
        for name in _all_column_names()
        for needle in FORBIDDEN_IDENTIFIERS
        if needle in name.split(".", 1)[1].lower()
    ]
    assert offenders == [], f"forbidden identifier columns: {offenders}"


def test_no_table_has_a_column_for_raw_touch_data():
    offenders = [
        name
        for name in _all_column_names()
        for needle in FORBIDDEN_RAW_TOUCH
        if needle in name.split(".", 1)[1].lower()
    ]
    assert offenders == [], f"raw-touch columns: {offenders}"


def test_the_wire_format_cannot_express_a_forbidden_field():
    names = set()
    for model in (
        schemas.TelemetryIn,
        schemas.DeviceInfoIn,
        schemas.AnalysisIn,
        schemas.SignalsIn,
        schemas.SignalIn,
        schemas.ContextFlagsIn,
    ):
        names.update(model.model_fields)

    lowered = {n.lower() for n in names}
    for needle in FORBIDDEN_IDENTIFIERS + FORBIDDEN_RAW_TOUCH:
        assert not any(needle in name for name in lowered), f"{needle} is expressible on the wire"


def test_every_ingest_model_forbids_unknown_fields():
    # The strictness is the guarantee in executable form: a permissive parser would make it
    # advisory, and an `x` array would land in a column nobody reads.
    for model in (
        schemas.TelemetryIn,
        schemas.DeviceInfoIn,
        schemas.AnalysisIn,
        schemas.SignalsIn,
        schemas.SignalIn,
        schemas.ContextFlagsIn,
    ):
        assert model.model_config.get("extra") == "forbid", model.__name__


def test_a_payload_carrying_raw_touch_data_cannot_be_parsed_at_all():
    # Not "is stripped" — is rejected. Parsing then discarding would mean the data existed in the
    # process, in logs, in a traceback.
    for field, value in (
        ("x", [0.1, 0.2]),
        ("y", [0.4, 0.5]),
        ("pressureSamples", [0.5, 0.5]),
        ("touchPath", [[1, 2], [3, 4]]),
        ("eventTimes", [1, 2, 3]),
        ("imei", "356938035643809"),
        ("advertisingId", "38400000-8cf0-11bd-b23e-10b96e40000d"),
    ):
        body = payload()
        body[field] = value
        try:
            TelemetryIn.model_validate(body)
        except Exception:
            continue
        raise AssertionError(f"{field} was accepted")


def test_strict_mode_is_the_only_mode_that_can_be_claimed_without_detail(api, db_session):
    # STRICT is the SDK's production default (§76), and what lands is only the aggregate verdict.
    api.post(payload())
    from sqlalchemy import select

    from app.models import AnalysisResult

    row = db_session.scalars(select(AnalysisResult)).one()
    stored = {c.name: getattr(row, c.name) for c in row.__table__.columns}
    assert stored["signals"] is None
    assert stored["gesture_type_counts"] is None
    assert stored["context_flags"] is None
    # And what *is* stored is four aggregate numbers plus the whitelist — nothing per-gesture.
    assert stored["automation_score"] is not None
    assert stored["confidence"] is not None
    assert stored["gesture_count"] == 14


def test_balanced_mode_adds_only_irreversible_aggregates(api, db_session):
    api.post(balanced_payload())
    from sqlalchemy import select

    from app.models import AnalysisResult

    row = db_session.scalars(select(AnalysisResult)).one()
    # Five bounded scalars and an availability each. Nothing here can reconstruct a gesture: there
    # is no ordering, no geometry and no timing left in the representation.
    assert set(row.signals) <= {"timing", "repetition", "trajectory", "coordinate", "environment"}
    for signal in row.signals.values():
        assert set(signal) <= {"value", "availability"}
        if "value" in signal:
            assert 0.0 <= signal["value"] <= 1.0


def test_the_response_to_an_ingest_reveals_no_verdict(api):
    body = api.post(payload(classification="AUTOMATION", automation_score=0.97)).json()
    # §52: a client that can be patched must not be handed an oracle to tune against.
    serialized = json.dumps(body).lower()
    assert "automation" not in serialized
    assert "0.97" not in serialized
    assert set(body) == {"status", "receivedAt"}


def test_the_ingest_log_line_carries_no_user_id(api, caplog):
    import logging

    with caplog.at_level(logging.INFO, logger="touchguard.ingest"):
        api.post(payload(user_id="user_with_a_distinctive_id"))

    assert caplog.records, "expected an ingest log line"
    joined = " ".join(record.getMessage() for record in caplog.records)
    # A log line is a copy of the data with weaker access control than the table it came from.
    assert "user_with_a_distinctive_id" not in joined
