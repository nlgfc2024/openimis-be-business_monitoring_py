# Business Monitoring backend

Install this module alongside Social Protection and Project Social Protection. The API is available only in TRAINING deployments.

In **Django admin > Module configurations**, add a backend entry for `business_monitoring`. Copy the programme definitions from `business-monitoring-config.example.json` and check the Benefit Plan codes for your deployment. The example contains RMEP and UPG. Each saved record keeps the question definitions and answers from its form version.

Assign the following rights in Role Management according to the staff role.

| Right | ID |
| --- | --- |
| View monitoring records | 171007 |
| Submit monitoring records | 171008 |
| Edit monitoring records | 171009 |
| Delete monitoring records | 171010 |

Benefit Plan access still applies. Staff can edit or delete their own records when granted the corresponding permission. MIS administrators can act on other records within their access. Edits and deletions retain the previous answers and the user who made the change in Django history.

## Training hub entry

Add the module to the Jobs Now and UMEP backend `openimis.json` after its package is published. Use the release ref intended for that hub.

```json
{
  "name": "business_monitoring",
  "pip": "git+https://github.com/nlgfc2024/openimis-be-business_monitoring_py.git@mw/develop#egg=openimis-be-business_monitoring"
}
```

## Existing installations

Apply `python manage.py migrate business_monitoring`. For installations that already used the original Social Protection implementation, pause monitoring writes during cutover. Run `python manage.py import_legacy_business_monitoring --dry-run` first, then run it again without `--dry-run`. The command copies configuration and preserves record IDs, programme enrolment links, dates, and deleted status. Existing destination records and programme definitions take precedence. The legacy source stays available for comparison, and rerunning the command does not duplicate records. Earlier answer versions and editors were not recorded by the original implementation.

Load the matching frontend module after the backend is available. The original Social Protection implementation must be absent from the running schema so only the standalone module owns these GraphQL fields.
