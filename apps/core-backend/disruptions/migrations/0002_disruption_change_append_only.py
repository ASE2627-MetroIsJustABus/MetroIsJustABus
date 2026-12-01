from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps

_CREATE_TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION forbid_disruption_change_mutation()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'disruption_changes is append-only; update and delete are forbidden';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_disruption_changes_append_only ON disruption_changes;
CREATE TRIGGER trg_disruption_changes_append_only
BEFORE UPDATE OR DELETE ON disruption_changes
FOR EACH ROW
EXECUTE FUNCTION forbid_disruption_change_mutation();
"""

_DROP_TRIGGER_SQL = """
DROP TRIGGER IF EXISTS trg_disruption_changes_append_only ON disruption_changes;
DROP FUNCTION IF EXISTS forbid_disruption_change_mutation();
"""


def _install_append_only_trigger(apps: StateApps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(_CREATE_TRIGGER_SQL)


def _remove_append_only_trigger(apps: StateApps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(_DROP_TRIGGER_SQL)


class Migration(migrations.Migration):
    dependencies = [
        ("disruptions", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(_install_append_only_trigger, reverse_code=_remove_append_only_trigger),
    ]
