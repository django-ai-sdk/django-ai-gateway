from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gateway", "0009_audit_event"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="endpoint",
            name="unique_endpoint_per_schema",
        ),
        migrations.RenameField(
            model_name="endpoint",
            old_name="schema",
            new_name="api_style",
        ),
        migrations.AlterField(
            model_name="endpoint",
            name="api_style",
            field=models.CharField(
                choices=[
                    ("OPENAI", "OpenAI-compatible"),
                    ("ANTHROPIC", "Anthropic-compatible"),
                    ("OLLAMA", "Ollama"),
                ],
                max_length=16,
            ),
        ),
        migrations.AddConstraint(
            model_name="endpoint",
            constraint=models.UniqueConstraint(
                fields=("provider", "api_style"), name="unique_endpoint_per_api_style"
            ),
        ),
    ]
