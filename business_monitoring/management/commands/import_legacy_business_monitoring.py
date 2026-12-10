"""Copy the previous local Business Monitoring installation into this module."""

import json

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone
from simple_history.utils import bulk_create_with_history

from business_monitoring.apps import PERMISSION_KEYS
from business_monitoring.models import BusinessMonitoringRecord
from core.models import ModuleConfiguration, User

LEGACY_TABLE = "social_protection_businessmonitoringrecord"
RECORD_COLUMNS = (
    "id", "beneficiary_id", "group_beneficiary_id", "period_start", "period_end",
    "answers", "form", "submitted_by_id", "date_submitted",
)


def _active_configurations():
    return ModuleConfiguration.objects.select_for_update().filter(layer="be").filter(
        Q(is_disabled_until__isnull=True) | Q(is_disabled_until__lt=timezone.now())
    )


def _read_config(entry):
    return json.loads(entry.config) if entry else {}


def _copy_config():
    configurations = _active_configurations()
    source = configurations.filter(module="social_protection").first()
    legacy = _read_config(source)
    forms = legacy.get("business_monitoring")
    if forms is None:
        return False

    target = configurations.filter(module="business_monitoring").first()
    current = _read_config(target)
    fields = {
        "programmes": forms["programmes"],
        **{key: legacy[key] for key in PERMISSION_KEYS if key in legacy},
    }
    if "programmes" in current:
        programmes = {**fields["programmes"], **current["programmes"]}
    else:
        programmes = fields["programmes"]
    payload = {**fields, **current, "programmes": programmes}
    if payload == current:
        return False
    if target is None:
        target = ModuleConfiguration(module="business_monitoring", layer="be", version="0.1.0")
    target.config = json.dumps(payload, ensure_ascii=False)
    target.save()
    return True


def _legacy_rows():
    with connection.cursor() as cursor:
        if LEGACY_TABLE not in connection.introspection.table_names(cursor):
            return []
        table = connection.ops.quote_name(LEGACY_TABLE)
        available = {column.name for column in connection.introspection.get_table_description(cursor, LEGACY_TABLE)}
        if set(RECORD_COLUMNS) - available:
            raise CommandError("The legacy monitoring table is missing required columns.")
        fields = [connection.ops.quote_name(name) for name in RECORD_COLUMNS]
        fields += [connection.ops.quote_name(name) if name in available else "NULL"
                   for name in ("date_updated", "date_deleted")]
        cursor.execute(f"SELECT {', '.join(fields)} FROM {table}")
        return [dict(zip((*RECORD_COLUMNS, "date_updated", "date_deleted"), row)) for row in cursor.fetchall()]


def _copy_records():
    rows = _legacy_rows()
    ids = {row["id"] for row in rows}
    submissions = {record.submission_id: record.pk for record in BusinessMonitoringRecord.objects.filter(
        Q(pk__in=ids) | Q(submission_id__in=ids)
    )}
    existing_ids = set(submissions.values())
    users = User.objects.in_bulk({row["submitted_by_id"] for row in rows})
    records = []
    for row in rows:
        record_id = row["id"]
        if submissions.get(record_id) == record_id:
            continue
        if record_id in existing_ids or record_id in submissions:
            raise CommandError(f"Record {record_id} conflicts with a record in Business Monitoring.")
        submitted_by = users.get(row["submitted_by_id"])
        if submitted_by is None:
            raise CommandError(f"Record {record_id} has no valid submitter.")
        for key in ("answers", "form"):
            if isinstance(row[key], str):
                row[key] = json.loads(row[key])
        updated = row.pop("date_updated") or row["date_submitted"]
        deleted = row.pop("date_deleted")
        record = BusinessMonitoringRecord(
            **row, submission_id=record_id, is_deleted=deleted is not None,
            date_created=row["date_submitted"], date_updated=deleted or updated,
            date_valid_from=row["date_submitted"], user_created=submitted_by, user_updated=submitted_by,
            json_ext={"legacy_import": True, "legacy_editor_unknown": bool(deleted or updated != row["date_submitted"])},
        )
        record._history_date = deleted or updated
        record._history_user = None if record.json_ext["legacy_editor_unknown"] else submitted_by
        records.append(record)
    bulk_create_with_history(records, BusinessMonitoringRecord, batch_size=500)
    return len(rows), len(records)


class Command(BaseCommand):
    help = "Copy legacy Business Monitoring configuration and records without removing the source."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        try:
            with transaction.atomic():
                config_changed = _copy_config()
                total, created = _copy_records()
                if options["dry_run"]:
                    transaction.set_rollback(True)
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise CommandError(f"Legacy Business Monitoring could not be copied: {exc}") from exc
        self.stdout.write(
            f"{'Preview' if options['dry_run'] else 'Import'} complete. "
            f"Configuration {'copied' if config_changed else 'unchanged'}. "
            f"Legacy records: {total}. New records: {created}."
        )
