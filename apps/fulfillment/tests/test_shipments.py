import pytest

from apps.common.models import OutboxEvent
from apps.fulfillment import services
from apps.fulfillment.enums import ShipMode, ShipStage
from apps.orders.enums import OrderStatus

pytestmark = pytest.mark.django_db


def test_create_shipment_assigns_orders(issued, owner):
    campaign, po, order = issued
    s = services.create_shipment(mode=ShipMode.SEA, route_origin="Shenzhen",
                                 route_destination="Tema", po_ids=[po.id], actor=owner)
    order.refresh_from_db()
    assert s.order_count == 1 and s.units == po.units
    assert order.shipment_id == s.id
    assert order.status == OrderStatus.IN_TRANSIT
    assert s.lines.count() == 1
    assert OutboxEvent.objects.filter(topic="shipment.created").exists()


def test_advance_stage_fans_out(issued, owner):
    campaign, po, order = issued
    s = services.create_shipment(mode=ShipMode.SEA, route_origin="SZ",
                                 route_destination="Tema", po_ids=[po.id], actor=owner)
    services.advance_stage(s.id, ShipStage.CUSTOMS, owner)
    order.refresh_from_db()
    assert order.status == OrderStatus.IN_TRANSIT
    services.advance_stage(s.id, ShipStage.DELIVERED, owner)
    order.refresh_from_db()
    assert order.status == OrderStatus.DELIVERED
    s.refresh_from_db()
    assert s.current_stage == ShipStage.DELIVERED
    assert s.events.count() >= 3  # dispatched(create) + customs + delivered


def test_advance_backward_is_rejected(issued, owner):
    from rest_framework.exceptions import ValidationError
    campaign, po, order = issued
    s = services.create_shipment(mode=ShipMode.AIR, route_origin="SZ",
                                 route_destination="Accra", po_ids=[po.id], actor=owner)
    services.advance_stage(s.id, ShipStage.WAREHOUSE, owner)
    with pytest.raises(ValidationError):
        services.advance_stage(s.id, ShipStage.CUSTOMS, owner)   # backward
    with pytest.raises(ValidationError):
        services.advance_stage(s.id, ShipStage.WAREHOUSE, owner)  # same (double-scan)


def test_short_ship_receive(issued, owner):
    campaign, po, order = issued
    s = services.create_shipment(mode=ShipMode.SEA, route_origin="SZ",
                                 route_destination="Tema", po_ids=[po.id], actor=owner)
    line = s.lines.first()
    services.receive_line(line.id, units_received=line.units - 1, actor=owner)
    line.refresh_from_db()
    assert line.units_received == line.units - 1
    assert line.discrepancy_note   # flagged
    services.receive_line(line.id, units_received=line.units, actor=owner)
    line.refresh_from_db()
    assert line.discrepancy_note == ""   # cleared on exact match


def test_container_carries_multiple_campaigns(issued_factory, owner):
    c1, po1, o1 = issued_factory("4001", "0245510001")
    c2, po2, o2 = issued_factory("4002", "0245510002")
    s = services.create_shipment(mode=ShipMode.SEA, route_origin="SZ",
                                 route_destination="Tema",
                                 po_ids=[po1.id, po2.id], actor=owner)
    assert s.lines.count() == 2
    assert s.order_count == 2
    o1.refresh_from_db()
    o2.refresh_from_db()
    assert o1.shipment_id == s.id and o2.shipment_id == s.id


def test_with_handover_codes_arrival_means_ready_not_delivered(issued, owner, settings, monkeypatch):
    """Proof of delivery: the shipment arriving makes each order ready for handover with a
    code; it's delivered only when staff enter the buyer's code."""
    settings.HANDOVER_CODE_REQUIRED = True
    monkeypatch.setattr("apps.notifications.api.queue_direct", lambda *a, **k: (None, True))
    campaign, po, order = issued
    s = services.create_shipment(mode=ShipMode.SEA, route_origin="SZ",
                                 route_destination="Tema", po_ids=[po.id], actor=owner)
    services.advance_stage(s.id, ShipStage.DELIVERED, owner)
    order.refresh_from_db()
    assert order.status != OrderStatus.DELIVERED
    assert order.ready_for_handover_at and len(order.handover_code) == 6

