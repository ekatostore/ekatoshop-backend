# Reuse the notifications test fixtures (campaign/customer factories, roles, mocks).
from apps.notifications.tests.conftest import (  # noqa: F401
    _mock_transfers,
    api,
    campaign_factory,
    customer_factory,
    owner,
    staff_factory,
)
