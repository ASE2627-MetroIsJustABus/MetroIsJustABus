"""DATA-01 native fixture safety (NFR-080/081), not a new business requirement."""

import secrets
import uuid

import pytest
from django.conf import LazySettings
from django.core.management import call_command
from django.core.management.base import CommandError

from network.models import Line

pytestmark = [pytest.mark.req("NFR-080"), pytest.mark.django_db]
TARGET = "data01-123456abcdef"


def test_seed_refuses_unsafe_target(settings: LazySettings) -> None:
    settings.DATA01_TARGET = TARGET
    with pytest.raises(CommandError):
        call_command("seed_data01", target="metro")
    assert not Line.objects.exists()


def test_repeated_seed_preserves_unrelated_data_and_refuses_mutation(settings: LazySettings) -> None:
    settings.DATA01_TARGET = TARGET
    settings.DATA01_PASSWORD = secrets.token_urlsafe(24)
    call_command("seed_data01", target=TARGET)
    original = list(Line.objects.order_by("code").values_list("id", "code", "name"))
    foreign = Line.objects.create(id=uuid.uuid4(), code="UNRELATED", name="Leave unchanged")
    call_command("seed_data01", target=TARGET)
    assert list(Line.objects.exclude(pk=foreign.pk).order_by("code").values_list("id", "code", "name")) == original
    foreign.refresh_from_db()
    assert foreign.name == "Leave unchanged"
    fixture = Line.objects.get(code="D01-A")
    fixture.name = "Modified fixture"
    fixture.save()
    with pytest.raises(CommandError, match="modified"):
        call_command("seed_data01", target=TARGET)
    fixture.refresh_from_db()
    assert fixture.name == "Modified fixture"
