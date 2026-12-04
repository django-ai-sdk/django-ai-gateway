import pytest
from django.core.management import CommandError, call_command

from django_ai_gateway.models import DailyUsage, Project, Provider, Usage

pytestmark = pytest.mark.django_db


def test_seed_demo_fills_an_empty_database(capsys):
    call_command("seed_demo")
    assert Provider.objects.count() == 4
    assert set(Project.objects.values_list("slug", flat=True)) == {
        "molenwijk-transport", "zorggroep-duinzicht", "grachtbank", "polderpers", "tulpenhuis", "fietslab"
    }
    calls = Usage.objects.count()
    assert calls > 10_000
    assert sum(DailyUsage.objects.values_list("calls", flat=True)) == calls
    assert Project.objects.get(slug="tulpenhuis").disabled_at is not None
    assert Project.objects.get(slug="zorggroep-duinzicht").max_tokens_per_month
    assert "molenwijk-transport: vk_" in capsys.readouterr().out


def test_seed_demo_needs_reset_for_existing_data():
    call_command("seed_demo")
    with pytest.raises(CommandError, match="--reset"):
        call_command("seed_demo")
    call_command("seed_demo", reset=True)
    assert Project.objects.filter(slug="molenwijk-transport").count() == 1
