"""NFR-053: notification AMQP authentication cannot use an implicit/default identity."""

import pytest
from django.conf import LazySettings

from notifications.events.consumer import NotificationEventConsumer


@pytest.mark.req("NFR-053")
@pytest.mark.parametrize(("user", "password"), [("", "value"), ("explicit-user", ""), ("guest", "guest")])
def test_missing_broker_configuration_fails_before_network(settings: LazySettings, user: str, password: str) -> None:
    settings.RABBITMQ_USER = user
    settings.RABBITMQ_PASSWORD = password
    with pytest.raises(ValueError, match="broker credentials"):
        NotificationEventConsumer().connect()
